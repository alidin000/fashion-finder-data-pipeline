"""Server-rendered admin pages: start the crawl pipelines and see each shop's health.

The site (``admin_site``) wraps every view for active staff users only. Nothing here
logs, shows or stores the GitHub token (``github_actions``).
"""

from __future__ import annotations

import logging

from django.contrib import messages
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from fashion_finder_data import github_actions as gh
from fashion_finder_data.api.views import _config
from fashion_finder_data.shop_checks import department_pipeline
from fashion_finder_data.shop_health import shop_health as health_rows
from fashion_finder_data.shop_health import summary
from fashion_finder_data.sources import CRAWL_SOURCES, NON_RETAIL_SOURCES

audit_log = logging.getLogger("fashion_finder_data.admin.audit")
TOKEN_DOCS = (
    "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/"
    "managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token"
)


def _shops() -> dict[str, str]:
    """Every shop the crawler can run, with its pipeline."""
    return {key: department_pipeline(key) for key in CRAWL_SOURCES if key not in NON_RETAIL_SOURCES}


def pipelines(site, request):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    try:
        config, config_error = gh.github_config(), None
    except ValueError as exc:
        config, config_error = None, str(exc)
    shops = _shops()
    cards = []
    for key, (label, workflow_file) in gh.WORKFLOWS.items():
        runs, error = [], None
        if config is not None:
            try:
                runs = gh.list_runs(config, key, per_page=5)
            except gh.GitHubError as exc:
                error = str(exc)
        active = next((run for run in runs if run["status"] in gh.ACTIVE_STATUSES), None)
        cards.append(
            {
                "key": key,
                "label": label,
                "workflow_file": workflow_file,
                "workflow_url": config.runs_url(workflow_file) if config else "",
                "runs": runs,
                "error": error,
                "active": active,
                "shops": sorted(shop for shop, pipeline in shops.items() if pipeline == key),
            }
        )
    context = {
        **site.each_context(request),
        "title": "Pipelines",
        "cards": cards,
        "config": config,
        "config_error": config_error,
        "token_env": gh.TOKEN_ENV,
        "repo_env": gh.REPO_ENV,
        "ref_env": gh.REF_ENV,
        "default_repo": gh.DEFAULT_REPO,
        "token_docs": TOKEN_DOCS,
        "max_limit": gh.MAX_LIMIT,
    }
    return TemplateResponse(request, "catalogue/admin/pipelines.html", context)


def start_pipeline(site, request):
    """POST only: start one workflow, unless a run is unfinished or GitHub refuses."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    back = redirect("admin:pipelines")
    try:
        config = gh.github_config()
        inputs = gh.check_inputs(
            request.POST.get("pipeline", ""),
            request.POST.get("command", ""),
            request.POST.get("limit", ""),
            request.POST.get("source", ""),
            shops=_shops(),
        )
    except ValueError as exc:
        messages.error(request, f"Not started: {exc}.")
        return back
    pipeline = request.POST["pipeline"]
    label = gh.WORKFLOWS[pipeline][0]
    if not config.configured:
        messages.error(request, f"Not started: GitHub is not configured (set {gh.TOKEN_ENV}).")
        return back
    try:
        blocking = gh.blocking_run(config, pipeline)
    except gh.GitHubError as exc:
        messages.error(request, f"Not started: could not check the running workflows. {exc}")
        return back
    if blocking is not None:
        messages.error(
            request,
            f"Not started: {blocking['label']} run #{blocking['number']} is"
            f" {blocking['status'].replace('_', ' ')}. The pipelines share one queue, and a"
            " new start would wait behind it or cancel a waiting run; try again when it"
            " has finished.",
        )
        return back
    try:
        result = gh.dispatch(config, pipeline, inputs)
    except gh.GitHubError as exc:
        audit_log.info(
            "pipeline start refused user=%s pipeline=%s inputs=%s status=%s",
            request.user.get_username(),
            pipeline,
            inputs,
            exc.status,
        )
        messages.error(request, f"GitHub refused to start {label}: {exc}")
        return back
    audit_log.info(
        "pipeline started user=%s pipeline=%s inputs=%s run=%s",
        request.user.get_username(),
        pipeline,
        inputs,
        result["run_id"],
    )
    shop = inputs["source"] or "every shop"
    where = f" Run: {result['url']}" if result["url"] else " It appears below within a minute."
    messages.success(
        request,
        f"Started {label}: {inputs['command']}, limit {inputs['limit']}, {shop}.{where}",
    )
    return back


FILTERS = {
    "changed": ("Changed", lambda row: bool(row["changes"])),
    "failing": ("Failing or blocked", lambda row: row["failing"]),
}


def shop_health(site, request):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    database, _ = _config()
    rows = health_rows(database)
    totals = summary(rows)
    active = [name for name in FILTERS if request.GET.get(name) == "1"]
    for name in active:
        rows = [row for row in rows if FILTERS[name][1](row)]
    try:
        repo = gh.github_config().repo
    except ValueError:
        repo = gh.DEFAULT_REPO
    for row in rows:
        run = row["latest"].run_id if row["latest"] else ""
        # GitHub run ids are numbers; a local run's id is a random hex string.
        row["run_url"] = f"https://github.com/{repo}/actions/runs/{run}" if run.isdigit() else ""
    context = {
        **site.each_context(request),
        "title": "Shop health",
        "rows": rows,
        "totals": totals,
        "filters": [(name, label, name in active) for name, (label, _) in FILTERS.items()],
        "filtered": bool(active),
    }
    return TemplateResponse(request, "catalogue/admin/shop_health.html", context)
