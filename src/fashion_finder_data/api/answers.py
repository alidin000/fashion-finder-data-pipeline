"""Recent answers of the public read routes, kept until the catalogue changes.

Shoppers often ask the same thing again: switching back to a tab, the first page of the
Deals tab, the shop list. An answer depends on the request's parameters, the catalogue
and the source policies, so it is kept under all three. The catalogue part is the
position of SQLite's change log (``prepared.Catalogue.current_version``): any write,
from any process, moves it, and every older answer stops matching. Answers also expire
after a few minutes, because a price check grows old with the clock alone.
"""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from django.http import HttpResponse, JsonResponse

from fashion_finder_data.prepared import catalogue_for
from fashion_finder_data.source_policy import POLICY_MODE_ENV
from fashion_finder_data.storage import Database

KEEP_SECONDS = 300
MAX_ANSWERS = 256
# A larger answer is sent but not kept; a search page with its counts is about 60 KB.
MAX_ANSWER_BYTES = 1024 * 1024
# All kept answers together: the free instance has 512 MB for the photo model, the
# catalogue and these.
MAX_KEPT_BYTES = 8 * 1024 * 1024
HEADER = "X-Answer-Cache"

_answers: OrderedDict[tuple, tuple[float, bytes]] = OrderedDict()
_kept_bytes = 0
_lock = threading.Lock()


def _clock() -> float:
    return time.monotonic()


def _policy_key(policy_path: Path | None) -> tuple:
    stamp: tuple = ()
    if policy_path is not None:
        try:
            status = policy_path.stat()
            stamp = (status.st_mtime_ns, status.st_size)
        except OSError:
            stamp = ("missing",)
    return (
        str(policy_path),
        stamp,
        os.environ.get(POLICY_MODE_ENV, ""),
        os.environ.get("FASHION_FINDER_DEMO_MODE", ""),
    )


def answer(
    request,
    database: Database,
    policy_path: Path | None,
    compute: Callable[[], dict[str, Any]],
) -> HttpResponse:
    """The JSON answer for ``request``: a recent identical one, or ``compute()``.

    Errors ``compute`` raises reach the caller, and nothing is kept for them.
    """
    version = catalogue_for(database).current_version()
    if version is None:  # the catalogue cannot follow changes, so neither can this
        return JsonResponse(compute())
    key = (
        request.path,
        tuple(sorted((name, tuple(values)) for name, values in request.GET.lists())),
        database.alias,
        str(database.path),
        version,
        _policy_key(policy_path),
    )
    now = _clock()
    with _lock:
        kept = _answers.get(key)
        if kept is not None and now - kept[0] < KEEP_SECONDS:
            _answers.move_to_end(key)
            response = HttpResponse(kept[1], content_type="application/json")
            response[HEADER] = "hit"
            return response
    response = JsonResponse(compute())
    response[HEADER] = "miss"
    if len(response.content) <= MAX_ANSWER_BYTES:
        _keep(key, now, response.content)
    return response


def _keep(key: tuple, now: float, content: bytes) -> None:
    """Keep ``content``, dropping the least recently used answers over either limit."""
    global _kept_bytes
    with _lock:
        old = _answers.pop(key, None)
        if old is not None:
            _kept_bytes -= len(old[1])
        _answers[key] = (now, content)
        _kept_bytes += len(content)
        while len(_answers) > MAX_ANSWERS or _kept_bytes > MAX_KEPT_BYTES:
            _, (_, dropped) = _answers.popitem(last=False)
            _kept_bytes -= len(dropped)


def kept_bytes() -> int:
    """The size of all kept answers together."""
    with _lock:
        return _kept_bytes


def forget() -> None:
    """Drop every kept answer (tests)."""
    global _kept_bytes
    with _lock:
        _answers.clear()
        _kept_bytes = 0
