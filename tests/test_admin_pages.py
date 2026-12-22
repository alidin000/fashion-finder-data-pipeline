"""The admin: a login from the environment, staff-only pages, and safe pipeline starts.

GitHub is never called: ``github_actions._send`` is replaced by a fake that records each
request and answers like the documented endpoints.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connections
from django.test import Client, override_settings

from fashion_finder_data import cli
from fashion_finder_data import github_actions as gh
from fashion_finder_data.admin_account import PASSWORD_ENV, USERNAME_ENV
from fashion_finder_data.catalogue.models import ShopCheck
from fashion_finder_data.scheduler import apply_batch
from fashion_finder_data.shop_health import shop_health
from fashion_finder_data.storage import Database, open_database

GITHUB_TOKEN = "github_pat_" + "A1b2C3d4" * 10
PASSWORD = "correct-horse-battery-staple"


# The deployed image runs collectstatic; tests render admin pages without its manifest.
PLAIN_STATIC = {
    **django_settings.STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@pytest.fixture
def default_db(tmp_path, monkeypatch):
    """Point Django's default database (logins, sessions, admin pages) at a temporary file."""
    settings = connections.databases["default"]
    original = settings["NAME"]
    connections["default"].close()
    settings["NAME"] = str(tmp_path / "admin.sqlite")
    call_command("migrate", database="default", interactive=False, verbosity=0)
    for name in (gh.TOKEN_ENV, gh.REPO_ENV, gh.REF_ENV):
        monkeypatch.delenv(name, raising=False)
    try:
        with override_settings(STORAGES=PLAIN_STATIC):
            yield Database("default", Path(settings["NAME"]))
    finally:
        connections["default"].close()
        settings["NAME"] = original


def run(number: int, status: str = "completed", conclusion: str | None = "success") -> dict:
    return {
        "id": 1000 + number,
        "run_number": number,
        "status": status,
        "conclusion": conclusion,
        "event": "workflow_dispatch",
        "display_title": "Fashion Finder",
        "head_branch": "main",
        "created_at": "2026-12-22T08:17:03Z",
        "run_started_at": "2026-12-22T08:17:05Z",
        "html_url": f"https://github.com/{gh.DEFAULT_REPO}/actions/runs/{1000 + number}",
    }


class FakeGitHub:
    """Answers the two documented endpoints and keeps every request it was sent."""

    def __init__(self, *, clothes=(), deals=(), dispatch=(204, b"")):
        self.runs = {"clothes": list(clothes), "deals": list(deals)}
        self.dispatch_answer = dispatch
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.get_method() == "GET":
            key = "clothes" if "fashion-finder-clothes.yml" in request.full_url else "deals"
            runs = self.runs[key]
            return 200, json.dumps({"total_count": len(runs), "workflow_runs": runs}).encode()
        return self.dispatch_answer

    @property
    def dispatches(self):
        return [request for request in self.requests if request.get_method() == "POST"]


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(gh, "_send", fake)
    return fake


def staff_client(*, staff: bool = True, csrf: bool = False, superuser: bool = False) -> Client:
    users = get_user_model().objects
    user = users.create_user(
        f"user-{users.count() + 1}", password=None, is_staff=staff, is_superuser=superuser
    )
    client = Client(enforce_csrf_checks=csrf)
    client.force_login(user)
    return client


def start(client: Client, **fields) -> object:
    data = {"pipeline": "deals", "command": "refresh", "limit": "200", "source": "", **fields}
    return client.post("/admin/pipelines/start/", data, follow=True)


def test_the_admin_login_comes_from_the_environment(tmp_path, monkeypatch, capsys) -> None:
    data = tmp_path / "data"
    monkeypatch.delenv(USERNAME_ENV, raising=False)
    monkeypatch.delenv(PASSWORD_ENV, raising=False)
    assert cli.main(["--data-dir", str(data), "ensure-admin"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "skipped"
    database = open_database(data / "fashion_finder.sqlite")
    users = get_user_model().objects.db_manager(database.alias)
    assert users.count() == 0
    monkeypatch.setenv(USERNAME_ENV, "owner")
    monkeypatch.setenv(PASSWORD_ENV, "short-password")
    assert cli.main(["--data-dir", str(data), "ensure-admin"]) == 1
    assert "at least 16 characters" in capsys.readouterr().out
    assert users.count() == 0
    monkeypatch.setenv(PASSWORD_ENV, PASSWORD)
    assert cli.main(["--data-dir", str(data), "ensure-admin"]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out) == {"status": "created", "username": "owner"}
    assert PASSWORD not in printed.out + printed.err
    owner = users.get(username="owner")
    assert owner.is_staff and owner.is_superuser and owner.is_active
    assert owner.check_password(PASSWORD)
    # A new password in the environment replaces the old one on the next start.
    monkeypatch.setenv(PASSWORD_ENV, PASSWORD + "-rotated")
    assert cli.main(["--data-dir", str(data), "ensure-admin"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "updated"
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD + "-rotated") and not owner.check_password(PASSWORD)
    assert users.count() == 1


def test_admin_pages_are_for_staff_only(default_db, github) -> None:
    for path in ("/admin/pipelines/", "/admin/shop-health/"):
        response = Client().get(path)
        assert response.status_code == 302 and response["Location"].startswith("/admin/login/")
        response = staff_client(staff=False).get(path)
        assert response.status_code == 302 and response["Location"].startswith("/admin/login/")
        assert staff_client().get(path).status_code == 200
    anonymous = Client().post("/admin/pipelines/start/", {"pipeline": "deals"})
    assert anonymous.status_code == 302
    assert github.dispatches == []
    index = staff_client().get("/admin/").content.decode()
    assert 'href="/admin/pipelines/"' in index and 'href="/admin/shop-health/"' in index


def test_without_a_token_runs_are_listed_and_setup_is_explained(default_db, github) -> None:
    github.runs["clothes"] = [run(4)]
    client = staff_client()
    page = client.get("/admin/pipelines/").content.decode()
    assert "GitHub is not configured" in page
    assert "Actions: Read and write" in page
    assert page.count("disabled>") == 4  # Discover and Refresh on both cards
    assert f"https://github.com/{gh.DEFAULT_REPO}/actions/runs/1004" in page
    assert all(request.get_header("Authorization") is None for request in github.requests)
    response = start(client)
    assert "GitHub is not configured" in response.content.decode()
    assert github.dispatches == []


def test_a_start_sends_the_documented_dispatch_request(default_db, github, monkeypatch, caplog):
    monkeypatch.setenv(gh.TOKEN_ENV, GITHUB_TOKEN)
    github.runs["deals"] = [run(6)]
    client = staff_client(csrf=True)
    # Admin forms are CSRF-protected: a post without the form's token is refused.
    assert client.post("/admin/pipelines/start/", {"pipeline": "deals"}).status_code == 403
    page = client.get("/admin/pipelines/").content.decode()
    assert GITHUB_TOKEN not in page and "GitHub is not configured" not in page
    audit = logging.getLogger("fashion_finder_data.admin.audit")
    audit.addHandler(caplog.handler)  # the audit logger does not propagate to the root
    try:
        response = start(
            client,
            pipeline="clothes",
            command="discover",
            limit="0300",
            source="reserved",
            csrfmiddlewaretoken=client.cookies["csrftoken"].value,
        )
    finally:
        audit.removeHandler(caplog.handler)
    [request] = github.dispatches
    assert request.full_url == (
        f"https://api.github.com/repos/{gh.DEFAULT_REPO}/actions/workflows/"
        "fashion-finder-clothes.yml/dispatches"
    )
    assert request.get_header("Authorization") == f"Bearer {GITHUB_TOKEN}"
    assert request.get_header("Accept") == "application/vnd.github+json"
    assert request.get_header("X-github-api-version") == gh.API_VERSION
    assert json.loads(request.data) == {
        "ref": "main",
        "inputs": {"command": "discover", "limit": "300", "source": "reserved"},
    }
    # The token goes only in the header GitHub reads, never to a redirect target.
    assert "Authorization" in request.unredirected_hdrs
    body = response.content.decode()
    assert "Started Clothes: discover, limit 300, reserved." in body
    assert GITHUB_TOKEN not in body
    assert "pipeline started" in caplog.text and GITHUB_TOKEN not in caplog.text


def test_a_start_is_refused_while_a_run_could_be_cancelled(default_db, github, monkeypatch):
    monkeypatch.setenv(gh.TOKEN_ENV, GITHUB_TOKEN)
    client = staff_client()
    github.runs["deals"] = [run(8, "in_progress", None), run(7)]
    page = client.get("/admin/pipelines/").content.decode()
    assert "Run #8 is in progress" in page
    response = start(client)
    assert "Not started: Deals run #8 is in progress" in response.content.decode()
    # A Clothes run waiting in the shared queue would be cancelled by a new Deals run.
    github.runs["deals"] = [run(7)]
    github.runs["clothes"] = [run(3, "pending", None)]
    response = start(client)
    assert "Not started: Clothes run #3 is pending" in response.content.decode()
    assert github.dispatches == []
    # A Clothes run that is already running is not affected: the Deals run queues.
    github.runs["clothes"] = [run(3, "in_progress", None)]
    start(client)
    assert len(github.dispatches) == 1


def test_github_errors_are_shown_and_bad_inputs_never_reach_github(
    default_db, github, monkeypatch
) -> None:
    monkeypatch.setenv(gh.TOKEN_ENV, GITHUB_TOKEN)
    client = staff_client()
    for fields, message in (
        ({"limit": "0"}, "the limit must be a whole number from 1 to 20000"),
        ({"limit": "5e2"}, "the limit must be a whole number"),
        ({"command": "delete"}, "the command must be discover or refresh"),
        ({"source": "reserved"}, "reserved belongs to the Clothes pipeline"),
        ({"source": "../x"}, "is not a shop key the crawler can run"),
        ({"pipeline": "secrets"}, "unknown pipeline"),
    ):
        assert message in start(client, **fields).content.decode()
    assert github.dispatches == []
    github.dispatch_answer = (
        422,
        json.dumps({"message": "Workflow does not have 'workflow_dispatch' trigger"}).encode(),
    )
    body = start(client, source="ikea").content.decode()
    assert "GitHub refused to start Deals: GitHub answered HTTP 422: Workflow does not have" in (
        body.replace("&#x27;", "'")
    )
    assert client.get("/admin/pipelines/start/").status_code == 405


def save(database: Database, source: str, saved: int, outcome: str, hours_ago: int, **extra):
    now = datetime.now(UTC)
    ShopCheck.objects.using(database.alias).create(
        pipeline="clothes",
        command=extra.pop("command", "discover"),
        run_id=extra.pop("run_id", f"{source}-{hours_ago}"),
        source_key=source,
        started_at=now - timedelta(hours=hours_ago, minutes=30),
        finished_at=now - timedelta(hours=hours_ago),
        outcome=outcome,
        records_discovered=saved,
        records_saved=saved,
        **extra,
    )


def offer(sku: str, price: int, was: int | None = None) -> dict:
    url = f"https://www.reserved.com/hu/hu/kabat-{sku.lower()}"
    return {
        "type": "observation",
        "record": {
            "source_key": "reserved",
            "source_url": url,
            "fetched_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
            "product": {"url": url, "sku": sku, "name": "Kabát", "price": price,
                        "original_price": was, "currency": "HUF",
                        "availability": "in_stock"},
        },
    }  # fmt: skip


def test_shop_health_marks_what_changed_and_filters(default_db, github) -> None:
    database = default_db
    save(database, "reserved", 120, "ok", 30)
    save(database, "reserved", 50, "ok", 2)  # big drop
    save(database, "ikea", 80, "ok", 30)
    save(database, "ikea", 0, "blocked", 2, stop_reason="HTTP 403 answered 3 times")
    # The evening refresh had nothing of IKEA's due: it never reached the shop.
    save(database, "ikea", 0, "empty", 1, command="refresh", error_summary="no offers due")
    save(database, "sinsay", 0, "failed", 30)
    save(database, "sinsay", 15, "partial", 2)  # recovered
    save(database, "jysk", 0, "empty", 2, run_id="4242")  # first check: new
    save(database, "mohito", 30, "ok", 30)
    save(database, "mohito", 0, "failed", 2, command="refresh")  # no refresh before it
    results = apply_batch(database, [offer("A1", 10000, 15000), offer("B2", 9000)])
    assert {result["status"] for result in results} == {"created"}
    rows = {row["key"]: row for row in shop_health(database)}
    assert rows["reserved"]["changes"] == ["big drop"]
    assert (rows["reserved"]["offers"], rows["reserved"]["deals"]) == (2, 1)
    assert rows["ikea"]["changes"] == ["now blocked"] and rows["ikea"]["failing"]
    assert (rows["ikea"]["latest"].outcome, rows["ikea"]["idle_after"]) == ("blocked", 1)
    assert rows["ikea"]["pipeline"] == "deals"
    assert rows["sinsay"]["changes"] == ["recovered"]
    assert rows["jysk"]["changes"] == ["new"]
    assert rows["mohito"]["changes"] == ["started failing"]
    assert rows["mohito"]["previous"] is None  # saved counts compare like with like
    assert rows["zara"]["latest"] is None and rows["zara"]["changes"] == []
    client = staff_client()
    page = client.get("/admin/shop-health/").content.decode()
    assert "HTTP 403 answered 3 times" in page and "never checked" in page
    assert "+1 later with nothing due" in page
    assert f"https://github.com/{gh.DEFAULT_REPO}/actions/runs/4242" in page
    changed = client.get("/admin/shop-health/?changed=1").content.decode()
    assert changed.count("<code>") == 5  # reserved, ikea, sinsay, jysk, mohito
    failing = client.get("/admin/shop-health/?failing=1").content.decode()
    assert "<code>ikea</code>" in failing and "<code>mohito</code>" in failing
    assert "<code>reserved</code>" not in failing and failing.count("<code>") == 2
    history = staff_client(superuser=True).get("/admin/catalogue/shopcheck/?source_key=ikea")
    assert history.status_code == 200 and "HTTP 403 answered 3 times" in history.content.decode()
