"""JSON endpoints for the web app's admin pages (``/admin`` and ``/admin/shops``).

The browser calls them on the web's own origin, through the ``/api/v1`` rewrite in
``web/next.config.ts``, so the session cookie is a first-party, HttpOnly cookie of that
origin. The API's CORS headers never allow credentials, so no other site can use it.

- ``GET  /api/v1/admin/session``: ``{authenticated, username, csrfToken}``; anyone may ask.
- ``POST /api/v1/admin/login``: ``{username, password}``; active staff accounts only.
- ``POST /api/v1/admin/logout``.
- ``GET  /api/v1/admin/overview``: both pipelines (what they do, schedule, shops, last runs,
  the active run, whether a start is possible and why not) and catalogue totals.
- ``POST /api/v1/admin/pipelines/<clothes|deals>/start``: ``{command, limit, source}``;
  the same checks and audit line as the Django admin's Pipelines page (``start_run``).
- ``GET  /api/v1/admin/shops``: the Shop health rows (``shop_health``).

Security:

- Django's database sessions. Every endpoint except ``session`` and ``login`` answers 401
  (signed out) or 403 (not active staff) JSON before it does anything else.
- Every POST, the login included, needs Django's CSRF token in ``X-CSRFToken`` and an
  allowed ``Origin`` (``FASHION_FINDER_CSRF_TRUSTED_ORIGINS`` holds the web's origin).
- Every answer carries ``Cache-Control: no-store``.
- Failed logins are limited in this process (:class:`LoginThrottle`). Behind the web's
  proxy every visitor arrives from the same address, so the limit counts failures per
  username and overall, never per IP address.
- Nothing here returns or logs the password, the session or the GitHub token.
- At login the API also sets ``ff_admin=1``, a harmless cookie that scripts may read: the
  site header shows its Admin tab when it is there, so public pages make no extra call.
"""

from __future__ import annotations

import functools
import json
import math
import threading
import time
from collections import deque
from typing import Any

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.db import DatabaseError
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils.cache import add_never_cache_headers
from django.views.decorators.debug import sensitive_variables

from fashion_finder_data import github_actions as gh
from fashion_finder_data.api.views import _config
from fashion_finder_data.departments import DEPARTMENTS
from fashion_finder_data.shop_health import shop_health as health_rows
from fashion_finder_data.shop_health import summary
from fashion_finder_data.sources import PRODUCTION_SOURCES, SOURCES

from .admin_views import (
    TOKEN_DOCS,
    StartRefused,
    audit_log,
    check_run_url,
    crawlable_shops,
    start_run,
)

HINT_COOKIE = "ff_admin"
MAX_BODY_BYTES = 4096
MAX_USERNAME = 150  # Django's username field
MAX_PASSWORD = 1024  # hashing is slow on purpose; refuse huge inputs before it
MAX_NOTES = 400
TYPE_LABELS = {**DEPARTMENTS, "mixed": "Marketplace"}
CONFIG_STATUS_LABELS = {
    "reviewed": "Reviewed",
    "auto": "Best effort",
    "blocked": "Blocked in config",
    "candidate": "Parked",
    "feed-only": "Feed only",
}


class BadRequest(Exception):
    """A request body the admin refuses; the message is safe to show (never echoes a value)."""


class LoginThrottle:
    """Failed sign-ins of the last ``window`` seconds, in this process only.

    A username is refused after ``per_user`` failures, every login after ``overall``
    failures, until the oldest failure leaves the window. A refused attempt never reaches
    the password check, so it adds nothing. The free API runs one worker process.
    """

    def __init__(self, *, per_user: int = 5, overall: int = 30, window: int = 15 * 60, clock=None):
        self.per_user = per_user
        self.overall = overall
        self.window = window
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        # (time, username); never longer than about ``overall``, since refused logins add nothing.
        self._failures: deque[tuple[float, str]] = deque(maxlen=overall * 2)

    @staticmethod
    def _key(username: str) -> str:
        return username.strip().casefold()[:MAX_USERNAME]

    def _prune(self, now: float) -> None:
        while self._failures and self._failures[0][0] <= now - self.window:
            self._failures.popleft()

    def retry_after(self, username: str) -> int:
        """Seconds until ``username`` may try again; 0 when it may now."""
        key = self._key(username)
        with self._lock:
            now = self._clock()
            self._prune(now)
            if len(self._failures) >= self.overall:
                oldest = self._failures[len(self._failures) - self.overall][0]
            else:
                mine = [when for when, name in self._failures if name == key]
                if len(mine) < self.per_user:
                    return 0
                oldest = mine[-self.per_user]
            return max(1, math.ceil(oldest + self.window - now))

    def failed(self, username: str) -> None:
        with self._lock:
            self._failures.append((self._clock(), self._key(username)))

    def succeeded(self, username: str) -> None:
        key = self._key(username)
        with self._lock:
            kept = [failure for failure in self._failures if failure[1] != key]
            self._failures.clear()
            self._failures.extend(kept)


THROTTLE = LoginThrottle()


# --------------------------------------------------------------------------- helpers


def _error(detail: str, status: int) -> JsonResponse:
    return JsonResponse({"detail": detail}, status=status)


def _is_staff(user: Any) -> bool:
    return bool(user.is_authenticated and user.is_active and user.is_staff)


def _set_hint(response: JsonResponse) -> None:
    response.set_cookie(
        HINT_COOKIE,
        "1",
        max_age=settings.SESSION_COOKIE_AGE,
        path="/",
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=False,
        samesite="Lax",
    )


def _clear_hint(request, response: JsonResponse) -> None:
    if HINT_COOKIE in request.COOKIES:
        response.delete_cookie(HINT_COOKIE, path="/", samesite="Lax")


def endpoint(*methods: str, staff: bool = True):
    """JSON view: staff check first (401/403), then the method, never cached."""

    def decorate(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            if staff and not request.user.is_authenticated:
                response = _error("Sign in to use the admin.", 401)
                _clear_hint(request, response)
            elif staff and not _is_staff(request.user):
                response = _error("Only active staff accounts can use the admin.", 403)
            elif request.method not in methods:
                response = _error("method not allowed", 405)
                response["Allow"] = ", ".join(methods)
            else:
                try:
                    response = view(request, *args, **kwargs)
                except DatabaseError:
                    response = _error("The catalogue is busy; try again shortly.", 503)
            add_never_cache_headers(response)
            return response

        return wrapper

    return decorate


def _json_body(request, allowed: set[str]) -> dict[str, Any]:
    if request.content_type != "application/json":
        raise BadRequest("send a JSON body")
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = MAX_BODY_BYTES + 1
    if length > MAX_BODY_BYTES:
        raise BadRequest("the body is too large")
    try:
        body = json.loads(request.body or b"null")
    except (ValueError, UnicodeDecodeError):
        raise BadRequest("the body is not valid JSON") from None
    if not isinstance(body, dict):
        raise BadRequest("send a JSON object")
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BadRequest(f"unexpected field {str(unknown[0])[:40]!r}")
    return body


def _text(body: dict[str, Any], name: str, max_length: int, *, required: bool = True) -> str:
    value = body.get(name, None if required else "")
    if not isinstance(value, str):
        raise BadRequest(f"{name} must be text")
    if len(value) > max_length:
        raise BadRequest(f"{name} is too long")
    if required and not value.strip():
        raise BadRequest(f"{name} is required")
    return value


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def _session(request) -> JsonResponse:
    user = request.user
    staff = _is_staff(user)
    return JsonResponse(
        {
            "authenticated": staff,
            "username": user.get_username() if staff else None,
            "csrfToken": get_token(request),
        }
    )


# --------------------------------------------------------------------------- sign-in


@endpoint("GET", staff=False)
def session(request):
    response = _session(request)
    if _is_staff(request.user):
        _set_hint(response)
    else:
        _clear_hint(request, response)
    return response


@endpoint("POST", staff=False)
@sensitive_variables("password", "body")
def login_view(request):
    try:
        body = _json_body(request, {"username", "password"})
        username = _text(body, "username", MAX_USERNAME).strip()
        password = _text(body, "password", MAX_PASSWORD)
    except BadRequest as exc:
        return _error(f"Not signed in: {exc}.", 400)
    wait = THROTTLE.retry_after(username)
    if wait:
        minutes = math.ceil(wait / 60)
        response = _error(
            f"Too many failed sign-ins. Try again in {minutes} minute{'s' * (minutes != 1)}.",
            429,
        )
        response["Retry-After"] = str(wait)
        return response
    user = authenticate(request, username=username, password=password)
    if user is None or not (user.is_active and user.is_staff):
        THROTTLE.failed(username)
        audit_log.info("admin sign-in refused")  # no username: it may hold a mistyped password
        return _error("That username and password do not match a staff account.", 401)
    THROTTLE.succeeded(username)
    login(request, user)
    audit_log.info("admin signed in user=%s", user.get_username())
    response = _session(request)
    _set_hint(response)
    return response


@endpoint("POST", staff=False)
def logout_view(request):
    if request.user.is_authenticated:
        audit_log.info("admin signed out user=%s", request.user.get_username())
    logout(request)
    response = _session(request)
    response.delete_cookie(HINT_COOKIE, path="/", samesite="Lax")
    return response


# --------------------------------------------------------------------------- pipelines


def _run(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if run is None:
        return None
    started, updated = run["started_at"], run.get("updated_at")
    finished = run["status"] == "completed" and started and updated and updated >= started
    return {
        "id": run["id"],
        "number": run["number"],
        "status": run["status"],
        "conclusion": run["conclusion"],
        "event": run["event"],
        "startedAt": _iso(started),
        "durationSeconds": int((updated - started).total_seconds()) if finished else None,
        "url": run["url"],
    }


def _start_refusal(
    key: str, config: gh.GitHubConfig | None, config_error: str | None, runs: dict, errors: dict
) -> str | None:
    """Why the start buttons are off for pipeline ``key``; None when a start can be tried."""
    if config_error:
        return f"GitHub settings on the API are invalid: {config_error}."
    if config is None or not config.configured:
        return (
            f"Starting runs needs a GitHub token on the API ({gh.TOKEN_ENV})."
            " The steps are in the GitHub box on this page."
        )
    if errors:
        return (
            "GitHub's run list could not be read, so a start might cancel a waiting run."
            " Reload to try again."
        )
    blocking = gh.blocking_among(runs, key)
    return gh.refusal(blocking) if blocking is not None else None


@endpoint("GET")
def overview(request):
    database, _ = _config()
    rows = health_rows(database)
    try:
        config, config_error = gh.github_config(), None
    except ValueError as exc:
        config, config_error = None, str(exc)
    runs: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}
    if config is not None:
        for key in gh.WORKFLOWS:
            try:
                runs[key] = gh.list_runs(config, key, per_page=5)
            except gh.GitHubError as exc:
                errors[key] = str(exc)
    crawlable = crawlable_shops()
    pipelines = []
    for key, (label, workflow_file) in gh.WORKFLOWS.items():
        info = gh.PIPELINE_INFO[key]
        shops = sorted(
            (SOURCES[shop] for shop, pipeline in crawlable.items() if pipeline == key),
            key=lambda source: (source.display_name.casefold(), source.key),
        )
        own_runs = runs.get(key, [])
        active = next((run for run in own_runs if run["status"] in gh.ACTIVE_STATUSES), None)
        pipelines.append(
            {
                "key": key,
                "label": label,
                "summary": info["summary"],
                "workflowFile": workflow_file,
                "workflowUrl": config.runs_url(workflow_file) if config else "",
                "schedule": [{"time": at, "command": cmd} for at, cmd in info["schedule"]],
                "timezone": gh.SCHEDULE_TIMEZONE,
                "crawlMinutes": info["crawl_minutes"],
                "scheduledShops": sum(1 for source in shops if source.collect_by_default),
                "shops": [
                    {
                        "key": source.key,
                        "name": source.display_name,
                        "scheduled": source.collect_by_default,
                    }
                    for source in shops
                ],
                "health": summary([row for row in rows if row["pipeline"] == key]),
                "runs": [_run(run) for run in own_runs],
                "runsError": errors.get(key),
                "activeRun": _run(active),
                "startRefusal": _start_refusal(key, config, config_error, runs, errors),
            }
        )
    checked = [row["latest"].finished_at for row in rows if row["latest"] is not None]
    repo = config.repo if config else gh.DEFAULT_REPO
    return JsonResponse(
        {
            "github": {
                "configured": bool(config and config.configured),
                "error": config_error,
                "repo": repo,
                "ref": config.ref if config else gh.DEFAULT_REF,
                "actionsUrl": f"https://github.com/{repo}/actions",
                "tokenEnv": gh.TOKEN_ENV,
                "repoEnv": gh.REPO_ENV,
                "refEnv": gh.REF_ENV,
                "tokenDocs": TOKEN_DOCS,
            },
            "limits": {"default": gh.DEFAULT_LIMIT, "max": gh.MAX_LIMIT},
            "pipelines": pipelines,
            "catalogue": {
                "offers": sum(row["offers"] for row in rows),
                "deals": sum(row["deals"] for row in rows),
                "shops": len(rows),
                "shopsWithOffers": sum(1 for row in rows if row["offers"]),
                "lastCheckAt": _iso(max(checked)) if checked else None,
            },
            "health": summary(rows),
        }
    )


@endpoint("POST")
def start(request, pipeline: str):
    if pipeline not in gh.WORKFLOWS:
        return _error("Unknown pipeline.", 404)
    try:
        body = _json_body(request, {"command", "limit", "source"})
        command = _text(body, "command", 16)
        limit = body.get("limit", "")
        if isinstance(limit, bool) or not isinstance(limit, int | str) or len(str(limit)) > 8:
            raise BadRequest(f"the limit must be a whole number from 1 to {gh.MAX_LIMIT}")
        source = _text(body, "source", 40, required=False)
    except BadRequest as exc:
        return _error(f"Not started: {exc}.", 400)
    try:
        started = start_run(request.user.get_username(), pipeline, command, str(limit), source)
    except StartRefused as exc:
        return _error(exc.message, exc.status)
    return JsonResponse(
        {
            "started": True,
            "message": started["message"],
            "inputs": started["inputs"],
            "run": {"id": started["run_id"], "url": started["url"]},
        },
        status=202,
    )


# --------------------------------------------------------------------------- shops


def _check(check: Any, repo: str) -> dict[str, Any] | None:
    if check is None:
        return None
    return {
        "outcome": check.outcome,
        "command": check.command,
        "startedAt": _iso(check.started_at),
        "finishedAt": _iso(check.finished_at),
        "recordsDiscovered": check.records_discovered,
        "recordsSaved": check.records_saved,
        "statusCounts": check.status_counts or {},
        "stopReason": check.stop_reason,
        "errorSummary": check.error_summary,
        "runUrl": check_run_url(repo, check.run_id),
    }


@endpoint("GET")
def shops(request):
    database, _ = _config()
    rows = health_rows(database)
    try:
        repo = gh.github_config().repo
    except ValueError:
        repo = gh.DEFAULT_REPO
    items = []
    for row in rows:
        source = PRODUCTION_SOURCES[row["key"]]
        items.append(
            {
                "key": row["key"],
                "name": row["name"],
                "pipeline": row["pipeline"],
                "type": row["department"],
                "configStatus": row["config_status"],
                "scheduled": source.collect_by_default,
                "crawlable": source.crawl_enabled,
                "notes": source.notes[:MAX_NOTES],
                "offers": row["offers"],
                "deals": row["deals"],
                "changes": row["changes"],
                "failing": row["failing"],
                "checks": row["checks"],
                "idleAfter": row["idle_after"],
                "latest": _check(row["latest"], repo),
                "previous": _check(row["previous"], repo),
            }
        )
    return JsonResponse(
        {
            "shops": items,
            "summary": summary(rows),
            "pipelines": {key: label for key, (label, _) in gh.WORKFLOWS.items()},
            "types": TYPE_LABELS,
            "configStatuses": CONFIG_STATUS_LABELS,
        }
    )
