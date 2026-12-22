"use client";

/* eslint-disable @next/next/no-img-element -- Do not proxy retailer images; previews are local blob URLs. */

import { CSSProperties, FormEvent, KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent, memo, PointerEvent as ReactPointerEvent, useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { EXAMPLE_SEARCHES, exampleSearch } from "./_components/example-searches";
import { Icon } from "./_components/icons";
import { LiveFilters, SortSelect } from "./_components/live-filters";
import { SiteFooter } from "./_components/site-footer";
import { SiteHeader } from "./_components/site-header";
import { clickEvent, errorEvent, MetricEvent, searchEvent, SearchType } from "../lib/analytics";
import { Box, boxFromPoints, containedRect, CROP_PRESETS, fitSide, imagePoint, keyBox, overlayRect, pixelBox, Point, Rect, sameGeometry } from "../lib/crop";
import { Alternative, categoryName, MatchType, matchLabel, parsePhotoQuery, PhotoQuery, priceFreshness, understandingLabel, variantLabel } from "../lib/photo";
import { lookReading, LookReading, parseInterpretation } from "../lib/look";
import { countText } from "../lib/paging";
import { parseSearchInput } from "../lib/query";
import { parseRecheck, RecheckNote, recheckNote, staleOfferIds, withRechecked } from "../lib/recheck";
import { resultsHeading } from "../lib/results";
import { activeFilters, droppedText, type Facets, moveUnderstood, parseFacets, parseUnderstood, rescueFilters, showingText, withoutFilters } from "../lib/filters";
import { effectiveSort, EMPTY_SEARCH, ON_SALE_SEARCH, SearchState, searchFromUrl, searchToUrl, typedSearch } from "../lib/search-url";
import { dealLabels, parseDeal } from "../lib/deals";
import { tabMemory } from "../lib/tab-memory";

type Offer = {
  id: number;
  source_key: string;
  source_name?: string;
  title: string;
  category: string | null;
  price_amount: string;
  currency: "HUF";
  // Checked with parseDeal before use: the API is a separate system.
  deal?: unknown;
  source_url: string;
  image_urls: string[];
  colour_names: string[];
  size_options: string[];
  availability_status: "in_stock" | "out_of_stock" | "unknown";
  last_checked_at?: string;
  match_type: MatchType;
  attribution: string | null;
  variant_count?: number;
  variant_colours?: string[];
};

// A shop the API can show offers from now (GET /api/v1/shops), for the shop filter.
type Shop = { key: string; name: string; offers: number };

// `understood` and `facets` come from the word search (search-contract, 2026-12-19); both are checked in lib/filters.ts.
type SearchResponse = { items: Offer[]; next_cursor: string | null; preferred_category?: string; query?: unknown; interpreted_query?: unknown; interpretation?: unknown; understood?: unknown; facets?: unknown };

// Where a text search came from: typed words (or a Try chip), the live filters, the address
// (a link, reload, Back), or a second run that lets the words' size or gender win.
type Origin = "words" | "toolbar" | "address" | "rerun";
type SearchContext = { chosen: SearchState; origin: Origin; showing: string };
// A text or look search as it was last shown, kept by lib/tab-memory.ts for a quick return.
type KeptSearch = { chosen: SearchState; items: Offer[]; nextCursor: string | null; facets: Facets | null; showing: string; dropped: string[]; look: LookReading | null; resultSize: string; resultsAt: Date | null; pageParams: string | null };

// The photo endpoint reads shop, category, colour, size and a highest price, nothing else.
const PHOTO_FILTERS = new Set(["category", "colour", "size", "maxPrice", "source"]);

// The preview uses object-fit: contain, so find where the photo really sits in its frame.
function measure(element: HTMLImageElement | null): { frame: DOMRect; image: Rect } | null {
  if (!element || !element.naturalWidth) return null;
  const frame = element.getBoundingClientRect();
  return { frame, image: containedRect(frame.width, frame.height, element.naturalWidth, element.naturalHeight) };
}

// Keep the old state object when the numbers are unchanged, so pointermove does not re-render for nothing.
const keepIfSame = <T extends Box | Rect>(next: T | null) => (old: T | null) => (sameGeometry(old, next) ? old : next);

const MAX_UPLOAD_SIDE = 1024;
// Photo search shows five matches, the number the release gate measures; up to 20 are fetched
// at once so "Show more" is instant and does not run the model again.
const PHOTO_SHOWN = 5;
const PHOTO_FETCHED = 20;

// Re-encode every upload: EXIF rotation is applied, metadata such as GPS is dropped, only the crop is kept
// and the long side is at most 1024 px. Throws when the browser cannot decode the photo.
async function normalisedPhoto(file: File, box: Box | null): Promise<File> {
  // An engine that predates the "from-image" value rejects the option itself (TypeError), not the photo; decode with its default then.
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" }).catch((cause: unknown) => {
    if (cause instanceof TypeError) return createImageBitmap(file);
    throw cause;
  });
  try {
    const { sx, sy, sw, sh } = box ? pixelBox(box, bitmap.width, bitmap.height) : { sx: 0, sy: 0, sw: bitmap.width, sh: bitmap.height };
    const { width, height } = fitSide(sw, sh, MAX_UPLOAD_SIDE);
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas is unavailable.");
    // JPEG has no transparency: paint see-through PNG backgrounds white, not black.
    context.fillStyle = "#fff";
    context.fillRect(0, 0, width, height);
    context.imageSmoothingQuality = "high";
    context.drawImage(bitmap, sx, sy, sw, sh, 0, 0, width, height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
    if (!blob) throw new Error("The photo could not be encoded.");
    return new File([blob], "photo.jpg", { type: "image/jpeg" });
  } finally {
    bitmap.close();
  }
}

// Errors arrive as {"detail": "..."}, but a proxy may answer with HTML or nothing (e.g. a 413), so never assume JSON.
async function errorDetail(response: Response): Promise<string | null> {
  const body: unknown = await response.json().catch(() => null);
  return body && typeof body === "object" && "detail" in body && typeof body.detail === "string" && body.detail.trim() ? body.detail : null;
}

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const OFFLINE = "The search service did not answer. It may be starting up, so try again in a moment.";
const CATALOGUE_PENDING = "Photo search is not available yet. Try a text search for now.";
const FILTER_KEYS = ["category", "colour", "size", "gender", "min_price", "max_price", "source", "on_sale"];
const money = new Intl.NumberFormat("hu-HU", { maximumFractionDigits: 0 });
const checkedDate = new Intl.DateTimeFormat("hu-HU", { dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Budapest" });
const pct = (value: number) => Math.round(value * 100);

// The forint amount without its unit; the card sets "Ft" apart on the price tag.
function formatHuf(amount: string) {
  const [whole, fraction] = amount.split(".");
  return `${money.format(BigInt(whole))}${fraction ? `,${fraction}` : ""}`;
}

function sourceName(key: string) {
  const names: Record<string, string> = { hm: "H&M", pullandbear: "Pull&Bear", zara: "Zara", reserved: "Reserved", sinsay: "Sinsay", mohito: "Mohito", house: "House", cropp: "Cropp", aboutyou: "ABOUT YOU", answear: "Answear", demo: "Local demo", practice: "Practice data" };
  return names[key] ?? key;
}

// Demo and practice offers are not for sale and their links do not resolve.
const SAMPLE_LABELS: Record<string, string> = { demo: "Sample item", practice: "Practice item" };

// Retailer images get no referrer and fall back to the placeholder when the CDN refuses them or the URL is gone.
// `stagger` is the card position within its batch; the CSS turns it into an entrance delay, capped so long grids never wait.
// `searchType` decides the match badge: photo results say how alike they are, word results say nothing.
// `sizeChosen`: the size the results were filtered by. Shops that list no sizes still match it, so
// their cards say the size could not be checked.
function OfferCard({ item, stagger, searchType, onOpen, now, note, sizeChosen }: { item: Offer; stagger: number; searchType: SearchType; onOpen: (sourceKey: string) => void; now: Date | null; note?: RecheckNote; sizeChosen: string }) {
  const [imageFailed, setImageFailed] = useState(false);
  const image = imageFailed ? undefined : item.image_urls[0];
  const variants = variantLabel(item.variant_count ?? 0, item.variant_colours);
  const freshness = now ? priceFreshness(item.last_checked_at, now) : null;
  const sample = SAMPLE_LABELS[item.source_key];
  const stock = item.availability_status === "in_stock" ? "In stock" : item.availability_status === "out_of_stock" ? "Out of stock" : "Stock not confirmed";
  const shop = item.source_name ?? sourceName(item.source_key);
  const match = matchLabel(searchType, item.match_type);
  const deal = parseDeal(item.deal);
  const dealText = deal ? dealLabels(deal, formatHuf) : null;
  // The older price, struck through: a live re-check's previous price, or the deal's reference price.
  const was = (note?.kind === "changed" ? note.text : dealText?.was ?? "").replace(/^Was /, "");
  const onSale = Boolean(dealText) || note?.kind === "changed";
  // With policies open, every offer's credit is "Product data and photos: <shop>", which only
  // repeats the shop line; a policy's own wording still shows.
  const credit = item.attribution && item.attribution !== `Product data and photos: ${shop}` ? item.attribution : null;
  return (
    <article className={note?.kind === "gone" ? "offer-card is-gone" : "offer-card"} style={{ "--i": stagger } as CSSProperties}>
      <div className="offer-image">
        {image ? <img src={image} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setImageFailed(true)} /> : <div className="image-placeholder"><Icon name="coat-hanger" size={28} /><small className="caption-5">No photo</small></div>}
        {dealText && <span className={`deal-pill caption-3${deal?.basis === "tracked" ? " tracked" : ""}`} title={dealText.source}>{dealText.badge}<span className="visually-hidden">. {dealText.source}</span></span>}
        {match && <span className="match-pill caption-4">{match}</span>}
        {variants && <span className="variant-pill caption-4" title={item.variant_colours?.length ? `Also in: ${item.variant_colours.join(", ")}` : "Similar listings of this product from the same shop"}>{variants}<span className="visually-hidden">{item.variant_colours?.length ? `: also in ${item.variant_colours.join(", ")}` : " similar listings of this product"}</span></span>}
      </div>
      <div className="offer-info">
        <span className="offer-source caption-3" title={item.attribution ?? undefined}>{shop}</span>
        <h3 lang="hu" className="offer-title body-6">
          {sample ? item.title : <a className="offer-link" href={item.source_url} target="_blank" rel="noopener noreferrer" onClick={() => onOpen(item.source_key)}>{item.title}<span className="visually-hidden" lang="en"> at {shop}, opens the shop&apos;s page</span></a>}
        </h3>
        <p className="offer-price">
          <strong className={`price-now body-1${onSale ? " on-sale" : ""}`}>{formatHuf(item.price_amount)} Ft</strong>
          {was && <span className="price-was caption-2" title={dealText?.source}><span className="visually-hidden">Was </span><s>{was}</s></span>}
        </p>
        <p className="offer-meta caption-5"><span className="meta-row">
          {freshness ? <time className={freshness.stale ? "meta-part freshness stale" : "meta-part freshness"} dateTime={item.last_checked_at} title={`Checked ${checkedDate.format(new Date(item.last_checked_at ?? ""))}`}>{freshness.stale && <Icon name="warning" size={12} />}{freshness.text}{freshness.stale && <span className="visually-hidden">; the price may have changed</span>}</time> : null}
          <span className="meta-part">{freshness && <span className="visually-hidden">, </span>}{stock}</span>
          {sample && <span className="meta-part demo-item-label"><span className="visually-hidden">, </span>{sample}</span>}
        </span></p>
        {note && note.kind !== "changed" && <p className={`recheck-note caption-5 ${note.kind}`}>{note.kind === "checking" && <span className="recheck-dot" aria-hidden="true" />}{note.text}</p>}
        {sizeChosen && !item.size_options?.length && <p className="offer-meta size-note caption-5">Size not listed: check the shop</p>}
        {credit && <p className="offer-meta caption-5">{credit}</p>}
      </div>
    </article>
  );
}

// Memoised so typing in the search form does not re-render every card. Cards from `firstNew` on are
// the latest batch (a new search, "Load more" or "Show more"); they stagger from zero, so the first
// new card appears at once. Earlier cards have finished their entrance and keep it.
// While a changed filter loads, the old cards stay, dimmed (`updating`), instead of a blank list.
const OfferGrid = memo(function OfferGrid({ items, firstNew, searchType, onOpen, now, notes, sizeChosen, updating }: { items: Offer[]; firstNew: number; searchType: SearchType; onOpen: (sourceKey: string) => void; now: Date | null; notes: Record<number, RecheckNote>; sizeChosen: string; updating: boolean }) {
  return <div className={updating ? "offer-grid is-updating" : "offer-grid"}>{items.map((item, index) => <OfferCard key={item.id} item={item} stagger={Math.max(index - firstNew, 0)} searchType={searchType} onOpen={onOpen} now={now} note={notes[item.id]} sizeChosen={sizeChosen} />)}</div>;
});

// Shaped like an offer card: photo, shop, title and price.
function LoadingGrid() {
  return <div className="offer-grid loading-grid" aria-hidden="true">{[0, 1, 2, 3, 4].map((key) => <div className="offer-card skeleton" key={key}><div className="offer-image" /><div className="offer-info"><span className="skeleton-line" /><span className="skeleton-line" /><span className="skeleton-line" /></div></div>)}</div>;
}

export default function Home() {
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Offer[]>([]);
  const [shown, setShown] = useState<number | null>(null);
  const [firstNew, setFirstNew] = useState(0);
  const [resultsAt, setResultsAt] = useState<Date | null>(null);
  const [look, setLook] = useState<LookReading | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [status, setStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  // What is loading: a new first page (the old cards stay, dimmed) or the next page.
  const [loadingPage, setLoadingPage] = useState<"first" | "more">("first");
  // Where the text search in flight came from; a filter change does not lock the Search button.
  const [loadingOrigin, setLoadingOrigin] = useState<Origin>("words");
  // The live filters' counts from the first page of the latest word search; null for photo and look results.
  const [facets, setFacets] = useState<Facets | null>(null);
  // "football shoes · Men · size 42" once words were read into the filters; words the API left out.
  const [showing, setShowing] = useState("");
  const [dropped, setDropped] = useState<string[]>([]);
  // The size the shown results were filtered by.
  const [resultSize, setResultSize] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [photoMessage, setPhotoMessage] = useState("");
  const [photoBusy, setPhotoBusy] = useState(false);
  const [photoQuery, setPhotoQuery] = useState<PhotoQuery | null>(null);
  const [highlight, setHighlight] = useState<Box | null>(null);
  const [photoCapability, setPhotoCapability] = useState(false);
  const [lookCapability, setLookCapability] = useState(false);
  const [matchByLook, setMatchByLook] = useState(false);
  // The photo search opens from the camera button beside Search.
  const [photoOpen, setPhotoOpen] = useState(false);
  // Which kind of search the results area shows, and a counter that asks for the jump to it.
  const [searchKind, setSearchKind] = useState<SearchType>("text");
  const [jumpRequest, setJumpRequest] = useState(0);
  // Pages loaded by themselves since the search or the last press of the button (lib/paging.ts).
  // Sits just after the last card; nearing it loads the next page.
  const moreTrigger = useRef<HTMLDivElement | null>(null);
  const [cropMode, setCropMode] = useState(false);
  const [crop, setCrop] = useState<Box | null>(null);
  const [draftCrop, setDraftCrop] = useState<Box | null>(null);
  const [imageRect, setImageRect] = useState<Rect | null>(null);
  const previewImage = useRef<HTMLImageElement | null>(null);
  const drag = useRef<{ pointerId: number; start: Point } | null>(null);
  const [analyticsEnabled, setAnalyticsEnabled] = useState(false);
  const [demoMode, setDemoMode] = useState(false);
  const [healthKnown, setHealthKnown] = useState(false);
  // Live price re-checks (lib/recheck.ts): hours after which a shown price is read again, null when off.
  const [recheckAfter, setRecheckAfter] = useState<number | null>(null);
  const [notes, setNotes] = useState<Record<number, RecheckNote>>({});
  const recheckAsked = useRef<Set<number>>(new Set());
  const rechecking = useRef(false);
  const [shops, setShops] = useState<Shop[] | null>(null);
  // The latest search, text or photo: the live filters show it and change it.
  const [searched, setSearched] = useState<SearchState | null>(null);
  // The same, updated at once, so quick changes in a row build on each other, not on a stale render.
  const latest = useRef<SearchState>(EMPTY_SEARCH);
  // Re-runs the request that last failed, and repeats the last photo search with other filters.
  const retryRequest = useRef<(() => void) | null>(null);
  // "Your finds": the retry and clear-filters buttons vanish once pressed, so focus moves here.
  const resultsTitle = useRef<HTMLHeadingElement | null>(null);
  const lastPhotoSearch = useRef<{ box: Box | null; manual: boolean }>({ box: null, manual: false });
  // The address search last run or shown; null until the first look at the address.
  const appliedSearch = useRef<string | null>(null);
  const requestSerial = useRef(0);
  const inFlight = useRef<AbortController | null>(null);
  const lastTextParams = useRef<URLSearchParams | null>(null);
  const lastSearchType = useRef<SearchType>("text");
  // Whether /health allows the coarse metrics; null until it answers. A search from the address
  // starts without waiting for /health, so its metrics wait here until the answer is known.
  const metricsAllowed = useRef<boolean | null>(null);
  const waitingMetrics = useRef<MetricEvent[]>([]);

  const postMetric = useCallback((event: MetricEvent) => {
    void fetch(`${API_BASE}/api/v1/events`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(event),
      keepalive: true,
    }).catch(() => undefined);
  }, []);

  const sendMetric = useCallback((event: MetricEvent) => {
    if (metricsAllowed.current === null) waitingMetrics.current.push(event);
    else if (metricsAllowed.current) postMetric(event);
  }, [postMetric]);

  // Called once /health has answered, or failed (no metrics then).
  const settleMetrics = useCallback((allowed: boolean) => {
    metricsAllowed.current = allowed;
    const waiting = waitingMetrics.current;
    waitingMetrics.current = [];
    if (allowed) waiting.forEach(postMetric);
  }, [postMetric]);

  const openOffer = useCallback((sourceKey: string) => sendMetric(clickEvent(lastSearchType.current, sourceKey)), [sendMetric]);

  useEffect(() => {
    return () => {
      if (preview) URL.revokeObjectURL(preview);
    };
  }, [preview]);

  useEffect(() => {
    void fetch(`${API_BASE}/api/v1/health`)
      .then((response) => response.json())
      .then((health: { image_search?: string; text_to_image?: string; analytics_enabled?: boolean; demo_mode?: boolean; live_recheck?: string; recheck_after_hours?: number }) => {
        setPhotoCapability(health.image_search === "available");
        setLookCapability(health.text_to_image === "available");
        setAnalyticsEnabled(health.analytics_enabled === true);
        settleMetrics(health.analytics_enabled === true);
        setDemoMode(health.demo_mode === true);
        const after = health.recheck_after_hours;
        setRecheckAfter(health.live_recheck === "available" && typeof after === "number" && after > 0 ? after : null);
        if (health.demo_mode !== true) {
          void fetch(`${API_BASE}/api/v1/shops`)
            .then((response) => (response.ok ? response.json() : null))
            .then((body: { shops?: Shop[] } | null) => {
              const list = body?.shops?.filter((shop) => typeof shop?.key === "string" && typeof shop?.name === "string");
              if (list?.length) setShops(list);
            })
            .catch(() => undefined);
        }
      })
      .catch(() => {
        setPhotoCapability(false);
        settleMetrics(false);
      })
      .finally(() => setHealthKnown(true));
  }, [settleMetrics]);

  useEffect(() => {
    const remeasure = () => setImageRect(keepIfSame(measure(previewImage.current)?.image ?? null));
    window.addEventListener("resize", remeasure);
    return () => window.removeEventListener("resize", remeasure);
  }, []);

  // The footer rises into place once, when it scrolls into view. The search and results are what
  // shoppers came for, so they never wait on this. Anything already on screen at load is left as
  // rendered, so the first paint never waits on this script.
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        entry.target.classList.add("is-revealed");
        observer.unobserve(entry.target);
      }
    }, { rootMargin: "0px 0px -48px 0px" });
    for (const element of document.querySelectorAll<HTMLElement>("[data-reveal]")) {
      if (element.classList.contains("is-revealed") || element.getBoundingClientRect().top < window.innerHeight) continue;
      element.classList.add("reveal-pending");
      observer.observe(element);
    }
    return () => observer.disconnect();
  }, []);

  // A search the shopper starts takes them to its results: the page returns to where the short
  // search bar sits just under the header, with the heading and filters below it, without motion if
  // asked, and focus moves to the heading.
  useEffect(() => {
    if (!jumpRequest) return;
    scrollToResultsTop();
    resultsTitle.current?.focus({ preventScroll: true });
  }, [jumpRequest]);

  // On a phone the photo panel opens below the form: bring it on screen, without motion if asked.
  useEffect(() => {
    if (!photoOpen) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    document.getElementById("photo-panel")?.scrollIntoView({ block: "nearest", behavior: reduce ? "instant" : "smooth" });
  }, [photoOpen]);

  function pointerPoint(event: ReactPointerEvent<HTMLDivElement>): Point | null {
    const measured = measure(previewImage.current);
    if (!measured) return null;
    setImageRect(keepIfSame(measured.image));
    return imagePoint(event.clientX - measured.frame.left, event.clientY - measured.frame.top, measured.image);
  }

  // The shopper's own box replaces what the last search focused on.
  function chooseCrop(box: Box | null) {
    setCrop(box);
    setHighlight(null);
  }

  // Track one pointer and the primary button only, so a second finger or a right-click cannot hijack the crop.
  function startCrop(event: ReactPointerEvent<HTMLDivElement>) {
    if (drag.current || event.button !== 0) return;
    const point = pointerPoint(event);
    if (!point) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointerId: event.pointerId, start: point };
    setDraftCrop(null);
  }

  function moveCrop(event: ReactPointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    const point = pointerPoint(event);
    if (point) setDraftCrop(keepIfSame(boxFromPoints(active.start, point)));
  }

  function endCrop(event: ReactPointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    const point = pointerPoint(event);
    const box = point ? boxFromPoints(active.start, point) : null;
    drag.current = null;
    setDraftCrop(null);
    if (box) chooseCrop(box);
  }

  // The browser took the gesture or capture was lost: drop the drag and keep the previous crop.
  function cancelCrop(event: ReactPointerEvent<HTMLDivElement>) {
    if (drag.current?.pointerId !== event.pointerId) return;
    drag.current = null;
    setDraftCrop(null);
  }

  function nudgeCrop(event: ReactKeyboardEvent<HTMLDivElement>) {
    const next = crop && keyBox(crop, event.key, event.shiftKey);
    if (!next) return;
    event.preventDefault();
    setCrop(next);
  }

  function toggleCropMode() {
    drag.current = null;
    setDraftCrop(null);
    setCropMode((on) => !on);
  }

  // The top of the results: the search bar just under the sticky header, without motion if asked.
  function scrollToResultsTop() {
    const hero = document.querySelector<HTMLElement>(".search-hero");
    const header = document.querySelector<HTMLElement>(".site-header");
    if (!hero) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const top = hero.getBoundingClientRect().top + window.scrollY - (header?.offsetHeight ?? 0);
    window.scrollTo({ top: Math.max(0, top), behavior: reduce ? "instant" : "smooth" });
  }

  // Text, look, photo and load-more share one controller: a newer request aborts the older one,
  // and a late answer from an outdated request is ignored.
  function begin() {
    inFlight.current?.abort();
    const controller = new AbortController();
    inFlight.current = controller;
    const serial = ++requestSerial.current;
    setBusy(true);
    return { signal: controller.signal, stale: () => serial !== requestSerial.current };
  }

  // Built from the search passed in, never the live form: a search from the address or a cleared
  // filter runs before React has applied the matching form state.
  function filterParams(chosen: Pick<SearchState, "query" | "category" | "colour" | "size" | "gender" | "minPrice" | "maxPrice" | "source" | "onSale">) {
    const params = new URLSearchParams();
    if (chosen.query.trim()) params.set("q", chosen.query.trim());
    if (chosen.category) params.set("category", chosen.category);
    if (chosen.colour.trim()) params.set("colour", chosen.colour.trim());
    if (chosen.size.trim()) params.set("size", chosen.size.trim());
    if (chosen.gender) params.set("gender", chosen.gender);
    if (chosen.minPrice) params.set("min_price", chosen.minPrice);
    if (chosen.maxPrice) params.set("max_price", chosen.maxPrice);
    if (chosen.source) params.set("source", chosen.source);
    if (chosen.onSale) params.set("on_sale", "1");
    return params;
  }

  // The words in the box with the filters of the latest search.
  function currentSearch(): SearchState {
    return { ...latest.current, query, look: matchByLook && lookCapability };
  }

  // Shows a search the server read differently (words moved into filters, a budget found) as
  // the search it is, in the controls and the address, without a new history entry.
  function adopt(next: SearchState) {
    latest.current = next;
    setSearched(next);
    setQuery(next.query);
    const address = `?${searchToUrl(next)}`;
    if (address !== window.location.search) window.history.replaceState(null, "", `${address}${window.location.hash}`);
    appliedSearch.current = window.location.search;
  }

  // "search/look" ranks product photos by the description instead of matching words in titles; it has no cursor.
  // `context` is the search a first page belongs to; load-more pages have none.
  async function runSearch(path: "search" | "search/look", params: URLSearchParams, cursor?: string, context?: SearchContext) {
    retryRequest.current = () => void runSearch(path, params, cursor, context);
    const { signal, stale } = begin();
    setStatus("loading");
    setLoadingPage(cursor ? "more" : "first");
    setError("");
    setPhotoMessage("");
    setPhotoBusy(false);
    if (!cursor) {
      // Text cards stay on screen, dimmed, until the new ones arrive; photo matches make way at once.
      if (shown !== null) {
        setItems([]);
        setShown(null);
      }
      setNextCursor(null);
    }
    const request = new URLSearchParams(params);
    if (cursor) request.set("cursor", cursor);
    const fail = (message: string, code: number | null) => {
      if (stale()) return;
      // A failed first page leaves no cards that the filters above no longer describe.
      if (!cursor) {
        setItems([]);
        setLook(null);
        setShowing("");
        setDropped([]);
      }
      setError(message);
      setStatus("error");
      sendMetric(errorEvent("text", code));
    };
    try {
      const response = await fetch(`${API_BASE}/api/v1/${path}?${request}`, { cache: "no-store", signal });
      if (!response.ok) return fail((await errorDetail(response)) ?? `Search failed (${response.status}).`, response.status);
      const result = (await response.json().catch(() => null)) as SearchResponse | null;
      if (!result) return fail("The search response could not be read.", null);
      if (stale()) return;
      if (!cursor && context) {
        let shownSearch = context.chosen;
        let showingLine = context.showing;
        let droppedWords: string[] = [];
        if (path === "search") {
          // "men's football shoes 42": Men and 42 move into the filters, "football shoes" stays as words.
          const understood = parseUnderstood(result.understood);
          const moved = moveUnderstood(context.chosen, understood, context.origin === "words");
          if (moved?.rerun) {
            runTextSearch(moved.next, "replace", "rerun", showingText(moved.next));
            return;
          }
          if (moved) {
            shownSearch = moved.next;
            showingLine = showingText(moved.next);
          }
          droppedWords = understood?.dropped ?? [];
          setLook(null);
        } else {
          // Look search reports the English words the model received and how it read the rest.
          const interpretation = parseInterpretation(result.interpretation);
          setLook(lookReading(result.interpreted_query, interpretation, params.get("q") ?? ""));
          // A budget the server found in the words fills an empty price limit.
          if (interpretation?.maxPrice != null && !params.has("max_price")) shownSearch = { ...shownSearch, maxPrice: String(Math.round(interpretation.maxPrice)) };
        }
        if (shownSearch !== context.chosen) adopt(shownSearch);
        setShowing(showingLine);
        setDropped(droppedWords);
        setResultSize(shownSearch.size.trim());
        setFacets(parseFacets(result.facets));
        setShown(null);
      }
      if (result.items.some((item) => item.source_key === "demo")) setDemoMode(true);
      setFirstNew(cursor ? items.length : 0);
      setItems((old) => (cursor ? [...old, ...result.items] : result.items));
      setResultsAt(new Date());
      setNextCursor(path === "search" ? result.next_cursor : null);
      setStatus("ready");
      lastSearchType.current = "text";
      if (cursor) return;
      // The server cursor is bound to these exact filters, so Load more must reuse them, not the live form.
      if (path === "search") lastTextParams.current = params;
      sendMetric(searchEvent("text", FILTER_KEYS.some((key) => params.has(key)), result.items.length));
    } catch {
      fail(OFFLINE, null);
    } finally {
      if (!stale()) setBusy(false);
    }
  }

  // Shows a search in the box and the filters and runs it. "push" gives a new search its own history
  // entry, so Back returns to the one before; "replace" corrects the current one; a search read from
  // the address (a link, reload, Back) keeps it. Typed words and Try chips jump to the results;
  // a filter change keeps the page where it is.
  function runTextSearch(chosen: SearchState, history: "push" | "replace" | "keep", origin: Origin, showingLine = "") {
    latest.current = chosen;
    setQuery(chosen.query);
    setMatchByLook(chosen.look);
    setLoadingOrigin(origin);
    const address = `?${searchToUrl(chosen)}`;
    // #results opens a shared link at the results, not at the top of the page.
    if (address !== window.location.search) {
      if (history === "push") window.history.pushState(null, "", `${address}#results`);
      else if (history === "replace") window.history.replaceState(null, "", `${address}${window.location.hash}`);
    }
    appliedSearch.current = window.location.search;
    setSearched(chosen);
    setSearchKind("text");
    if (origin === "words") setJumpRequest((count) => count + 1);
    const params = filterParams(chosen);
    params.set("limit", "20");
    const context = { chosen, origin, showing: showingLine };
    // Look search ranks photos and knows nothing of prices over time or who clothes are for, so
    // those filters use the word search.
    if (chosen.look && lookCapability && !chosen.onSale && !chosen.gender && !chosen.minPrice) {
      void runSearch("search/look", params, undefined, context);
      return;
    }
    params.set("sort", effectiveSort(chosen));
    void runSearch("search", params, undefined, context);
  }

  // After a filter change the filters stay in sight: if the page was scrolled past them, it returns
  // to the top of the results.
  function keepToolbarInView() {
    const toolbar = document.querySelector<HTMLElement>("#results .live-filters");
    const header = document.querySelector<HTMLElement>(".site-header");
    if (!toolbar || toolbar.getBoundingClientRect().top >= (header?.getBoundingClientRect().bottom ?? 0)) return;
    scrollToResultsTop();
  }

  // A live filter changed: run the same search again at once, words and photo kept. A later change
  // aborts an earlier one that is still loading. The "Showing" line stays while it still applies.
  function changeFilters(patch: Partial<SearchState>) {
    const next = { ...latest.current, ...patch };
    if (searchKind === "photo") {
      void searchPhoto(lastPhotoSearch.current.box, lastPhotoSearch.current.manual, next, true);
      return;
    }
    keepToolbarInView();
    const keepShowing = Boolean(showing) && next.query === latest.current.query && Boolean(next.gender || next.size.trim());
    runTextSearch(next, "push", "toolbar", keepShowing ? showingText(next) : "");
  }

  // A busy Search stays focusable (aria-disabled), so a second press is ignored here instead.
  // Typed words replace a filter change that is still loading, and start with no filters.
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (searchLocked) return;
    runTextSearch(typedSearch(parseSearchInput(query, ""), matchByLook && lookCapability), "push", "words");
  }

  function searchExample(text: string) {
    runTextSearch(exampleSearch(text), "push", "words");
  }

  // The "On sale now" chip: clothes on sale, a search like any other, so Back, reload and a shared
  // link all work. A search still loading is replaced, as a newer request always is.
  function showOnSale() {
    runTextSearch(ON_SALE_SEARCH, "push", "words");
  }

  // The address holds no search any more (Back past the first one): back to the start state.
  function showStart() {
    inFlight.current?.abort();
    requestSerial.current += 1;
    setBusy(false);
    setPhotoBusy(false);
    latest.current = EMPTY_SEARCH;
    setSearched(null);
    setQuery(EMPTY_SEARCH.query);
    setMatchByLook(EMPTY_SEARCH.look);
    setFacets(null);
    setShowing("");
    setDropped([]);
    setStatus("idle");
    setError("");
    setItems([]);
    setShown(null);
    setLook(null);
    setNextCursor(null);
    tabMemory.visit("search", "");
  }

  // Shows a search kept from a moment ago (lib/tab-memory.ts) as it was, without asking the API.
  function showKept(kept: KeptSearch) {
    inFlight.current?.abort();
    requestSerial.current += 1;
    setBusy(false);
    setPhotoBusy(false);
    latest.current = kept.chosen;
    setQuery(kept.chosen.query);
    setMatchByLook(kept.chosen.look);
    setSearched(kept.chosen);
    setSearchKind("text");
    lastSearchType.current = "text";
    lastTextParams.current = kept.pageParams === null ? null : new URLSearchParams(kept.pageParams);
    retryRequest.current = null;
    setItems(kept.items);
    setShown(null);
    setFirstNew(0);
    setNextCursor(kept.nextCursor);
    setFacets(kept.facets);
    setShowing(kept.showing);
    setDropped(kept.dropped);
    setLook(kept.look);
    setResultSize(kept.resultSize);
    setResultsAt(kept.resultsAt);
    setError("");
    setStatus("ready");
  }

  // Runs the search the address holds: on arrival, then on Back and Forward. A search shown a
  // moment ago comes back from memory. A shared "match by look" link waits for the API's
  // capabilities (`capabilitiesKnown`), so it is run as one; any other search starts at once.
  // A fragment-only step (#search, #results) also fires popstate and changes nothing here.
  const restoreFromAddress = useEffectEvent((capabilitiesKnown: boolean) => {
    const first = appliedSearch.current === null;
    const address = window.location.search;
    if (address === appliedSearch.current) return;
    const chosen = searchFromUrl(address);
    const kept = chosen ? tabMemory.recall<KeptSearch>("search", address) : null;
    if (chosen?.look && !kept && !capabilitiesKnown) return;
    appliedSearch.current = address;
    if (chosen) {
      // Kept results are shown just after this effect, as an answer from memory, not during it.
      if (kept) queueMicrotask(() => showKept(kept));
      else runTextSearch(chosen, "keep", "address");
      if (first && window.location.hash === "#results") setJumpRequest((count) => count + 1);
    } else if (!first) showStart();
  });

  useEffect(() => {
    // The address is an outside system this effect syncs from. It runs again once the API's
    // capabilities are committed, for a "match by look" link that waited for them.
    restoreFromAddress(healthKnown);
    const onPopState = () => restoreFromAddress(healthKnown);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [healthKnown]);

  // Keeps the word or look results on screen for a quick return from Deals or Back (lib/tab-memory.ts).
  // Photo results are not kept: they come from an uploaded photo, not from the address.
  useEffect(() => {
    if (status !== "ready" || searchKind !== "text" || !searched) return;
    const address = window.location.search;
    if (address !== appliedSearch.current || !searchFromUrl(address)) return;
    tabMemory.remember<KeptSearch>("search", address, { chosen: searched, items, nextCursor, facets, showing, dropped, look, resultSize, resultsAt, pageParams: lastTextParams.current?.toString() ?? null }, resultsAt?.getTime());
  }, [status, searchKind, searched, items, nextCursor, facets, showing, dropped, look, resultSize, resultsAt]);

  function loadMore() {
    if (lastTextParams.current && nextCursor) void runSearch("search", lastTextParams.current, nextCursor);
  }

  // More results arrive by themselves while the trigger is within 1000px of the screen's bottom
  // edge, about two phone cards, so they are usually in before the shopper reaches the end: the
  // next page of offers, or the rest of a photo search's matches. There is no button to press.
  // The observer is renewed after every page: renewing reports the current position again, so a
  // trigger still in range loads the page after. A failed page stops it until the shopper retries.
  const loadNextByItself = useEffectEvent(() => {
    if (status !== "ready" || busy) return;
    if (shown !== null) {
      if (shown < items.length) {
        setFirstNew(shown);
        setShown(items.length);
      }
      return;
    }
    if (nextCursor) loadMore();
  });

  useEffect(() => {
    const trigger = moreTrigger.current;
    if (!trigger || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) loadNextByItself();
    }, { rootMargin: "0px 0px 1000px 0px" });
    observer.observe(trigger);
    return () => observer.disconnect();
  }, [items.length, nextCursor, status, shown]);

  function choosePhoto(file: File | null) {
    setPhoto(file);
    setPhotoMessage("");
    setPhotoQuery(null);
    setHighlight(null);
    setCrop(null);
    setDraftCrop(null);
    setCropMode(false);
    drag.current = null;
    setImageRect(null);
    setPreview(file ? URL.createObjectURL(file) : null);
  }

  // `box` is the area to send (null: the whole photo). A shopper's box, an alternative garment or
  // "Use whole photo" are sent as crop=manual, so the server does not crop again.
  // `chosen` carries the filters: the latest search's, or the ones a live filter just changed.
  // `fromToolbar`: a filter changed under photo results, so the page stays and the old matches dim.
  async function searchPhoto(box: Box | null = crop, manual = box !== null, chosen: SearchState = currentSearch(), fromToolbar = false) {
    if (!photo) return;
    if (!photoCapability) {
      setPhotoMessage(CATALOGUE_PENDING);
      return;
    }
    // The address describes text searches only: move past it, so reload and Back never show another search.
    if (window.location.search) {
      window.history.pushState(null, "", window.location.pathname);
      appliedSearch.current = window.location.search;
    }
    lastPhotoSearch.current = { box, manual };
    retryRequest.current = () => void searchPhoto(box, manual, chosen, fromToolbar);
    latest.current = chosen;
    setSearched(chosen);
    setSearchKind("photo");
    if (!fromToolbar) setJumpRequest((count) => count + 1);
    const { signal, stale } = begin();
    setPhotoBusy(true);
    // What the last search saw no longer describes this one, even if this one fails.
    setPhotoQuery(null);
    setHighlight(null);
    setPhotoMessage("Looking at your photo…");
    setStatus("loading");
    setLoadingPage("first");
    setError("");
    setFacets(null);
    setShowing("");
    setDropped([]);
    if (!fromToolbar) {
      setItems([]);
      // A photo search's results area, even before it answers: no text-search links or paging.
      setShown(0);
    }
    setNextCursor(null);
    setLook(null);
    let responseStatus: number | null = null;
    // The page has already moved to the results area, so the failure is shown there too,
    // with a retry, instead of an empty area and a message scrolled out of sight.
    const fail = (message: string) => {
      setPhotoMessage(message);
      setError(message);
      setItems([]);
      setShown(0);
      setStatus("error");
      sendMetric(errorEvent("photo", responseStatus));
    };
    try {
      const upload = await normalisedPhoto(photo, box).catch(() => null);
      if (stale()) return;
      if (!upload) return fail("This photo could not be read. Try a JPEG, PNG or WebP photo.");
      const data = new FormData();
      data.append("file", upload);
      const filters = filterParams({ ...chosen, query: "", gender: "", minPrice: "", onSale: false });
      for (const [key, value] of filters) data.append(key, value);
      if (manual) data.append("crop", "manual");
      data.append("limit", String(PHOTO_FETCHED));
      const response = await fetch(`${API_BASE}/api/v1/search/image`, { method: "POST", body: data, signal });
      responseStatus = response.status;
      if (!response.ok) {
        const detail = await errorDetail(response);
        if (stale()) return;
        const notConfigured = response.status === 503 && (!detail || /not configured/i.test(detail));
        return fail(notConfigured ? CATALOGUE_PENDING : detail ?? (response.status === 413 ? "This photo is too large to upload." : `Photo search failed (${response.status}).`));
      }
      const result = (await response.json()) as SearchResponse;
      if (stale()) return;
      const understood = parsePhotoQuery(result.query);
      setPhotoQuery(understood);
      setHighlight(null);
      setFirstNew(0);
      setItems(result.items);
      setShown(Math.min(PHOTO_SHOWN, result.items.length));
      setResultSize(chosen.size.trim());
      setResultsAt(new Date());
      setNextCursor(null);
      setStatus("ready");
      lastSearchType.current = "photo";
      sendMetric(searchEvent("photo", FILTER_KEYS.some((key) => filters.has(key)), Math.min(PHOTO_SHOWN, result.items.length)));
      const grouped = result.preferred_category ? ` Most close matches are ${result.preferred_category}, so those come first.` : "";
      setPhotoMessage((demoMode ? "Showing the closest of five sample photos. They look alike; they are not the same product." : "Showing clothes that look like your photo. Check each one on the shop's website.") + grouped);
    } catch {
      if (stale()) return;
      fail(responseStatus === null ? OFFLINE : "The photo search response could not be read.");
    } finally {
      if (!stale()) {
        setBusy(false);
        setPhotoBusy(false);
      }
    }
  }

  // Nothing matched: drop every filter and repeat the same search, by words or by photo. The
  // buttons vanish once pressed, so focus moves to the results heading.
  function clearFilters() {
    resultsTitle.current?.focus({ preventScroll: true });
    changeFilters(withoutFilters(latest.current));
  }

  // Nothing matched: remove the one filter whose counts promise offers.
  function rescue(next: SearchState) {
    resultsTitle.current?.focus({ preventScroll: true });
    changeFilters(next);
  }

  // From the results bar back to the form, with focus where this kind of search is changed.
  function changeSearch() {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: reduce ? "instant" : "smooth" });
    if (searchKind === "photo") {
      setPhotoOpen(true);
      requestAnimationFrame(() => document.getElementById("photo")?.focus({ preventScroll: true }));
    } else document.getElementById("query")?.focus({ preventScroll: true });
  }

  // The "See N offers" links beside the controls jump the same way as a new search.
  function jumpToResults(event: ReactMouseEvent<HTMLAnchorElement>) {
    event.preventDefault();
    setJumpRequest((count) => count + 1);
  }

  function searchAlternative(alternative: Alternative) {
    chooseCrop(alternative.crop);
    setCropMode(false);
    void searchPhoto(alternative.crop, true);
  }

  function searchWholePhoto() {
    chooseCrop(null);
    void searchPhoto(null, true);
  }

  const shownCrop = draftCrop ?? crop;
  const cropOverlay = preview && imageRect && shownCrop ? overlayRect(shownCrop, imageRect) : null;
  // What the server focused on, drawn only while the shopper has no box of their own.
  const autoBox = !shownCrop && photoQuery?.cropSource === "auto" ? photoQuery.crop : null;
  const autoOverlay = preview && imageRect && autoBox ? overlayRect(autoBox, imageRect) : null;
  const highlightOverlay = preview && imageRect && highlight ? overlayRect(highlight, imageRect) : null;
  const cropLabel = crop ? `Crop box: ${pct(crop.x)}% from left, ${pct(crop.y)}% from top, ${pct(crop.width)}% wide, ${pct(crop.height)}% tall` : undefined;
  const visibleItems = useMemo(() => (shown === null ? items : items.slice(0, shown)), [items, shown]);
  const shopNames = useMemo(() => new Map((shops ?? []).map((shop) => [shop.key, shop.name])), [shops]);
  const nameOf = useCallback((key: string) => shopNames.get(key) ?? sourceName(key), [shopNames]);

  // Read the first few shown prices again when their last check is old, one at a time; each card
  // updates in place. Every offer is asked once per visit, and a "busy" or failed answer ends the
  // round, so the free API instance is never queued up.
  useEffect(() => {
    if (status !== "ready" || recheckAfter === null || demoMode || rechecking.current) return;
    const ids = staleOfferIds(visibleItems, new Date(), recheckAfter, recheckAsked.current);
    if (!ids.length) return;
    rechecking.current = true;
    for (const id of ids) recheckAsked.current.add(id);
    void (async () => {
      try {
        for (const id of ids) {
          setNotes((old) => ({ ...old, [id]: { kind: "checking", text: "Checking the price at the shop…" } }));
          const answer = await fetch(`${API_BASE}/api/v1/offers/${id}/recheck`, { method: "POST" })
            .then((response) => (response.ok ? response.json() : null))
            .then((body: unknown) => parseRecheck<Offer>(body))
            .catch(() => null);
          const note = answer ? recheckNote(answer, formatHuf) : null;
          setNotes((old) => {
            const next = { ...old };
            if (note) next[id] = note;
            else delete next[id];
            return next;
          });
          if (answer) setItems((old) => withRechecked(old, answer));
          if (!answer || answer.result === "busy") break;
        }
      } finally {
        rechecking.current = false;
      }
    })();
  }, [status, visibleItems, recheckAfter, demoMode]);
  // Text results have more while the server gives a cursor; photo results while some are held back.
  const hasMore = shown === null ? Boolean(nextCursor) : shown < items.length;
  const resultCount = countText(visibleItems.length, hasMore);
  const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;
  // Load more adds cards below; a new first page dims the old cards until it arrives.
  const filterRefresh = busy && status === "loading" && loadingPage === "first" && !photoBusy && loadingOrigin === "toolbar";
  const textBusy = busy && status === "loading" && loadingPage === "first" && !photoBusy && !filterRefresh;
  const searchLocked = busy && !filterRefresh;
  const loadingMore = busy && status === "loading" && loadingPage === "more";
  const updating = status === "loading" && loadingPage === "first" && items.length > 0;
  // A visible way down to the results beside the control that started the search: on a phone they
  // sit a long scroll below it. Photo results set `shown`; text results leave it null.
  const textOutcome = shown !== null ? null : status === "error" ? "Search failed: see why" : status === "ready" ? (items.length ? `See ${plural(items.length, "offer", "offers")}` : "No offers found: see what to try") : null;
  const photoOutcome = shown !== null && status === "ready" && visibleItems.length ? `See ${plural(visibleItems.length, "match", "matches")}` : null;
  // Once there are results, the headline and the examples fold away and the search bar sits above them.
  const resultsShown = status !== "idle" || items.length > 0;
  const filterState = searched ?? EMPTY_SEARCH;
  // Photo searches show and send only the filters the photo endpoint reads.
  const filtersUsed = activeFilters(filterState, nameOf).some((chip) => searchKind === "text" || PHOTO_FILTERS.has(chip.key));
  const rescues = searchKind === "text" && status === "ready" && items.length === 0 ? rescueFilters(filterState, facets, nameOf) : [];
  const heading = resultsHeading(searchKind, searched?.query ?? "", searchKind === "text" && Boolean(searched?.onSale));
  const reading = understandingLabel(photoQuery);
  const readText = searchKind === "photo" && reading ? `We searched for ${reading.text}${reading.unsure ? " (not sure)" : ""}` : "";
  // How the words were read: "Showing: football shoes · Men · size 42".
  const summary = searchKind === "photo" ? readText : showing ? `Showing: ${showing}` : "";
  const droppedNote = searchKind === "text" && status === "ready" ? droppedText(dropped) : "";
  const sheetButton = updating || items.length === 0 ? "results" : hasMore ? `${visibleItems.length}+ offers` : plural(visibleItems.length, searchKind === "photo" ? "match" : "offer", searchKind === "photo" ? "matches" : "offers");
  const emptyTitle = demoMode ? "No sample items found." : "No current offers found.";
  const sawSomething = photoQuery && (reading || photoQuery.cropSource !== "none" || photoQuery.alternatives.length > 0);
  // One always-mounted live region; screen readers announce changes to its text.
  const understoodText = reading ? ` We searched for ${reading.text}${reading.unsure ? ", but we are not sure" : ""}.` : "";
  const searchingText = demoMode ? "Searching the sample items…" : "Searching the shops…";
  const announcement = photoMessage ? photoMessage + (photoBusy ? "" : understoodText) : loadingMore ? "Loading more offers…" : updating ? "Updating the results…" : status === "loading" ? searchingText : status === "error" ? `Search failed. ${error}` : status === "ready" ? (items.length ? `${resultCount}.${hasMore ? "" : " That's everything."}` : emptyTitle) : "";

  return (
    <>
      <SiteHeader current="search" onSearch={changeSearch} />
      <main id="main" tabIndex={-1}>
        <div className="site-shell">
          <p className="visually-hidden" role="status" aria-live="polite">{announcement}</p>
          {demoMode && <div className="demo-banner body-6"><Icon name="info" size={16} /><p><strong className="body-4">LOCAL DEMO</strong> · Made-up products and prices. No shop links or live stock.</p></div>}

          <section className={`search-hero${resultsShown ? " is-compact" : ""}`} id="search" aria-labelledby="hero-title">
            <div className="search-intro">
              <h1 id="hero-title" className="hero-title heading-5 md:heading-3">Fashion, priced <span className="hero-accent">in forint.</span></h1>
              <p className="hero-lede body-3">{demoMode ? "Made-up sample items, priced in forint, for trying out search, filters and budgets." : "Search Hungarian fashion shops by words or with a photo, and compare prices in forint."}</p>
            </div>
            <div className={`search-layout${photoOpen ? " with-photo" : ""}`}>
              <form className="search-panel" role="search" onSubmit={submit}>
                <label className="visually-hidden" htmlFor="query">What are you looking for?</label>
                <div className="search-bar">
                  <Icon name="magnifying-glass" size={20} />
                  <input id="query" className="search-input body-3" type="search" enterKeyHint="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={resultsShown ? "Search again" : "What are you looking for?"} />
                  <button className="photo-toggle button-sm" type="button" aria-expanded={photoOpen} aria-controls="photo-panel" onClick={() => setPhotoOpen((open) => !open)}><Icon name="camera" size={20} /><span className="photo-word">Photo</span><span className="visually-hidden"> search</span></button>
                  <button className="search-submit btn btn-primary button-sm" type="submit" aria-disabled={searchLocked || undefined} aria-busy={textBusy || undefined}>{textBusy ? "Searching…" : "Search"}</button>
                </div>
                {textOutcome && <a className="jump-link button-sm" href="#results" onClick={jumpToResults}>{textOutcome}<Icon name="arrow-down" size={16} /></a>}
                {!resultsShown && <p className="field-hint caption-2">English or Hungarian. A budget like <span lang="hu">“10 000 Ft alatt”</span> sets the price limit.</p>}
                {lookCapability && <label className="look-toggle body-5"><input type="checkbox" checked={matchByLook} onChange={(event) => setMatchByLook(event.target.checked)} /> Search by look: find clothes whose photos fit your words</label>}
                {!resultsShown && <div className="try-row">
                  <span className="try-label caption-3" id="try-label">Try</span>
                  {!demoMode && <button className="chip-button chip-sale button-xsm" type="button" aria-describedby="try-label" onClick={showOnSale}>On sale now</button>}
                  {EXAMPLE_SEARCHES.map((example) => <button className="chip-button button-xsm" type="button" key={example.text} lang={example.lang} aria-describedby="try-label" onClick={() => searchExample(example.text)}>{example.text}</button>)}
                </div>}
              </form>
              <div id="photo-panel" className="photo-panel" hidden={!photoOpen} aria-busy={photoBusy}>
                <h2 className="heading-6">Search with a photo</h2>
                <p className="photo-intro body-6">{demoMode ? "Upload a photo to compare it with five sample photos." : photoCapability ? "Find clothes that look like your photo. We look at the main garment; you can crop it yourself." : "Preview your photo here. Photo search is not switched on yet."}</p>
                <label className="upload-button btn btn-secondary button-md" htmlFor="photo"><Icon name="upload-simple" />{photo ? "Choose another photo" : "Choose a photo"}</label>
                <input id="photo" type="file" accept="image/jpeg,image/png,image/webp" onChange={(event) => choosePhoto(event.target.files?.[0] ?? null)} />
                {preview && (
                  <div className="crop-tools">
                    <button className="crop-toggle btn btn-secondary btn-sm button-sm" type="button" aria-pressed={cropMode} onClick={toggleCropMode}><Icon name="crop" size={16} />Crop</button>
                    {cropMode && <><button className="text-button button-sm" type="button" onClick={() => chooseCrop(CROP_PRESETS.top)}>Top half</button><button className="text-button button-sm" type="button" onClick={() => chooseCrop(CROP_PRESETS.bottom)}>Bottom half</button><button className="text-button button-sm" type="button" onClick={() => chooseCrop(CROP_PRESETS.centre)}>Centre</button></>}
                    {crop && <button className="text-button button-sm" type="button" onClick={() => chooseCrop(null)}>Clear crop</button>}
                  </div>
                )}
                <div className={`photo-preview${preview ? " has-photo" : ""}${cropMode ? " cropping" : ""}${photoBusy ? " scanning" : ""}`} onPointerDown={cropMode ? startCrop : undefined} onPointerMove={cropMode ? moveCrop : undefined} onPointerUp={cropMode ? endCrop : undefined} onPointerCancel={cropMode ? cancelCrop : undefined} onLostPointerCapture={cropMode ? cancelCrop : undefined}>
                  {preview ? <img ref={previewImage} src={preview} alt="Your selected clothing photo" draggable={false} onLoad={() => setImageRect(keepIfSame(measure(previewImage.current)?.image ?? null))} /> : <span className="preview-empty caption-5"><Icon name="image" size={24} />Your preview appears here</span>}
                  {autoOverlay && <div className="auto-box" style={{ left: autoOverlay.left, top: autoOverlay.top, width: autoOverlay.width, height: autoOverlay.height }} aria-hidden="true"><span className="caption-3">We looked here</span></div>}
                  {highlightOverlay && <div className="alt-box" style={{ left: highlightOverlay.left, top: highlightOverlay.top, width: highlightOverlay.width, height: highlightOverlay.height }} aria-hidden="true" />}
                  {cropOverlay && <div className="crop-box" style={{ left: cropOverlay.left, top: cropOverlay.top, width: cropOverlay.width, height: cropOverlay.height }} tabIndex={cropMode && crop ? 0 : undefined} role={cropMode && crop ? "group" : undefined} aria-label={cropMode ? cropLabel : undefined} aria-describedby={cropMode && crop ? "crop-hint" : undefined} onKeyDown={cropMode ? nudgeCrop : undefined} />}
                </div>
                {preview && <p className="photo-hint caption-5" id="crop-hint">{cropMode ? "Drag across the garment or pick a preset. Arrow keys move the box; Shift+arrows resize it." : crop ? "Only the boxed area is compared." : autoBox ? "We compared the boxed garment. Use Crop to choose another area." : "We look for the main garment. Use Crop to choose it yourself."}</p>}
                {photo && <button className="photo-search btn btn-secondary button-md" type="button" aria-disabled={busy || undefined} aria-busy={photoBusy || undefined} onClick={() => { if (!busy) void searchPhoto(); }}>{photoBusy ? "Looking…" : <>Find similar styles<Icon name="arrow-right" /></>}</button>}
                {photoMessage && <p className="photo-message body-5">{photoMessage}</p>}
                {photoOutcome && <a className="jump-link button-sm" href="#results" onClick={jumpToResults}>{photoOutcome}<Icon name="arrow-down" size={16} /></a>}
                {sawSomething && !photoBusy && (
                  <div className="understood" role="group" aria-label="What the photo search saw">
                    <div className="understood-row">
                      <span className="understood-label caption-3">We searched for</span>
                      {reading ? <span className={`chip caption-3${reading.unsure ? " chip-unsure" : ""}`}>{reading.text}{reading.unsure && <Icon name="question" size={14} />}</span> : <span className="chip chip-unsure caption-3">this look</span>}
                      {photoQuery?.cropSource === "auto" && <button className="text-button button-sm" type="button" disabled={busy} onClick={searchWholePhoto}>Use whole photo</button>}
                    </div>
                    {reading?.unsure && <p className="understood-hint caption-5">Not sure we got it right. Crop the garment to steer the search.</p>}
                    {photoQuery && photoQuery.alternatives.length > 0 && (
                      <div className="understood-row">
                        <span className="understood-label caption-3">Also in this photo</span>
                        {photoQuery.alternatives.map((alternative) => (
                          <button key={`${alternative.category}-${alternative.crop.x}-${alternative.crop.y}`} className="chip-button button-xsm" type="button" disabled={busy} onClick={() => searchAlternative(alternative)} onMouseEnter={() => setHighlight(alternative.crop)} onMouseLeave={() => setHighlight(null)} onFocus={() => setHighlight(alternative.crop)} onBlur={() => setHighlight(null)}>
                            {categoryName(alternative.category)}<span className="visually-hidden">: search for this item in your photo instead</span><Icon name="arrow-right" size={14} />
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          </section>

          <section className="results-section" id="results" aria-labelledby="results-title" aria-busy={status === "loading"} hidden={status === "idle" && items.length === 0}>
            <div className="results-head">
              <h2 id="results-title" ref={resultsTitle} tabIndex={-1} className="heading-6 md:heading-5">{heading.lead && <span className="results-lead">{heading.lead} </span>}{heading.subject}</h2>
              {!(status === "error" && items.length === 0) && <span className="results-count caption-2">{status === "loading" && loadingPage === "first" ? (items.length ? "Updating…" : "Searching…") : resultCount}</span>}
              {status !== "idle" && searchKind === "text" && <SortSelect state={filterState} onChange={changeFilters} />}
            </div>
            {status !== "idle" && <LiveFilters state={filterState} facets={searchKind === "text" ? facets : null} kind={searchKind} demoMode={demoMode} shops={shops} shopName={nameOf} countLabel={sheetButton} updating={updating} onChange={changeFilters} />}
            {summary && <p className="results-summary caption-2">{summary}</p>}
            {droppedNote && <p className="dropped-note body-6"><Icon name="info" size={16} />{droppedNote}</p>}
            {look && status === "ready" && (
              <div className="interpreted body-6" role="group" aria-label="How we read your search">
                <p>Searching for: <strong>{look.searchingFor}</strong>{look.from && <> (from &apos;<span lang="hu">{look.from}</span>&apos;)</>}</p>
                {(look.chips.length > 0 || look.rankedFor) && (
                  <div className="understood-row">
                    {look.chips.map((chip) => <span className="chip chip-light caption-3" key={chip}>{chip}</span>)}
                    {look.rankedFor && <span className="ranked-for caption-2">Best matches for: {look.rankedFor}</span>}
                  </div>
                )}
                {look.notUnderstood && <p className="not-understood">Not understood: <span lang="hu">{look.notUnderstood}</span>. Try other words.</p>}
              </div>
            )}
            {status === "loading" && items.length === 0 && <><p className="loading-note body-6">{photoBusy ? "Looking at your photo and finding similar styles…" : searchingText}</p><LoadingGrid /></>}
            {status === "error" && items.length === 0 && <div className="empty-state error-state" role="alert"><span className="empty-icon" aria-hidden="true"><Icon name="warning-circle" size={24} /></span><h3 className="heading-6">Search failed</h3><p className="body-6">{error}</p><button className="btn btn-secondary button-md" type="button" disabled={busy} onClick={() => { resultsTitle.current?.focus({ preventScroll: true }); retryRequest.current?.(); }}>Try the search again<Icon name="magnifying-glass" /></button></div>}
            {status === "ready" && items.length === 0 && <div className="empty-state"><span className="empty-icon" aria-hidden="true"><Icon name="magnifying-glass" size={24} /></span><h3 className="heading-6">{emptyTitle}</h3><p className="body-6">{shown !== null ? "Nothing looks close enough. Try a wider budget, fewer filters, or crop the garment." : rescues.length ? "Nothing matches all of these filters. Each button below brings offers back." : demoMode ? "Try a wider budget or another category." : "Try a wider budget or category. Only recently checked offers appear here."}</p>{rescues.length > 0 && <div className="rescue-row">{rescues.map((option) => <button key={option.label} className="btn btn-secondary btn-sm button-sm" type="button" onClick={() => rescue(option.next)}>{option.label}</button>)}</div>}{filtersUsed && <button className="btn btn-secondary button-md" type="button" onClick={clearFilters}>Clear filters and search again</button>}</div>}
            {visibleItems.length > 0 && <OfferGrid items={visibleItems} firstNew={firstNew} searchType={shown === null ? "text" : "photo"} onOpen={openOffer} now={resultsAt} notes={notes} sizeChosen={resultSize} updating={updating} />}
            {visibleItems.length > 0 && hasMore && status !== "error" && <div ref={moreTrigger} className="more-trigger" aria-hidden="true" />}
            {loadingMore && <p className="more-loading caption-2" aria-hidden="true">Loading more offers…</p>}
            {status === "error" && items.length > 0 && <p className="more-error body-6" role="alert"><Icon name="warning-circle" />The next offers did not load. {error}</p>}
            {/* A failed page stops the loading by itself; this retries it. */}
            {status === "error" && items.length > 0 && nextCursor && shown === null && <button className="load-more btn btn-secondary button-md" type="button" aria-disabled={busy || undefined} onClick={() => { if (busy) return; retryRequest.current?.(); }}>Try again<Icon name="arrow-down" /></button>}
            {status === "ready" && visibleItems.length > 0 && !hasMore && <p className="results-end body-5">{shown === null ? `That's everything: ${resultCount} for this search.` : "That's every match for this photo."}</p>}
          </section>
        </div>
      </main>
      <SiteFooter reveal>
        <p>{demoMode ? "The local demo uses made-up offers and prices. Photo search compares five sample photos and cannot tell whether two products are the same." : "Prices and availability are checked at the time shown. Final details are on the retailer website."}</p>{analyticsEnabled && <p>We count anonymous searches, errors, and retailer clicks. We do not store your query or photo.</p>}
      </SiteFooter>
    </>
  );
}
