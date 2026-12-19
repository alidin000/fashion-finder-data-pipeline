"""Learn which URLs of a shop's sitemap are product pages, from a few test fetches.

A sitemap without a configured ``product_pattern`` mixes product pages with
categories, brands, blog posts and help pages. URLs of one kind share a shape:
``/hu-hu/p/{s#}`` for every Deichmann product, ``/{s}/{n}.html`` for Triumph. The
learner groups the URLs by shape, fetches two from each of the largest groups,
then spends the rest of the run on the shapes whose pages held a product and drops
the ones whose pages did not. This is how generic crawlers find product pages on a
shop they were never configured for.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

PROBES_PER_SHAPE = 2
SHAPES_PER_ROUND = 4
MIN_HIT_RATE = 0.25  # a product shape whose pages mostly fail is dropped after this
TRIES_BEFORE_RATE = 8
COMMON_SHARE = 0.25  # a path segment shared by this share of URLs stays literal
COMMON_MIN = 3
_SLUG_NUMBER = re.compile(r"\d{3,}|-\d+$")  # product slugs usually carry a SKU or ID
# Path words that name a product page; they stay literal however rare they are.
PRODUCT_WORDS = frozenset(
    {"p", "pd", "product", "products", "produkt", "termek", "termekek", "item", "items"}
)
_EXTENSION = re.compile(r"\.(html?|php|aspx?|jsp)$")  # "x.0-w" is a slug, not a file type


def common_segments(urls: Iterable[str]) -> set[tuple[int, str]]:
    """``(position, segment)`` pairs shared by many URLs: ``hu-hu``, ``p``, ``termek``."""
    urls = list(urls)
    counts: Counter[tuple[int, str]] = Counter()
    for url in urls:
        segments = urlsplit(url).path.split("/")[1:-1]  # never the last segment
        counts.update({(index, segment.lower()) for index, segment in enumerate(segments)})
    floor = max(COMMON_MIN, int(len(urls) * COMMON_SHARE))
    return {
        key
        for key, count in counts.items()
        if count >= floor or (key[1] in PRODUCT_WORDS and count >= COMMON_MIN)
    }


def url_shape(url: str, common: set[tuple[int, str]]) -> str:
    """A coarse pattern of a URL path: ``/hu-hu/p/{s#}``, ``/{s}/{n}.html``, ``/marka/{s}/``.

    ``{n}`` is a number, ``{s#}`` a slug ending in or holding a number (a SKU or ID),
    ``{s}`` any other slug. Segments shared by many URLs stay as they are.
    """
    segments = urlsplit(url).path.split("/")[1:]
    shape = []
    for index, segment in enumerate(segments):
        lower = segment.lower()
        if not segment:
            shape.append("")
            continue
        if index < len(segments) - 1 and (index, lower) in common:
            shape.append(lower)
            continue
        match = _EXTENSION.search(lower)
        stem, extension = (
            (lower[: match.start()], match[1]) if match and match.start() else (lower, "")
        )
        token = "{n}" if stem.isdigit() else "{s#}" if _SLUG_NUMBER.search(stem) else "{s}"
        shape.append(token + (f".{extension}" if extension else ""))
    return "/" + "/".join(shape)


@dataclass
class ShapeLearner:
    """Which URL shapes hold products, learned from the pages fetched so far."""

    queues: dict[str, deque[str]]
    shape_of: dict[str, str]
    hits: Counter[str] = field(default_factory=Counter)
    misses: Counter[str] = field(default_factory=Counter)
    pending: Counter[str] = field(default_factory=Counter)

    @classmethod
    def from_urls(
        cls,
        urls: list[str],
        with_images: set[str] | None = None,
        from_product_lists: set[str] | None = None,
    ) -> ShapeLearner:
        """Group ``urls`` (best first) by shape; a sitemap photo marks its own group.

        Groups that look like products are tested first: a sitemap photo, a sitemap
        file named for products, a product word in the path or an ID in the slug.
        Size breaks ties, since products usually outnumber other pages.
        """
        common = common_segments(urls)
        queues: dict[str, deque[str]] = {}
        shape_of: dict[str, str] = {}
        for url in urls:
            shape = url_shape(url, common)
            if with_images and url in with_images:
                shape += " +image"
            queues.setdefault(shape, deque()).append(url)
            shape_of[url] = shape
        listed = from_product_lists or set()

        def promise(shape: str) -> int:
            queue = queues[shape]
            words = set(shape.removesuffix(" +image").split("/"))
            return (
                2 * shape.endswith(" +image")
                + 2 * (sum(url in listed for url in queue) * 2 > len(queue))
                + 2 * bool(words & PRODUCT_WORDS)
                + ("{s#}" in shape or "{n}" in shape)
            )

        ordered = sorted(queues, key=lambda shape: (-promise(shape), -len(queues[shape])))
        return cls({shape: queues[shape] for shape in ordered}, shape_of)

    def tries(self, shape: str) -> int:
        return self.hits[shape] + self.misses[shape]

    def family(self, shape: str) -> str:
        """A shape with its finest distinctions dropped: ``{s#}`` as ``{s}``, no photo flag."""
        return shape.replace("{s#}", "{s}").removesuffix(" +image")

    def is_product(self, shape: str) -> bool:
        """A shape is a product shape once a page of it held a product, unless most fail.

        Every shape is probed once; one that is not a product shape is never asked again.
        """
        if not self.tries(shape):
            # Untested: borrow the verdict of a tested sibling ("/p/{s#}" for "/p/{s}"), so
            # one product page is enough for its whole family.
            family = self.family(shape)
            return any(
                other != shape
                and self.family(other) == family
                and self.tries(other)
                and self._rate_ok(other)
                for other in self.queues
            )
        return self._rate_ok(shape)

    def _rate_ok(self, shape: str) -> bool:
        hits, tries = self.hits[shape], self.tries(shape)
        return bool(hits) and (tries < TRIES_BEFORE_RATE or hits / tries >= MIN_HIT_RATE)

    def next_urls(self, budget: int) -> list[str]:
        """URLs to request now: the rest of every product shape, else the next probes."""
        chosen: list[str] = []
        for shape, queue in self.queues.items():
            if not self.is_product(shape):
                continue
            while queue and len(chosen) < budget:
                chosen.append(queue.popleft())
                self.pending[shape] += 1
        probing = [
            shape for shape in self.queues if self.pending[shape] and not self.is_product(shape)
        ]
        if len(chosen) < budget and not probing:
            # Probe untried shapes once the last round has answered: one shape per family
            # first, then the siblings of families whose first shape held no product.
            untried = [
                shape
                for shape, queue in self.queues.items()
                if queue and not self.tries(shape) and not self.is_product(shape)
            ]
            busy = {self.family(shape) for shape in self.queues if self.tries(shape)}
            fresh: list[str] = []
            for shape in untried:
                family = self.family(shape)
                if family not in busy and family not in {self.family(f) for f in fresh}:
                    fresh.append(shape)
            picked = (fresh or untried)[:SHAPES_PER_ROUND]
            for _ in range(PROBES_PER_SHAPE):  # one probe per shape first: budgets are small
                for shape in picked:
                    if self.queues[shape] and len(chosen) < budget:
                        chosen.append(self.queues[shape].popleft())
                        self.pending[shape] += 1
        return chosen

    def forget(self, url: str) -> None:
        """A request that was never answered (budget spent, shop stopped): no verdict."""
        shape = self.shape_of.get(url)
        if shape is not None and self.pending[shape] > 0:
            self.pending[shape] -= 1

    def record(self, url: str, found_product: bool) -> None:
        shape = self.shape_of.get(url)
        if shape is None or self.pending[shape] <= 0:
            return
        self.pending[shape] -= 1
        if found_product:
            self.hits[shape] += 1
        else:
            self.misses[shape] += 1

    def confirmed(self, url: str) -> bool:
        """Whether the URL's shape is already known to hold products."""
        shape = self.shape_of.get(url)
        return shape is not None and self.is_product(shape)

    def finished(self) -> bool:
        return not any(self.pending.values())

    def summary(self) -> dict[str, list[int]]:
        """``{shape: [hits, misses]}`` for every shape tried, for the run report."""
        return {
            shape: [self.hits[shape], self.misses[shape]]
            for shape in self.queues
            if self.tries(shape)
        }
