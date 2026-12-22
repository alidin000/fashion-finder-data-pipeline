"use client";

/* eslint-disable @next/next/no-img-element -- Do not proxy retailer images. */

import Link from "next/link";
import { CSSProperties, FormEvent, KeyboardEvent as ReactKeyboardEvent, memo, useEffect, useEffectEvent, useRef, useState } from "react";
import { Icon } from "../_components/icons";
import { SiteFooter } from "../_components/site-footer";
import { SiteHeader } from "../_components/site-header";
import { tabMemory } from "../../lib/tab-memory";
import { type AllDealsState, appendDeals, dealCountText, type DealFacets, type DealItem, dealsFromUrl, dealsHeading, dealsRequest, dealsToUrl, DEAL_SORTS, DISCOUNT_STEPS, EMPTY_DEALS, formatHuf, hasDealFilters, isDealSort, parseDealsPage, SORT_LABELS, typeChips, withoutDealFilters } from "../../lib/all-deals";
import { dealLabels } from "../../lib/deals";
import { normalisePrice } from "../../lib/filters";
import { priceFreshness } from "../../lib/photo";
import { clothingSaleHref } from "../../lib/sections";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
// The same words the search page uses when the API does not answer at all.
const OFFLINE = "The search service did not answer. It may be starting up, so try again in a moment.";
// Typing a price applies it after this long without a key, or at once on Enter or leaving the box.
const PRICE_IDLE_MS = 600;
const money = new Intl.NumberFormat("hu-HU", { maximumFractionDigits: 0 });
const checkedDate = new Intl.DateTimeFormat("hu-HU", { dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Budapest" });
const withCount = (label: string, count: number | undefined) => (count === undefined ? label : `${label} (${money.format(count)})`);
// Demo and practice offers are not for sale and their links do not resolve.
const SAMPLE_LABELS: Record<string, string> = { demo: "Sample item", practice: "Practice item" };

// Where the request in flight came from: the words box keeps its Search button busy, the others do not.
type Origin = "words" | "filters" | "address";

// Errors arrive as {"detail": "..."}, but a proxy may answer with HTML or nothing, so never assume JSON.
async function errorDetail(response: Response): Promise<string | null> {
  const body: unknown = await response.json().catch(() => null);
  return body && typeof body === "object" && "detail" in body && typeof body.detail === "string" && body.detail.trim() ? body.detail : null;
}

// A count beside a chip's label, read out as "12 deals".
function Count({ value }: { value: number }) {
  return <span className="chip-count caption-4"><span className="visually-hidden">, </span>{money.format(value)}<span className="visually-hidden"> deals</span></span>;
}

// The search page's card: photo, discount badge, shop, title linking out, price and the old price.
// The type label sits on the photo, since this list mixes headphones with dog food.
function DealCard({ item, stagger, now }: { item: DealItem; stagger: number; now: Date | null }) {
  const [imageFailed, setImageFailed] = useState(false);
  const image = imageFailed ? undefined : item.images[0];
  const labels = dealLabels(item.deal, formatHuf);
  const freshness = now ? priceFreshness(item.checkedAt, now) : null;
  const sample = SAMPLE_LABELS[item.sourceKey];
  const stock = item.stock === "in_stock" ? "In stock" : item.stock === "out_of_stock" ? "Out of stock" : "Stock not confirmed";
  return (
    <article className="offer-card" style={{ "--i": stagger } as CSSProperties}>
      <div className="offer-image">
        {image ? <img src={image} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setImageFailed(true)} /> : <div className="image-placeholder"><Icon name="image" size={28} /><small className="caption-5">No photo</small></div>}
        <span className={`deal-pill caption-3${item.deal.basis === "tracked" ? " tracked" : ""}`} title={labels.source}>{labels.badge}<span className="visually-hidden">. {labels.source}</span></span>
        {item.typeLabel && <span className="type-pill caption-4"><span className="visually-hidden">Type: </span>{item.typeLabel}</span>}
      </div>
      <div className="offer-info">
        <span className="offer-source caption-3">{item.shop}</span>
        <h3 lang="hu" className="offer-title body-6">
          {sample ? item.title : <a className="offer-link" href={item.url} target="_blank" rel="noopener noreferrer">{item.title}<span className="visually-hidden" lang="en"> at {item.shop}, opens the shop&apos;s page</span></a>}
        </h3>
        <p className="offer-price">
          <strong className="price-now body-1 on-sale">{formatHuf(item.price)} Ft</strong>
          <span className="price-was caption-2" title={labels.source}><span className="visually-hidden">Was </span><s>{labels.was.replace(/^Was /, "")}</s></span>
        </p>
        <p className="offer-meta caption-5"><span className="meta-row">
          {freshness && item.checkedAt ? <time className={freshness.stale ? "meta-part freshness stale" : "meta-part freshness"} dateTime={item.checkedAt} title={`Checked ${checkedDate.format(new Date(item.checkedAt))}`}>{freshness.stale && <Icon name="warning" size={12} />}{freshness.text}{freshness.stale && <span className="visually-hidden">; the price may have changed</span>}</time> : null}
          <span className="meta-part">{freshness && <span className="visually-hidden">, </span>}{stock}</span>
          {sample && <span className="meta-part demo-item-label"><span className="visually-hidden">, </span>{sample}</span>}
        </span></p>
      </div>
    </article>
  );
}

// Memoised so typing in the words or price boxes does not re-render every card. Cards from
// `firstNew` on are the latest page and stagger from zero; while new filters load, the old cards stay, dimmed.
const DealGrid = memo(function DealGrid({ items, firstNew, now, updating }: { items: DealItem[]; firstNew: number; now: Date | null; updating: boolean }) {
  return <div className={updating ? "offer-grid is-updating" : "offer-grid"}>{items.map((item, index) => <DealCard key={item.id} item={item} stagger={Math.max(index - firstNew, 0)} now={now} />)}</div>;
});

// Shaped like a card: photo, shop, title and price.
function LoadingGrid() {
  return <div className="offer-grid loading-grid" aria-hidden="true">{[0, 1, 2, 3, 4].map((key) => <div className="offer-card skeleton" key={key}><div className="offer-image" /><div className="offer-info"><span className="skeleton-line" /><span className="skeleton-line" /><span className="skeleton-line" /></div></div>)}</div>;
}

// Deals as they were last shown, kept by lib/tab-memory.ts for a quick return from Search or Back.
type KeptDeals = { items: DealItem[]; facets: DealFacets | null; shopNames: Record<string, string>; nextCursor: string | null; resultsAt: Date | null };

// The page address (`?…`, "" for none) that shows `filters`.
function dealsAddress(filters: AllDealsState): string {
  const query = dealsToUrl(filters);
  return query ? `?${query}` : "";
}

export function AllDeals() {
  // The filters the shown deals use; they mirror the page address.
  const [chosen, setChosen] = useState<AllDealsState>(EMPTY_DEALS);
  // The words box, before Search applies it.
  const [words, setWords] = useState("");
  const [items, setItems] = useState<DealItem[]>([]);
  // Counts from the first page of the latest filters; null before one arrives or after it fails.
  const [facets, setFacets] = useState<DealFacets | null>(null);
  // Shop names seen so far, so a chosen shop keeps its name when the counts no longer list it.
  const [shopNames, setShopNames] = useState<Record<string, string>>({});
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [loadingPage, setLoadingPage] = useState<"first" | "more">("first");
  const [origin, setOrigin] = useState<Origin>("address");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [firstNew, setFirstNew] = useState(0);
  const [resultsAt, setResultsAt] = useState<Date | null>(null);
  // What is typed in a price box and not applied yet; null shows the applied value.
  const [minDraft, setMinDraft] = useState<string | null>(null);
  const [maxDraft, setMaxDraft] = useState<string | null>(null);
  const [priceError, setPriceError] = useState("");
  const priceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The same filters, updated at once, so quick changes in a row build on each other.
  const latest = useRef<AllDealsState>(EMPTY_DEALS);
  // The filters the shown cards came from: the server cursor is bound to them.
  const pageFilters = useRef<AllDealsState | null>(null);
  // The address last run; null until the first look at it.
  const appliedAddress = useRef<string | null>(null);
  const requestSerial = useRef(0);
  const inFlight = useRef<AbortController | null>(null);
  const retryRequest = useRef<(() => void) | null>(null);
  const resultsTitle = useRef<HTMLHeadingElement | null>(null);
  const filtersBox = useRef<HTMLDivElement | null>(null);
  // Sits just after the last card; nearing it loads the next page.
  const moreTrigger = useRef<HTMLDivElement | null>(null);

  useEffect(() => () => {
    if (priceTimer.current) clearTimeout(priceTimer.current);
  }, []);

  // A newer request aborts the older one, and a late answer from an outdated request is ignored.
  function begin() {
    inFlight.current?.abort();
    const controller = new AbortController();
    inFlight.current = controller;
    const serial = ++requestSerial.current;
    setBusy(true);
    return { signal: controller.signal, stale: () => serial !== requestSerial.current };
  }

  // The first page of `filters`, or the page after `cursor`. A new first page keeps the old cards,
  // dimmed, until it arrives; a failed one leaves no cards the filters no longer describe.
  async function load(filters: AllDealsState, cursor?: string) {
    retryRequest.current = () => void load(filters, cursor);
    const { signal, stale } = begin();
    setStatus("loading");
    setLoadingPage(cursor ? "more" : "first");
    setError("");
    if (!cursor) setNextCursor(null);
    const fail = (message: string) => {
      if (stale()) return;
      if (!cursor) {
        setItems([]);
        setFacets(null);
        pageFilters.current = null;
      }
      setError(message);
      setStatus("error");
    };
    // Deals shown a moment ago for the same filters (lib/tab-memory.ts) come back as they were,
    // without asking the API: back from Search, Back and Forward, or a filter undone.
    const kept = cursor ? null : tabMemory.recall<KeptDeals>("deals", dealsAddress(filters));
    if (kept) {
      await Promise.resolve();
      if (stale()) return;
      pageFilters.current = filters;
      setFacets(kept.facets);
      setShopNames(kept.shopNames);
      setFirstNew(0);
      setItems(kept.items);
      setNextCursor(kept.nextCursor);
      setResultsAt(kept.resultsAt);
      setStatus("ready");
      setBusy(false);
      return;
    }
    try {
      const response = await fetch(`${API_BASE}/api/v1/all-deals?${dealsRequest(filters, cursor)}`, { cache: "no-store", signal });
      if (!response.ok) return fail((await errorDetail(response)) ?? `Search failed (${response.status}).`);
      const page = parseDealsPage(await response.json().catch(() => null));
      if (!page) return fail("The deals response could not be read.");
      if (stale()) return;
      if (!cursor) {
        setFacets(page.facets);
        pageFilters.current = filters;
      }
      const names = [...(page.facets?.shops ?? []).map((shop) => [shop.key, shop.name]), ...page.items.map((item) => [item.sourceKey, item.shop])];
      setShopNames((old) => (names.every(([key, name]) => old[key] === name) ? old : { ...old, ...Object.fromEntries(names) }));
      setFirstNew(cursor ? items.length : 0);
      setItems((old) => (cursor ? appendDeals(old, page.items) : page.items));
      setNextCursor(page.nextCursor);
      setResultsAt(new Date());
      setStatus("ready");
    } catch {
      fail(OFFLINE);
    } finally {
      if (!stale()) setBusy(false);
    }
  }

  // Shows the filters in the controls and runs them. "push" gives a change its own history entry,
  // so Back returns to the filters before; filters read from the address (a link, reload, Back) keep it.
  function apply(next: AllDealsState, history: "push" | "keep", from: Origin) {
    latest.current = next;
    setChosen(next);
    setWords(next.query);
    setOrigin(from);
    const address = dealsAddress(next);
    if (address !== window.location.search) {
      const url = `${window.location.pathname}${address}${window.location.hash}`;
      if (history === "push") window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
    }
    appliedAddress.current = window.location.search;
    void load(next);
  }

  function clearPriceDrafts() {
    if (priceTimer.current) clearTimeout(priceTimer.current);
    priceTimer.current = null;
    setMinDraft(null);
    setMaxDraft(null);
    setPriceError("");
  }

  // After a change the filters stay in sight: if the page was scrolled past them, it returns to them.
  function keepFiltersInView() {
    const box = filtersBox.current;
    const header = document.querySelector<HTMLElement>(".site-header");
    const headerBottom = header?.getBoundingClientRect().bottom ?? 0;
    if (!box || box.getBoundingClientRect().top >= headerBottom) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const top = box.getBoundingClientRect().top + window.scrollY - headerBottom - 16;
    window.scrollTo({ top: Math.max(0, top), behavior: reduce ? "instant" : "smooth" });
  }

  // A filter changed: the deals load again from the first page, with fresh counts.
  function change(patch: Partial<AllDealsState>) {
    clearPriceDrafts();
    keepFiltersInView();
    apply({ ...latest.current, ...patch }, "push", "filters");
  }

  function submitWords(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    apply({ ...latest.current, query: words.trim().slice(0, 200) }, "push", "words");
  }

  // The empty state's button vanishes once pressed, so focus moves to the results heading.
  function clearAll() {
    resultsTitle.current?.focus({ preventScroll: true });
    change(withoutDealFilters(latest.current));
  }

  // `toHeading`: a failed first page's button vanishes once pressed, so focus moves to the heading.
  // A failed next page's button sits where the next cards will appear.
  function retry(toHeading: boolean) {
    if (busy) return;
    if (toHeading) resultsTitle.current?.focus({ preventScroll: true });
    retryRequest.current?.();
  }

  // `quiet`: the idle timer applies a valid price and stays silent about a half-typed one.
  function applyPrice(which: "min" | "max", raw: string | null, quiet = false) {
    if (priceTimer.current) clearTimeout(priceTimer.current);
    priceTimer.current = null;
    if (raw === null) return;
    const value = normalisePrice(raw);
    if (value === null) {
      if (!quiet) setPriceError("Type a whole number of forints, like 15 000.");
      return;
    }
    const current = latest.current;
    const min = which === "min" ? value : current.minPrice;
    const max = which === "max" ? value : current.maxPrice;
    if (min && max && Number(min) > Number(max)) {
      if (!quiet) setPriceError("The lowest price is above the highest.");
      return;
    }
    setPriceError("");
    // While the shopper is still in the box, keep their typing; leaving it shows the applied value.
    if (!quiet && which === "min") setMinDraft(null);
    if (!quiet && which === "max") setMaxDraft(null);
    if (value !== (which === "min" ? current.minPrice : current.maxPrice)) apply({ ...current, minPrice: min, maxPrice: max }, "push", "filters");
  }

  function typePrice(which: "min" | "max", raw: string) {
    if (which === "min") setMinDraft(raw);
    else setMaxDraft(raw);
    if (priceTimer.current) clearTimeout(priceTimer.current);
    priceTimer.current = setTimeout(() => applyPrice(which, raw, true), PRICE_IDLE_MS);
  }

  function priceKey(which: "min" | "max", event: ReactKeyboardEvent<HTMLInputElement>) {
    if (event.key !== "Enter") return;
    event.preventDefault();
    applyPrice(which, which === "min" ? minDraft : maxDraft);
  }

  // Runs the filters the address holds: on arrival, then on Back and Forward. An address with
  // values the form cannot show is rewritten to the one that matches what is shown.
  const restoreFromAddress = useEffectEvent(() => {
    if (window.location.search === appliedAddress.current) return;
    appliedAddress.current = window.location.search;
    clearPriceDrafts();
    apply(dealsFromUrl(window.location.search), "keep", "address");
  });

  useEffect(() => {
    restoreFromAddress();
    const onPopState = () => restoreFromAddress();
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // Keeps the shown deals for a quick return (lib/tab-memory.ts), under the address of their filters.
  useEffect(() => {
    const filters = pageFilters.current;
    if (status !== "ready" || !filters || filters !== latest.current) return;
    tabMemory.remember<KeptDeals>("deals", dealsAddress(filters), { items, facets, shopNames, nextCursor, resultsAt }, resultsAt?.getTime());
  }, [status, items, facets, shopNames, nextCursor, resultsAt]);

  // The next page arrives by itself while the trigger is within 1000px of the screen's bottom edge,
  // so it is usually in before the shopper reaches the end. The observer is renewed after every
  // page, which reports the position again. A failed page stops it until the shopper retries.
  const loadNextByItself = useEffectEvent(() => {
    if (status !== "ready" || busy || !nextCursor || !pageFilters.current) return;
    void load(pageFilters.current, nextCursor);
  });

  useEffect(() => {
    const trigger = moreTrigger.current;
    if (!trigger || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) loadNextByItself();
    }, { rootMargin: "0px 0px 1000px 0px" });
    observer.observe(trigger);
    return () => observer.disconnect();
  }, [items.length, nextCursor, status]);

  const hasMore = Boolean(nextCursor);
  const firstLoading = status === "loading" && loadingPage === "first";
  const updating = firstLoading && items.length > 0;
  const loadingMore = busy && status === "loading" && loadingPage === "more";
  const wordsBusy = busy && firstLoading && origin === "words";
  const countLine = dealCountText(items.length, facets?.total ?? null, hasMore);
  const filtered = hasDealFilters(chosen);
  const chips = typeChips(facets, chosen.type);
  const clothingLink = clothingSaleHref(chosen.type);
  const discountCounts = new Map((facets?.discounts ?? []).map((step) => [step.min, step.count]));
  const shopOptions = facets ? facets.shops.map((shop) => ({ key: shop.key, label: withCount(shop.name, shop.count) })) : Object.entries(shopNames).sort(([, a], [, b]) => a.localeCompare(b, "hu")).map(([key, name]) => ({ key, label: name }));
  // A chosen shop the list does not hold (none of its deals left, or from an old link) still shows.
  if (chosen.source && !shopOptions.some((shop) => shop.key === chosen.source)) shopOptions.unshift({ key: chosen.source, label: shopNames[chosen.source] ?? chosen.source });
  const emptyTitle = filtered ? "No deals match these filters." : "No deals right now.";
  // One always-mounted live region; screen readers announce changes to its text.
  const announcement = loadingMore ? "Loading more deals…" : updating ? "Updating the deals…" : status === "loading" ? "Finding deals…" : status === "error" ? `Search failed. ${error}` : items.length ? `${countLine}.${hasMore ? "" : " That's everything."}` : emptyTitle;

  return (
    <>
      <SiteHeader current="deals" />
      <main id="main" tabIndex={-1}>
        <div className="site-shell">
          <p className="visually-hidden" role="status" aria-live="polite">{announcement}</p>

          <section className="search-hero all-deals-hero" aria-labelledby="all-deals-title">
            <div className="search-intro">
              <h1 id="all-deals-title" className="hero-title heading-5 md:heading-3">Deals from <span className="hero-accent">every shop.</span></h1>
              <p className="hero-lede body-3">Discounts from Hungarian shops of every kind, from electronics to books and pet food, biggest first and priced in forint.</p>
            </div>
            <form className="search-panel" role="search" onSubmit={submitWords}>
              <label className="visually-hidden" htmlFor="deal-words">Search the deals</label>
              <div className="search-bar">
                <Icon name="magnifying-glass" size={20} />
                <input id="deal-words" className="search-input body-3" type="search" enterKeyHint="search" maxLength={200} value={words} onChange={(event) => setWords(event.target.value)} placeholder="Search the deals, e.g. headphones" />
                <button className="search-submit btn btn-primary button-sm" type="submit" aria-busy={wordsBusy || undefined}>{wordsBusy ? "Searching…" : "Search"}</button>
              </div>
            </form>
          </section>

          <section className="results-section" id="results" aria-labelledby="results-title" aria-busy={status === "loading"}>
            <div className="live-filters deals-filters" role="region" aria-label="Filters" ref={filtersBox}>
              <div className="deal-types" role="group" aria-labelledby="deal-types-label">
                <span className="deal-types-label caption-3" id="deal-types-label">Type</span>
                {chips.map((chip) => <button key={chip.key || "all"} type="button" className="chip-button type-chip button-xsm" aria-pressed={chosen.type === chip.key} onClick={() => { if (chosen.type !== chip.key) change({ type: chip.key }); }}>{chip.label}{chip.count !== null && <Count value={chip.count} />}</button>)}
              </div>
              {/* Clothes have more filters in the search: the same sales, narrowed by size, gender and colour. */}
              {clothingLink && <Link className="clothing-link caption-1" href={clothingLink}>More clothing filters: size, gender, colour<Icon name="arrow-right" size={14} /></Link>}
              <div className="filter-panel">
                <label className={`pill-select${chosen.minDiscount ? " is-set" : ""}`}>
                  <span className="visually-hidden">Discount</span>
                  <select className="pill-field body-5" name="min_discount" value={chosen.minDiscount} onChange={(event) => change({ minDiscount: DISCOUNT_STEPS.some((step) => String(step) === event.target.value) ? event.target.value : "" })}>
                    <option value="">Any discount</option>
                    {DISCOUNT_STEPS.map((step) => {
                      const amount = discountCounts.get(step);
                      return <option key={step} value={String(step)} disabled={amount === 0 && chosen.minDiscount !== String(step)}>{withCount(`${step}%+ off`, amount)}</option>;
                    })}
                  </select>
                </label>
                <label className={`pill-select${chosen.source ? " is-set" : ""}`}>
                  <span className="visually-hidden">Shop</span>
                  <select className="pill-field body-5" name="source" value={chosen.source} onChange={(event) => change({ source: event.target.value })}>
                    <option value="">All shops</option>
                    {shopOptions.map((shop) => <option key={shop.key} value={shop.key}>{shop.label}</option>)}
                  </select>
                </label>
                <div className={`price-field${chosen.minPrice || chosen.maxPrice ? " is-set" : ""}`} role="group" aria-labelledby="deal-price-label">
                  <span className="visually-hidden" id="deal-price-label">Price in forints</span>
                  <div className="price-inputs">
                    <label className="price-box"><span className="visually-hidden">Lowest price in forints</span><input className="pill-field body-5" inputMode="numeric" autoComplete="off" enterKeyHint="done" value={minDraft ?? (chosen.minPrice ? money.format(Number(chosen.minPrice)) : "")} placeholder="Min Ft" aria-invalid={Boolean(priceError) || undefined} aria-describedby={priceError ? "deal-price-error" : undefined} onChange={(event) => typePrice("min", event.target.value)} onBlur={() => applyPrice("min", minDraft)} onKeyDown={(event) => priceKey("min", event)} /></label>
                    <span className="price-dash" aria-hidden="true">–</span>
                    <label className="price-box"><span className="visually-hidden">Highest price in forints</span><input className="pill-field body-5" inputMode="numeric" autoComplete="off" enterKeyHint="done" value={maxDraft ?? (chosen.maxPrice ? money.format(Number(chosen.maxPrice)) : "")} placeholder="Max Ft" aria-invalid={Boolean(priceError) || undefined} aria-describedby={priceError ? "deal-price-error" : undefined} onChange={(event) => typePrice("max", event.target.value)} onBlur={() => applyPrice("max", maxDraft)} onKeyDown={(event) => priceKey("max", event)} /></label>
                  </div>
                  {priceError && <p className="price-error caption-5" id="deal-price-error">{priceError}</p>}
                </div>
                {filtered && <button type="button" className="text-button caption-1 clear-filters" onClick={clearAll}>Clear all</button>}
                <label className="sort-field">
                  <span className="sort-label caption-2">Sort</span>
                  <select className="pill-field body-5" name="sort" value={chosen.sort} onChange={(event) => change({ sort: isDealSort(event.target.value) ? event.target.value : "discount" })}>
                    {DEAL_SORTS.map((sort) => <option key={sort} value={sort}>{SORT_LABELS[sort]}</option>)}
                  </select>
                </label>
              </div>
            </div>

            <div className="results-head">
              <h2 id="results-title" ref={resultsTitle} tabIndex={-1} className="heading-6 md:heading-5">{dealsHeading(chosen)}</h2>
              {!(status === "error" && items.length === 0) && <span className="results-count caption-2">{firstLoading ? (items.length ? "Updating…" : "Finding deals…") : countLine}</span>}
            </div>
            {status === "loading" && items.length === 0 && <><p className="loading-note body-6">Finding deals from every shop…</p><LoadingGrid /></>}
            {status === "error" && items.length === 0 && <div className="empty-state error-state" role="alert"><span className="empty-icon" aria-hidden="true"><Icon name="warning-circle" size={24} /></span><h3 className="heading-6">Search failed</h3><p className="body-6">{error}</p><button className="btn btn-secondary button-md" type="button" disabled={busy} onClick={() => retry(true)}>Try again<Icon name="magnifying-glass" /></button></div>}
            {status === "ready" && items.length === 0 && !hasMore && <div className="empty-state"><span className="empty-icon" aria-hidden="true"><Icon name="magnifying-glass" size={24} /></span><h3 className="heading-6">{emptyTitle}</h3><p className="body-6">{filtered ? "Try a lower discount, a wider budget, another type or fewer words." : "We have no discounts to show at the moment. Check back later."}</p>{filtered && <button className="btn btn-secondary button-md" type="button" onClick={clearAll}>Clear filters</button>}</div>}
            {items.length > 0 && <DealGrid items={items} firstNew={firstNew} now={resultsAt} updating={updating} />}
            {/* With no cards yet but a cursor (every deal on a page was unusable), it keeps loading. */}
            {hasMore && status !== "error" && <div ref={moreTrigger} className="more-trigger" aria-hidden="true" />}
            {loadingMore && <p className="more-loading caption-2" aria-hidden="true">Loading more deals…</p>}
            {status === "error" && items.length > 0 && <p className="more-error body-6" role="alert"><Icon name="warning-circle" />The next deals did not load. {error}</p>}
            {/* A failed page stops the loading by itself; this retries it. */}
            {status === "error" && items.length > 0 && nextCursor && <button className="load-more btn btn-secondary button-md" type="button" aria-disabled={busy || undefined} onClick={() => retry(false)}>Try again<Icon name="arrow-down" /></button>}
            {status === "ready" && items.length > 0 && !hasMore && <p className="results-end body-5">That&apos;s everything: {countLine}.</p>}
          </section>
        </div>
      </main>
      <SiteFooter>
        <p>Prices and discounts are checked at the time shown. A shop&apos;s sale shows its own old price; a drop we tracked compares with the lowest price of the 30 days before. Final details are on the shop&apos;s website.</p>
      </SiteFooter>
    </>
  );
}
