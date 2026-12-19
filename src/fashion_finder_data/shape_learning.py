"""Learn which URLs of a shop's sitemap are product pages, from a few test fetches.

A sitemap without a configured ``product_pattern`` mixes product pages with
categories, brands, blog posts and help pages. URLs of one kind share a shape:
``/hu-hu/p/{s#}`` for every Deichmann product, ``/{s}/{n}.html`` for Triumph. The
learner groups the URLs by shape, fetches two from each of the largest groups,
then spends the rest of the run on the shapes whose pages held a product and drops
the ones whose pages did not. This is how generic crawlers find product pages on a
shop they were never configured for.

A shop whose sitemaps list no products is walked from its home page instead: every
page read adds its links, product shapes are learned the same way, and pages of the
other shapes (categories) are read for more links, best yield first.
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
GONE_PROBES = 3  # a shape whose sampled pages are all gone (404) gets this many samples
COMMON_SHARE = 0.25  # a path segment shared by this share of URLs stays literal
COMMON_MIN = 3
_SLUG_NUMBER = re.compile(r"\d{3,}|-\d+$")  # product slugs usually carry a SKU or ID
# Path words that name a product page; they stay literal however rare they are.
PRODUCT_WORDS = frozenset(
    {"p", "pd", "product", "products", "produkt", "termek", "termekek", "item", "items"}
)
_SLUG_TOKEN = re.compile(r"\{[sS]#?\}")
_EXTENSION = re.compile(r"\.(html?|php|aspx?|jsp)$")  # "x.0-w" is a slug, not a file type


def common_segments(urls: Iterable[str]) -> set[tuple[int, str]]:
    """``(position, segment)`` pairs shared by many URLs: ``hu-hu``, ``p``, ``termek``."""
    urls = list(urls)
    counts: Counter[tuple[int, str]] = Counter()
    for url in urls:
        segments = urlsplit(url).path.split("/")[1:-1]  # never the last segment
        counts.update({(index, segment.lower()) for index, segment in enumerate(segments)})
    floor = max(COMMON_MIN, int(len(urls) * COMMON_SHARE))
    return {key for key, count in counts.items() if count >= floor}


def url_shape(url: str, common: set[tuple[int, str]]) -> str:
    """A coarse pattern of a URL path: ``/hu-hu/p/{s#}``, ``/{s}/{n}.html``, ``/marka/{s}/``.

    ``{n}`` is a number, ``{s#}`` a slug ending in or holding a number (a SKU or ID),
    ``{s}`` any other slug; ``{S}`` and ``{S#}`` mark a slug that starts with a capital.
    Shop software writes its page names one way, so case tells generations apart: Tisza
    Cipő's live products are ``/Compakt-Erdo``, its removed ones ``/feher-s``. Segments
    shared by many URLs, and product words, stay as they are.
    """
    segments = urlsplit(url).path.split("/")[1:]
    shape = []
    for index, segment in enumerate(segments):
        lower = segment.lower()
        if not segment:
            shape.append("")
            continue
        if index < len(segments) - 1 and ((index, lower) in common or lower in PRODUCT_WORDS):
            shape.append(lower)
            continue
        match = _EXTENSION.search(lower)
        stem, extension = (
            (lower[: match.start()], match[1]) if match and match.start() else (lower, "")
        )
        token = "{n}" if stem.isdigit() else "{s#}" if _SLUG_NUMBER.search(stem) else "{s}"
        if segment[:1].isupper() and token != "{n}":
            token = token.upper()  # {S} or {S#}
        shape.append(token + (f".{extension}" if extension else ""))
    return "/" + "/".join(shape)


@dataclass
class ShapeLearner:
    """Which URL shapes hold products, learned from the pages fetched so far."""

    queues: dict[str, deque[str]]
    shape_of: dict[str, str]
    hits: Counter[str] = field(default_factory=Counter)
    misses: Counter[str] = field(default_factory=Counter)
    # 404/410 answers: the page is gone, which says nothing about its shape. A stale
    # sitemap (Tisza Cipő's lists hundreds of removed size pages) must not condemn the
    # shapes beside it.
    gone: Counter[str] = field(default_factory=Counter)
    pending: Counter[str] = field(default_factory=Counter)
    common: set[tuple[int, str]] = field(default_factory=set)
    images: set[str] = field(default_factory=set)  # URLs with a photo in the sitemap
    listed: set[str] = field(default_factory=set)  # URLs from a "product" sitemap
    first: set[str] = field(default_factory=set)  # URLs linked from the shop's sale pages
    segments_fixed: bool = True  # False: learn common segments from the first links
    links_found: Counter[str] = field(default_factory=Counter)  # new links per shape
    pages_read: Counter[str] = field(default_factory=Counter)

    @classmethod
    def from_urls(
        cls,
        urls: list[str],
        with_images: set[str] | None = None,
        from_product_lists: set[str] | None = None,
        first: set[str] | None = None,
    ) -> ShapeLearner:
        """Group ``urls`` (best first) by shape; a sitemap photo marks its own group.

        Groups that look like products are tested first: a sitemap photo, a sitemap
        file named for products, a product word in the path or an ID in the slug.
        Size breaks ties, since products usually outnumber other pages. URLs in
        ``first`` (linked from a sale page) are fetched before the rest of every
        product shape.
        """
        learner = cls(
            {},
            {},
            common=common_segments(urls),
            images=set(with_images or ()),
            listed=set(from_product_lists or ()),
            first=set(first or ()),
        )
        learner.add(urls)
        return learner

    @classmethod
    def for_walk(cls, home_pages: list[str]) -> ShapeLearner:
        """A learner that starts from a shop's home page and grows with the links read."""
        learner = cls({}, {}, segments_fixed=False)
        learner.add(home_pages)
        return learner

    def add(self, urls: Iterable[str]) -> int:
        """Queue URLs not seen before under their shapes; returns how many were new."""
        new = [url for url in dict.fromkeys(urls) if url not in self.shape_of]
        if not self.segments_fixed and len(new) >= 10:
            # The first page of links shows the site's fixed segments (hu-hu, termek).
            self.common = common_segments(new)
            self.segments_fixed = True
        for url in new:
            shape = url_shape(url, self.common)
            if url in self.images:
                shape += " +image"
            self.queues.setdefault(shape, deque()).append(url)
            self.shape_of[url] = shape
        if new:
            ordered = sorted(
                self.queues, key=lambda shape: (-self._promise(shape), -len(self.queues[shape]))
            )
            self.queues = {shape: self.queues[shape] for shape in ordered}
        return len(new)

    def _promise(self, shape: str) -> int:
        """How much a group looks like products before any of its pages is read."""
        queue = self.queues[shape]
        words = set(shape.removesuffix(" +image").split("/"))
        return (
            2 * shape.endswith(" +image")
            + 2 * (sum(url in self.listed for url in queue) * 2 > len(queue))
            + 2 * bool(words & PRODUCT_WORDS)
            + ("{s#}" in shape or "{n}" in shape)
        )

    def tries(self, shape: str) -> int:
        return self.hits[shape] + self.misses[shape] + self.gone[shape]

    def tested(self, shape: str) -> bool:
        """A page of the shape answered with content, product or not."""
        return bool(self.hits[shape] + self.misses[shape])

    def family(self, shape: str) -> str:
        """A shape with its finest distinctions dropped: ``{s#}``, ``{S}`` as ``{s}``, no photo."""
        return _SLUG_TOKEN.sub("{s}", shape).removesuffix(" +image")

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
        """URLs to request now: the rest of every product shape, else the next probes.

        Product shapes are spent in order of promise: while a likelier shape is still
        being probed, the ones after it wait for its answer, so category pages that
        happen to list products do not use up the run before the product pages are
        confirmed. Within that order, pages linked from a sale page come first.
        """
        chosen: list[str] = []
        ready: list[str] = []
        for shape in self.queues:
            if self.is_product(shape):
                ready.append(shape)
            elif self.pending[shape]:
                break  # a likelier shape is still being probed
        for preferred in (True, False):
            for shape in ready:
                queue = self.queues[shape]
                while queue and len(chosen) < budget and (not preferred or queue[0] in self.first):
                    chosen.append(queue.popleft())
                    self.pending[shape] += 1
        probing = [
            shape for shape in self.queues if self.pending[shape] and not self.is_product(shape)
        ]
        if len(chosen) < budget and not probing:
            # Probe untried shapes once the last round has answered: one shape per family
            # first, then the siblings of families whose first shape held no product.
            # A gone page says nothing about its shape, so the shape gets another sample;
            # shapes never sampled still come first.
            untried = sorted(
                (
                    shape
                    for shape, queue in self.queues.items()
                    if queue
                    and not self.tested(shape)
                    and self.gone[shape] < GONE_PROBES
                    and not self.is_product(shape)
                ),
                key=lambda shape: self.gone[shape],
            )
            # A family counts as tried only once a page answered: gone pages prove nothing.
            busy = {self.family(shape) for shape in self.queues if self.tested(shape)}
            fresh: list[str] = []
            for shape in untried:
                family = self.family(shape)
                if family not in busy and family not in {self.family(f) for f in fresh}:
                    fresh.append(shape)
            picked = (fresh or untried)[:SHAPES_PER_ROUND]
            for round_ in range(PROBES_PER_SHAPE):  # one probe per shape first: budgets are small
                for shape in picked:
                    if self.gone[shape] and round_ >= GONE_PROBES - self.gone[shape]:
                        continue  # a resampled shape gets only its remaining samples
                    if self.queues[shape] and len(chosen) < budget:
                        chosen.append(self.queues[shape].popleft())
                        self.pending[shape] += 1
        return chosen

    def read(self, url: str, new_links: int) -> None:
        """A page of ``url``'s shape was read for links and gave ``new_links`` new ones."""
        shape = self.shape_of.get(url)
        if shape is not None:
            self.links_found[shape] += new_links
            self.pages_read[shape] += 1

    def next_hub(self) -> str | None:
        """A category page to read for links, once no product or probe is left.

        It comes from the non-product shape whose pages gave the most new links each;
        when every such shape has stopped giving links, the walk is over.
        """
        hubs = [
            shape
            for shape, queue in self.queues.items()
            if queue and self.tries(shape) and not self.is_product(shape)
        ]
        if not hubs:
            return None
        best = max(hubs, key=lambda shape: self.links_found[shape] / max(self.pages_read[shape], 1))
        if not self.links_found[best]:
            return None
        self.pending[best] += 1
        return self.queues[best].popleft()

    def forget(self, url: str) -> None:
        """A request that was never answered (budget spent, shop stopped): no verdict."""
        shape = self.shape_of.get(url)
        if shape is not None and self.pending[shape] > 0:
            self.pending[shape] -= 1

    def record(self, url: str, found_product: bool, *, gone: bool = False) -> None:
        shape = self.shape_of.get(url)
        if shape is None or self.pending[shape] <= 0:
            return
        self.pending[shape] -= 1
        if found_product:
            self.hits[shape] += 1
        elif gone:
            self.gone[shape] += 1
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
            shape: [self.hits[shape], self.misses[shape] + self.gone[shape]]
            for shape in self.queues
            if self.tries(shape)
        }
