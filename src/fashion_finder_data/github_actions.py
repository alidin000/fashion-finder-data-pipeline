"""Start the crawl workflows and list their runs through GitHub's REST API.

Used by the admin's Pipelines page. Endpoints, checked against GitHub's documentation
on 2026-12-22:

- "Create a workflow dispatch event":
  https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event
  ``POST /repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches`` with the body
  ``{"ref": ..., "inputs": {...}}`` (at most 25 inputs); ``workflow_id`` may be the
  workflow file name. The current documentation answers 200 with ``workflow_run_id``
  and ``html_url``; older API versions answer 204 without a body, so both count.
- "List workflow runs for a workflow":
  https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow
  ``GET /repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs?per_page=N``, newest
  first; each run has ``status`` (queued, in_progress, waiting, requested, pending,
  completed) and ``conclusion``.
- A fine-grained token needs the repository permission "Actions": write for the
  dispatch and read for the run list:
  https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens

The token comes from ``FASHION_FINDER_GITHUB_TOKEN`` and only ever travels in the
``Authorization`` header of a request to api.github.com, which never follows a
redirect. It is never logged, echoed, stored or put in an error message. Without a
token the public repository's runs are still listed, anonymously.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any

API_ROOT = "https://api.github.com"
# https://docs.github.com/en/rest/about-the-rest-api/api-versions
API_VERSION = "2022-11-28"
TOKEN_ENV = "FASHION_FINDER_GITHUB_TOKEN"
REPO_ENV = "FASHION_FINDER_GITHUB_REPO"
REF_ENV = "FASHION_FINDER_GITHUB_REF"
DEFAULT_REPO = "alidin000/fashion-finder-data-pipeline"
DEFAULT_REF = "main"
# Pipeline key -> (label, workflow file). Both take the inputs command, limit and source.
WORKFLOWS = {
    "clothes": ("Clothes", "fashion-finder-clothes.yml"),
    "deals": ("Deals", "fashion-finder-deals.yml"),
}
COMMANDS = ("discover", "refresh")
MAX_LIMIT = 60_000  # as the ``collect`` and ``refresh`` commands allow
# The workflows' default limit (``workflow_dispatch`` input ``limit``).
DEFAULT_LIMIT = 500
# What each pipeline does, in plain words, and its schedule (the workflows' cron lines,
# local time in SCHEDULE_TIMEZONE), for the admin. tests/test_admin_api.py checks the
# times against the workflow files. The repository variable
# FASHION_FINDER_SCHEDULED_COMMAND can make both runs of a day use one command.
SCHEDULE_TIMEZONE = "Europe/Budapest"
PIPELINE_INFO = {
    "clothes": {
        "summary": (
            "Visits the clothing shops. In the morning it looks for new products; at"
            " night it checks the price of every product it already knows. Afterwards it"
            " builds the photo index that photo search uses."
        ),
        "schedule": (("08:17", "discover"), ("22:17", "refresh")),
        "crawl_minutes": 90,  # at night; 50 in the morning
    },
    "deals": {
        "summary": (
            "Visits every other kind of shop: electronics, home, toys, books, beauty, pets,"
            " food, sport, and marketplaces such as eMAG. In the morning it looks for new"
            " products; at night it checks the price of every product it already knows. It"
            " builds no photo index."
        ),
        "schedule": (("10:47", "discover"), ("00:47", "refresh")),
        "crawl_minutes": 90,
    },
}
# Run states that are not finished. The two workflows share one concurrency group, so
# a run that is still waiting there is cancelled when another run joins the queue.
ACTIVE_STATUSES = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})
WAITING_STATUSES = ACTIVE_STATUSES - {"in_progress"}
TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
_REF = re.compile(r"[A-Za-z0-9._/-]{1,100}")
_SOURCE = re.compile(r"[a-z][a-z0-9_]{1,31}")


class GitHubError(Exception):
    """A GitHub call that failed; the message is safe to show (it never holds the token)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class GitHubConfig:
    token: str | None
    repo: str
    ref: str

    @property
    def configured(self) -> bool:
        return bool(self.token)

    def runs_url(self, workflow_file: str) -> str:
        return f"https://github.com/{self.repo}/actions/workflows/{workflow_file}"


def github_config() -> GitHubConfig:
    """Token, repository and branch from the environment; bad values raise ValueError."""
    token = os.environ.get(TOKEN_ENV, "").strip() or None
    repo = os.environ.get(REPO_ENV, "").strip() or DEFAULT_REPO
    ref = os.environ.get(REF_ENV, "").strip() or DEFAULT_REF
    if not _REPO.fullmatch(repo):
        raise ValueError(f"{REPO_ENV} must look like owner/repository")
    if not _REF.fullmatch(ref) or ".." in ref:
        raise ValueError(f"{REF_ENV} must be a branch or tag name")
    if token is not None and (len(token) < 20 or any(char.isspace() for char in token)):
        raise ValueError(f"{TOKEN_ENV} does not look like a GitHub token")
    return GitHubConfig(token, repo, ref)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect becomes an error: the token must never be sent anywhere else."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _send(request: urllib.request.Request) -> tuple[int, bytes]:
    """One HTTPS exchange: status and body (tests replace this function)."""
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_RESPONSE_BYTES)
        except OSError:
            body = b""
        return exc.code, body


def _call(
    method: str,
    path: str,
    *,
    token: str | None,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    url = API_ROOT + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("X-GitHub-Api-Version", API_VERSION)
    request.add_header("User-Agent", "fashion-finder-admin")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        status, raw = _send(request)
    except (urllib.error.URLError, OSError) as exc:
        raise GitHubError(f"GitHub could not be reached ({type(exc).__name__})") from None
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = None
    if not 200 <= status < 300:
        message = payload.get("message") if isinstance(payload, dict) else None
        detail = str(message or "no message")[:300]
        raise GitHubError(f"GitHub answered HTTP {status}: {detail}", status)
    return status, payload


def _workflow_file(pipeline: str) -> str:
    if pipeline not in WORKFLOWS:
        raise ValueError(f"unknown pipeline {pipeline!r}")
    return WORKFLOWS[pipeline][1]


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None  # 3.11+ reads "Z"
    except ValueError:
        return None


def _run(raw: dict[str, Any]) -> dict[str, Any]:
    url = str(raw.get("html_url") or "")
    return {
        "id": raw.get("id"),
        "number": raw.get("run_number"),
        "status": str(raw.get("status") or "unknown"),
        "status_label": str(raw.get("status") or "unknown").replace("_", " "),
        "conclusion": raw.get("conclusion") or "",
        "event": raw.get("event") or "",
        "title": str(raw.get("display_title") or "")[:120],
        "branch": raw.get("head_branch") or "",
        "started_at": _time(raw.get("run_started_at") or raw.get("created_at")),
        "updated_at": _time(raw.get("updated_at")),
        "url": url if url.startswith("https://github.com/") else "",
    }


def list_runs(config: GitHubConfig, pipeline: str, *, per_page: int = 5) -> list[dict[str, Any]]:
    """The workflow's newest runs (anonymous when no token is configured)."""
    workflow_file = _workflow_file(pipeline)
    try:
        _, payload = _call(
            "GET",
            f"/repos/{config.repo}/actions/workflows/{workflow_file}/runs",
            token=config.token,
            params={"per_page": per_page},
        )
    except GitHubError as exc:
        if exc.status == 404:
            raise GitHubError(
                f"{exc} ({workflow_file} is not on the repository's default branch yet,"
                " or the token cannot see the repository)",
                404,
            ) from None
        raise
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list):
        raise GitHubError("GitHub answered without a list of runs")
    return [_run(run) for run in runs[:per_page] if isinstance(run, dict)]


def blocking_among(runs: dict[str, list[dict[str, Any]]], pipeline: str) -> dict[str, Any] | None:
    """The first run in ``runs`` (pipeline key -> its runs) that blocks a start of ``pipeline``.

    Refused: any unfinished run of the same workflow, and a run of the other workflow
    that still waits in the shared concurrency group (a newer pending run cancels it).
    """
    for key in WORKFLOWS:
        for run in runs.get(key, ()):
            if (key == pipeline and run["status"] in ACTIVE_STATUSES) or (
                key != pipeline and run["status"] in WAITING_STATUSES
            ):
                return {**run, "pipeline": key, "label": WORKFLOWS[key][0]}
    return None


def blocking_run(config: GitHubConfig, pipeline: str) -> dict[str, Any] | None:
    """An unfinished run that a new start of ``pipeline`` would queue behind or cancel."""
    for key in WORKFLOWS:
        found = blocking_among({key: list_runs(config, key, per_page=20)}, pipeline)
        if found is not None:
            return found
    return None


def refusal(blocking: dict[str, Any]) -> str:
    """Why a start waits for ``blocking`` (a ``blocking_among`` result), in plain words."""
    return (
        f"{blocking['label']} run #{blocking['number']} is"
        f" {blocking['status'].replace('_', ' ')}. The pipelines share one queue, and a new"
        " start would wait behind it or cancel a waiting run; try again when it has finished."
    )


def check_inputs(
    pipeline: str, command: str, limit: str, source: str, *, shops: dict[str, str]
) -> dict[str, str]:
    """The workflow inputs, or ValueError with a message for the admin.

    ``shops`` maps every crawlable shop key to its pipeline (clothes or deals).
    """
    if pipeline not in WORKFLOWS:
        raise ValueError("unknown pipeline")
    if command not in COMMANDS:
        raise ValueError("the command must be discover or refresh")
    limit = limit.strip()
    if not limit.isdigit() or not 1 <= int(limit) <= MAX_LIMIT:
        raise ValueError(f"the limit must be a whole number from 1 to {MAX_LIMIT}")
    source = source.strip()
    if source:
        if not _SOURCE.fullmatch(source) or source not in shops:
            raise ValueError(f"{source[:40]!r} is not a shop key the crawler can run")
        if shops[source] != pipeline:
            other = WORKFLOWS[shops[source]][0]
            raise ValueError(f"{source} belongs to the {other} pipeline; start it there")
    return {"command": command, "limit": str(int(limit)), "source": source}


def dispatch(config: GitHubConfig, pipeline: str, inputs: dict[str, str]) -> dict[str, Any]:
    """Start the workflow on the configured branch; GitHub's error text on failure."""
    if not config.token:
        raise GitHubError(f"not configured: set {TOKEN_ENV}")
    _, payload = _call(
        "POST",
        f"/repos/{config.repo}/actions/workflows/{_workflow_file(pipeline)}/dispatches",
        token=config.token,
        body={"ref": config.ref, "inputs": inputs},
    )
    details = payload if isinstance(payload, dict) else {}
    url = str(details.get("html_url") or "")
    return {
        "run_id": details.get("workflow_run_id"),
        "url": url if url.startswith("https://github.com/") else "",
    }
