"""The web app's admin API: staff sessions, CSRF on every POST, refused inputs, no token leaks.

GitHub is never called: the fake from ``test_admin_pages`` replaces
``github_actions._send``, records each request and answers like the documented endpoints.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest
import test_admin_pages as pages
from django.contrib.auth import get_user_model
from django.test import Client, override_settings

from fashion_finder_data import github_actions as gh
from fashion_finder_data.catalogue import admin_api
from fashion_finder_data.collectors import MAX_LIMIT

default_db = pages.default_db  # fixtures shared with the Django admin's tests
github = pages.github
WEB_ORIGIN = "https://fashion-finder-web.onrender.com"
PASSWORD = "correct-horse-battery-staple"
ADMIN = "/api/v1/admin"
WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


@pytest.fixture(autouse=True)
def fresh_throttle(monkeypatch):
    """A new login limit per test, on a clock the test moves."""
    clock = {"now": 1000.0}
    throttle = admin_api.LoginThrottle(
        per_user=3, overall=5, window=600, clock=lambda: clock["now"]
    )
    monkeypatch.setattr(admin_api, "THROTTLE", throttle)
    return clock


def account(username: str = "owner", *, staff: bool = True, active: bool = True):
    return get_user_model().objects.create_user(
        username, password=PASSWORD, is_staff=staff, is_active=active
    )


def browser() -> Client:
    """A client that, like the web page, must send the CSRF token from the session call."""
    return Client(enforce_csrf_checks=True, HTTP_ORIGIN=WEB_ORIGIN)


def csrf(client: Client) -> str:
    return client.get(f"{ADMIN}/session").json()["csrfToken"]


def post(client: Client, path: str, body, *, token: str | None = None, **extra):
    headers = {"HTTP_X_CSRFTOKEN": token} if token else {}
    data = body if isinstance(body, str | bytes) else json.dumps(body)
    return client.post(f"{ADMIN}{path}", data, content_type="application/json", **headers, **extra)


def sign_in(client: Client, username: str = "owner", password: str = PASSWORD):
    return post(client, "/login", {"username": username, "password": password}, token=csrf(client))


def no_store(response) -> bool:
    return "no-store" in response.get("Cache-Control", "")


@override_settings(CSRF_TRUSTED_ORIGINS=[WEB_ORIGIN])
def test_only_signed_in_staff_reach_the_admin_endpoints(default_db, github) -> None:
    account("shopper", staff=False)
    anonymous, shopper = browser(), browser()
    assert sign_in(shopper, "shopper").status_code == 401  # not staff: never signed in
    shopper.force_login(get_user_model().objects.get(username="shopper"))
    for client, status in ((anonymous, 401), (shopper, 403)):
        for path in ("/overview", "/shops"):
            response = client.get(f"{ADMIN}{path}")
            assert response.status_code == status and no_store(response), path
            assert "detail" in response.json()
        response = post(client, "/pipelines/deals/start", {}, token=csrf(client))
        assert response.status_code == status and no_store(response)
    assert github.requests == []
    session = anonymous.get(f"{ADMIN}/session")
    assert session.status_code == 200 and no_store(session)
    assert session.json()["authenticated"] is False and session.json()["username"] is None


@override_settings(CSRF_TRUSTED_ORIGINS=[WEB_ORIGIN])
def test_every_post_needs_the_csrf_token_and_a_trusted_origin(default_db, github, monkeypatch):
    monkeypatch.setenv(gh.TOKEN_ENV, pages.GITHUB_TOKEN)
    account()
    client = browser()
    body = {"username": "owner", "password": PASSWORD}
    # No token: refused before the password is checked, as JSON the page can show.
    refused = post(client, "/login", body)
    assert refused.status_code == 403 and no_store(refused)
    assert "security check failed" in refused.json()["detail"]
    assert "_auth_user_id" not in client.session
    token = csrf(client)
    # The token from another origin's page is refused too.
    evil = Client(enforce_csrf_checks=True, HTTP_ORIGIN="https://evil.example")
    evil.cookies = client.cookies
    assert post(evil, "/login", body, token=token).status_code == 403
    signed_in = post(client, "/login", body, token=token)
    assert signed_in.status_code == 200 and signed_in.json()["username"] == "owner"
    assert signed_in.cookies["sessionid"]["httponly"]
    hint = signed_in.cookies[admin_api.HINT_COOKIE]
    assert hint.value == "1" and not hint["httponly"] and hint["samesite"] == "Lax"
    # Signing in rotates the token: the old one no longer starts a run or signs out.
    fresh = signed_in.json()["csrfToken"]
    assert fresh != token
    start = {"command": "refresh", "limit": 200, "source": ""}
    assert post(client, "/pipelines/deals/start", start).status_code == 403
    assert post(client, "/pipelines/deals/start", start, token=token).status_code == 403
    assert post(client, "/logout", {}, token=token).status_code == 403
    assert github.dispatches == []
    assert post(client, "/pipelines/deals/start", start, token=fresh).status_code == 202
    assert len(github.dispatches) == 1
    out = post(client, "/logout", {}, token=fresh)
    assert out.status_code == 200 and out.json()["authenticated"] is False
    assert out.cookies[admin_api.HINT_COOKIE]["max-age"] == 0
    assert client.get(f"{ADMIN}/overview").status_code == 401


def test_failed_logins_are_limited_per_username_and_overall(default_db, fresh_throttle):
    account()
    account("second")
    client = Client()

    def attempt(username: str, password: str = "wrong-password-0000"):
        return post(client, "/login", {"username": username, "password": password})

    for _ in range(3):
        assert attempt("owner").status_code == 401
    # The right password no longer helps: the limit is checked before the password.
    locked = attempt("owner", PASSWORD)
    assert locked.status_code == 429 and int(locked["Retry-After"]) == 600
    assert "Too many failed sign-ins. Try again in 10 minutes." == locked.json()["detail"]
    assert attempt("OWNER ", PASSWORD).status_code == 429  # the same name, however typed
    # Everyone shares one address behind the web's proxy: other names still work...
    assert attempt("second", PASSWORD).status_code == 200
    # ...until the overall limit: five failures in the window lock every name.
    assert attempt("third").status_code == 401 and attempt("fourth").status_code == 401
    assert attempt("second", PASSWORD).status_code == 429
    fresh_throttle["now"] += 601
    assert attempt("owner", PASSWORD).status_code == 200


def test_login_refuses_bad_bodies_without_echoing_them(default_db) -> None:
    account()
    client = Client()
    secret = "my-secret-password-value"
    for body, message in (
        ("username=owner&password=x", "send a JSON body"),
        ("[1, 2]", "send a JSON object"),
        ("{not json", "the body is not valid JSON"),
        ({"username": "owner"}, "password must be text"),
        ({"username": "owner", "password": ""}, "password is required"),
        ({"username": "owner", "password": secret * 50}, "password is too long"),
        ({"username": ["owner"], "password": secret}, "username must be text"),
        ({"username": "owner", "password": secret, "admin": True}, "unexpected field 'admin'"),
    ):
        content_type = "application/x-www-form-urlencoded" if "=" in str(body)[:20] else None
        data = body if isinstance(body, str) else json.dumps(body)
        response = client.post(
            f"{ADMIN}/login", data, content_type=content_type or "application/json"
        )
        assert response.status_code == 400 and message in response.json()["detail"], body
        assert secret not in response.content.decode()
    big = json.dumps({"username": "owner", "password": "x" * (admin_api.MAX_BODY_BYTES + 1)})
    assert "too large" in client.post(f"{ADMIN}/login", big, "application/json").json()["detail"]
    assert client.get(f"{ADMIN}/login").status_code == 405


def test_bad_start_inputs_never_reach_github(default_db, github, monkeypatch) -> None:
    monkeypatch.setenv(gh.TOKEN_ENV, pages.GITHUB_TOKEN)
    client = pages.staff_client()
    for path, body, status, message in (
        (
            "deals",
            {"command": "delete", "limit": 5},
            400,
            "the command must be discover or refresh",
        ),
        ("deals", {"command": "refresh", "limit": 0}, 400, "from 1 to 60000"),
        ("deals", {"command": "refresh", "limit": "5e2"}, 400, "the limit must be a whole number"),
        ("deals", {"command": "refresh", "limit": True}, 400, "the limit must be a whole number"),
        ("deals", {"command": "refresh", "limit": 9.5}, 400, "the limit must be a whole number"),
        (
            "deals",
            {"command": "refresh", "limit": 5, "source": "reserved"},
            400,
            "Clothes pipeline",
        ),
        ("deals", {"command": "refresh", "limit": 5, "source": "../x"}, 400, "not a shop key"),
        ("deals", {"command": "refresh", "limit": 5, "ref": "evil"}, 400, "unexpected field"),
        ("deals", {"command": "refresh", "limit": 5, "source": None}, 400, "source must be text"),
        ("secrets", {"command": "refresh", "limit": 5}, 404, "Unknown pipeline"),
    ):
        response = post(client, f"/pipelines/{path}/start", body)
        assert response.status_code == status and message in response.json()["detail"], body
    assert github.requests == []
    assert client.get(f"{ADMIN}/pipelines/deals/start").status_code == 405


def test_a_start_dispatches_the_workflow_and_never_shows_the_token(
    default_db, github, monkeypatch, caplog
) -> None:
    monkeypatch.setenv(gh.TOKEN_ENV, pages.GITHUB_TOKEN)
    client = pages.staff_client()
    audit = logging.getLogger("fashion_finder_data.admin.audit")
    audit.addHandler(caplog.handler)  # the audit logger does not propagate to the root
    try:
        body = {"command": "discover", "limit": "0300", "source": "reserved"}
        response = post(client, "/pipelines/clothes/start", body)
    finally:
        audit.removeHandler(caplog.handler)
    assert response.status_code == 202 and no_store(response)
    assert response.json()["inputs"] == {
        "command": "discover",
        "limit": "300",
        "source": "reserved",
    }
    assert "Started Clothes: discover, limit 300, reserved." in response.json()["message"]
    [request] = github.dispatches
    assert request.full_url.endswith("/actions/workflows/fashion-finder-clothes.yml/dispatches")
    assert request.get_header("Authorization") == f"Bearer {pages.GITHUB_TOKEN}"
    assert json.loads(request.data) == {"ref": "main", "inputs": response.json()["inputs"]}
    assert "pipeline started" in caplog.text
    # Nothing the browser sees, and nothing logged, holds the token.
    github.runs["deals"] = [pages.run(8, "in_progress", None)]
    seen = [response, client.get(f"{ADMIN}/overview"), client.get(f"{ADMIN}/shops")]
    github.dispatch_answer = (401, json.dumps({"message": "Bad credentials"}).encode())
    seen.append(post(client, "/pipelines/clothes/start", {"command": "refresh", "limit": 9}))
    assert seen[-1].status_code == 502
    assert (
        "GitHub refused to start Clothes: GitHub answered HTTP 401: Bad credentials"
        in (seen[-1].json()["detail"])
    )
    for answer in seen:
        assert pages.GITHUB_TOKEN not in answer.content.decode()
    assert pages.GITHUB_TOKEN not in caplog.text


def test_overview_says_why_a_start_is_off(default_db, github, monkeypatch) -> None:
    client = pages.staff_client()
    finished = {**pages.run(6), "updated_at": "2026-12-22T09:03:05Z"}
    github.runs["deals"] = [finished]
    data = client.get(f"{ADMIN}/overview").json()
    clothes, deals = data["pipelines"]
    assert (clothes["key"], deals["key"]) == ("clothes", "deals")
    assert data["github"]["configured"] is False
    assert gh.TOKEN_ENV in clothes["startRefusal"] and gh.TOKEN_ENV in deals["startRefusal"]
    assert deals["runs"][0]["durationSeconds"] == 46 * 60
    assert deals["runs"][0]["url"].endswith("/actions/runs/1006")
    assert all(request.get_header("Authorization") is None for request in github.requests)
    assert clothes["scheduledShops"] < len(clothes["shops"])  # blocked shops can run by hand
    assert {"reserved", "sinsay"} <= {shop["key"] for shop in clothes["shops"]}
    assert "ikea" in {shop["key"] for shop in deals["shops"]}
    assert data["limits"] == {"default": 500, "max": 60000}

    monkeypatch.setenv(gh.TOKEN_ENV, pages.GITHUB_TOKEN)
    github.runs["deals"] = [pages.run(8, "in_progress", None), finished]
    data = client.get(f"{ADMIN}/overview").json()
    clothes, deals = data["pipelines"]
    assert deals["activeRun"]["number"] == 8 and deals["runs"][0]["durationSeconds"] is None
    assert deals["startRefusal"].startswith("Deals run #8 is in progress.")
    assert clothes["startRefusal"] is None  # a running Deals run only makes Clothes queue
    github.runs["clothes"] = [pages.run(3, "pending", None)]
    data = client.get(f"{ADMIN}/overview").json()
    assert data["pipelines"][1]["startRefusal"].startswith("Clothes run #3 is pending.")
    github.runs = {"clothes": [], "deals": []}
    monkeypatch.setattr(gh, "_send", lambda request: (_ for _ in ()).throw(OSError("down")))
    data = client.get(f"{ADMIN}/overview").json()
    assert data["pipelines"][0]["runsError"] == "GitHub could not be reached (OSError)"
    assert "could not be read" in data["pipelines"][0]["startRefusal"]


def test_shops_and_totals_come_from_the_shop_checks(default_db, github) -> None:
    pages.save(default_db, "ikea", 80, "ok", 30)
    pages.save(default_db, "ikea", 0, "blocked", 2, stop_reason="HTTP 403 answered 3 times")
    pages.save(default_db, "jysk", 0, "empty", 2, run_id="4242")
    client = pages.staff_client()
    data = client.get(f"{ADMIN}/shops").json()
    rows = {row["key"]: row for row in data["shops"]}
    ikea = rows["ikea"]
    assert (ikea["pipeline"], ikea["changes"], ikea["failing"]) == ("deals", ["now blocked"], True)
    assert ikea["latest"]["outcome"] == "blocked" and ikea["previous"]["recordsSaved"] == 80
    assert ikea["latest"]["stopReason"] == "HTTP 403 answered 3 times"
    assert rows["jysk"]["latest"]["runUrl"].endswith("/actions/runs/4242")
    assert rows["zara"]["latest"] is None and rows["zara"]["configStatus"] == "blocked"
    assert rows["zara"]["scheduled"] is False and "403" in rows["zara"]["notes"]
    assert rows["emag"]["type"] == "mixed" and data["types"]["mixed"] == "Marketplace"
    assert data["summary"]["blocked"] == 1 and data["summary"]["changed"] == 2
    overview = client.get(f"{ADMIN}/overview").json()
    assert overview["health"] == data["summary"]
    assert overview["pipelines"][1]["health"]["blocked"] == 1
    assert overview["catalogue"]["shops"] == len(data["shops"])


def test_an_expired_session_drops_the_admin_tab_hint(default_db) -> None:
    client = Client()
    client.cookies[admin_api.HINT_COOKIE] = "1"
    response = client.get(f"{ADMIN}/overview")
    assert response.status_code == 401
    assert response.cookies[admin_api.HINT_COOKIE]["max-age"] == 0
    client.cookies[admin_api.HINT_COOKIE] = "1"
    response = client.get(f"{ADMIN}/session")
    assert response.cookies[admin_api.HINT_COOKIE]["max-age"] == 0


def test_the_schedule_shown_is_the_workflows_schedule() -> None:
    for key, (_, workflow_file) in gh.WORKFLOWS.items():
        text = (WORKFLOWS / workflow_file).read_text()
        crons = re.findall(r'cron: "(\d+) (\d+) \* \* \*"\s+timezone: "([^"]+)"', text)
        shown = gh.PIPELINE_INFO[key]["schedule"]
        assert {(f"{int(h):02d}:{int(m):02d}", zone) for m, h, zone in crons} == {
            (at, gh.SCHEDULE_TIMEZONE) for at, _ in shown
        }, key
        # The night cron is the one the workflow turns into a refresh.
        [refresh] = re.findall(
            r"github\.event\.schedule == '(\d+) (\d+) \* \* \*' && 'refresh'", text
        )
        minute, hour = refresh
        assert dict(shown)[f"{int(hour):02d}:{int(minute):02d}"] == "refresh", key
        assert sorted(command for _, command in shown) == ["discover", "refresh"], key


def test_a_scheduled_refresh_takes_every_due_offer() -> None:
    """A fixed 500 a night left most prices unchecked for days: 59 % on 23 December 2026."""
    for _, workflow_file in gh.WORKFLOWS.values():
        assert "limit: ${{ inputs.limit || '' }}" in (WORKFLOWS / workflow_file).read_text()
    steps = (WORKFLOWS / "fashion-finder-pipeline.yml").read_text()
    assert f"inputs.command == 'refresh' && '{MAX_LIMIT}' || '500'" in steps
    budgets = re.findall(r"'(\d+)' \|\| '(\d+)' }}\n", steps.split("CRAWL_BUDGET_MINUTES:")[1])
    longest = max(info["crawl_minutes"] for info in gh.PIPELINE_INFO.values())
    assert int(budgets[0][0]) == longest
