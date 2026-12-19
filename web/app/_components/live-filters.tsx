"use client";

import { KeyboardEvent as ReactKeyboardEvent, ReactNode, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { activeFilters, BASIC_COLOURS, type Facets, GENDER_LABELS, normalisePrice, visibleSizes, withoutFilters } from "../../lib/filters";
import { CATEGORIES, effectiveSort, GENDERS, isSort, type SearchState } from "../../lib/search-url";
import { Icon } from "./icons";

type Shop = { key: string; name: string; offers: number };
type Option = { value: string; label: string; count?: number };

// What a photo search can filter on: the photo endpoint reads shop, category, colour, size and
// a highest price. Who it is for, a lowest price, "on sale" and the order are text-search only.
const FALLBACK_SHOPS: [string, string][] = [["reserved", "Reserved"], ["sinsay", "Sinsay"], ["mohito", "Mohito"], ["house", "House"], ["cropp", "Cropp"], ["zara", "Zara"], ["hm", "H&M"], ["pullandbear", "Pull&Bear"], ["aboutyou", "ABOUT YOU"], ["answear", "Answear"]];
const PHONE = "(max-width: 640px)";
// Typing a price applies it after this long without a key, or at once on Enter or leaving the box.
const PRICE_IDLE_MS = 600;

const money = new Intl.NumberFormat("hu-HU", { maximumFractionDigits: 0 });
const capitalised = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
const withCount = (label: string, count: number | undefined) => (count === undefined ? label : `${label} (${money.format(count)})`);

function subscribePhone(onChange: () => void) {
  const query = window.matchMedia(PHONE);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

// A count beside a chip's label; read out as "52 offers", or what the caller says it counts.
function Count({ value, unit = "offers" }: { value: number; unit?: string }) {
  return <span className="chip-count caption-4"><span className="visually-hidden">, </span>{money.format(value)}<span className="visually-hidden"> {unit}</span></span>;
}

/**
 * The live filters above the results. Every change calls `onChange` with the fields it changes;
 * the page runs the search again at once. On phones the controls open in a bottom sheet from a
 * "Filters (n)" button; the order stays beside that button.
 */
export function LiveFilters({ state, facets, kind, demoMode, shops, shopName, countLabel, updating, onChange }: {
  state: SearchState;
  facets: Facets | null;
  kind: "text" | "photo";
  demoMode: boolean;
  shops: Shop[] | null;
  shopName: (key: string) => string;
  countLabel: string;
  updating: boolean;
  onChange: (patch: Partial<SearchState>) => void;
}) {
  const isPhone = useSyncExternalStore(subscribePhone, () => window.matchMedia(PHONE).matches, () => false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [moreSizes, setMoreSizes] = useState(false);
  // What is typed in a box and not applied yet; null shows the applied value.
  const [minDraft, setMinDraft] = useState<string | null>(null);
  const [maxDraft, setMaxDraft] = useState<string | null>(null);
  const [sizeDraft, setSizeDraft] = useState<string | null>(null);
  const [priceError, setPriceError] = useState("");
  const priceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sheet = useRef<HTMLDialogElement | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const text = kind === "text";
  const sheetShown = sheetOpen && isPhone;

  useEffect(() => () => {
    if (priceTimer.current) clearTimeout(priceTimer.current);
  }, []);

  // The sheet is a modal <dialog>: the page behind it is inert and Escape closes it.
  useEffect(() => {
    const dialog = sheet.current;
    if (!dialog) return;
    if (sheetShown && !dialog.open) dialog.showModal();
    if (!sheetShown && dialog.open) dialog.close();
  }, [sheetShown]);

  function change(patch: Partial<SearchState>) {
    if (priceTimer.current) clearTimeout(priceTimer.current);
    priceTimer.current = null;
    setMinDraft(null);
    setMaxDraft(null);
    setSizeDraft(null);
    setPriceError("");
    onChange(patch);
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
    const min = which === "min" ? value : state.minPrice;
    const max = which === "max" ? value : state.maxPrice;
    if (min && max && Number(min) > Number(max)) {
      if (!quiet) setPriceError("The lowest price is above the highest.");
      return;
    }
    setPriceError("");
    // While the shopper is still in the box, keep their typing as it is; leaving it shows the applied value.
    if (!quiet && which === "min") setMinDraft(null);
    if (!quiet && which === "max") setMaxDraft(null);
    if (value !== (which === "min" ? state.minPrice : state.maxPrice)) onChange(which === "min" ? { minPrice: value } : { maxPrice: value });
  }

  function typePrice(which: "min" | "max", raw: string) {
    if (which === "min") setMinDraft(raw);
    else setMaxDraft(raw);
    if (priceTimer.current) clearTimeout(priceTimer.current);
    priceTimer.current = setTimeout(() => applyPrice(which, raw, true), PRICE_IDLE_MS);
  }

  function applySize() {
    if (sizeDraft === null) return;
    const value = sizeDraft.trim().slice(0, 40);
    setSizeDraft(null);
    if (value !== state.size.trim()) onChange({ size: value });
  }

  function openSheet() {
    setSheetOpen(true);
  }

  // Back to the button that opened the sheet, so keyboard users keep their place.
  function sheetClosed() {
    setSheetOpen(false);
    opener.current?.focus();
  }

  // Tab and Shift+Tab go round the sheet's own controls.
  function trapFocus(event: ReactKeyboardEvent<HTMLDialogElement>) {
    if (event.key !== "Tab") return;
    const focusable = [...event.currentTarget.querySelectorAll<HTMLElement>("button:not(:disabled), select:not(:disabled), input:not(:disabled), [href]")].filter((element) => element.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  const chips = activeFilters(state, shopName).filter((chip) => text || !["gender", "minPrice", "onSale"].includes(chip.key));
  const genderCounts = new Map((facets?.genders ?? []).map((entry) => [entry.value, entry.count]));
  // The most listed sizes first; "More sizes" shows every size the results list.
  const sizeList = facets ? visibleSizes(facets.sizes, state.size.trim()) : null;
  const sizeChips = facets && sizeList && moreSizes ? visibleSizes(facets.sizes, state.size.trim(), facets.sizes.length) : sizeList;
  const shopOptions: Option[] = facets
    ? facets.sources
    : demoMode ? [{ value: "demo", label: "Local demo" }] : shops ? shops.map((shop) => ({ value: shop.key, label: shop.name, count: shop.offers })) : FALLBACK_SHOPS.map(([value, label]) => ({ value, label }));
  const categoryOptions: Option[] = (facets ? facets.categories : CATEGORIES.map((value) => ({ value }))).map((entry) => ({ ...entry, label: capitalised(entry.value) }));
  const colourOptions: Option[] = (facets ? facets.colours : BASIC_COLOURS.map((value) => ({ value }))).map((entry) => ({ ...entry, label: capitalised(entry.value) }));
  // A chosen value the list does not hold (none of it left, or from an old link) still shows.
  const keep = (options: Option[], chosen: string, label: string) => (chosen && !options.some((option) => option.value === chosen) ? [{ value: chosen, label }, ...options] : options);
  const optionList = (options: Option[]) => options.map((option) => <option key={option.value} value={option.value}>{withCount(option.label, option.count)}</option>);
  const price = facets?.price;
  const sort = effectiveSort(state);
  const fieldId = (name: string) => `${isPhone ? "sheet" : "bar"}-${name}`;

  const controls: ReactNode = (
    <>
      <div className="filter-row">
        {text && (
          <div className="filter-group" role="group" aria-labelledby={fieldId("gender")}>
            <span className="filter-label title-5" id={fieldId("gender")}>For</span>
            <div className="chip-set">
              {GENDERS.map((gender) => {
                const count = genderCounts.get(gender);
                const pressed = state.gender === gender;
                return <button key={gender} type="button" className="filter-chip button-sm" aria-pressed={pressed} disabled={!pressed && count === 0} onClick={() => change({ gender: pressed ? "" : gender })}>{GENDER_LABELS[gender]}{count !== undefined && <Count value={count} />}</button>;
              })}
            </div>
          </div>
        )}
        {sizeChips && sizeList ? (
          sizeChips.shown.length > 0 && (
            <div className="filter-group size-group" role="group" aria-labelledby={fieldId("size")}>
              <span className="filter-label title-5" id={fieldId("size")}>Size</span>
              <div className="chip-set">
                {sizeChips.shown.map((size) => {
                  const pressed = state.size.trim() === size.value;
                  return <button key={size.value} type="button" className="filter-chip button-sm" aria-pressed={pressed} title={size.count > 0 ? `${money.format(size.count)} ${size.count === 1 ? "offer lists" : "offers list"} this size` : "No offer here lists this size; shops that list no sizes are shown"} onClick={() => change({ size: pressed ? "" : size.value })}>{size.label}{size.count > 0 && <Count value={size.count} unit={size.count === 1 ? "offer lists it" : "offers list it"} />}</button>;
                })}
                {sizeList.hidden > 0 && <button type="button" className="text-button button-sm" aria-expanded={moreSizes} onClick={() => setMoreSizes((open) => !open)}>{moreSizes ? "Fewer sizes" : `More sizes (${sizeList.hidden})`}</button>}
              </div>
            </div>
          )
        ) : (
          <label className="filter-group size-input">
            <span className="filter-label title-5">Size</span>
            <input className="field body-3" value={sizeDraft ?? state.size} placeholder="Any size, e.g. M or 40" enterKeyHint="done" onChange={(event) => setSizeDraft(event.target.value)} onBlur={applySize} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applySize(); } }} />
          </label>
        )}
      </div>
      <div className={`filter-fields${text ? "" : " photo-fields"}`}>
        <label className="title-5">Shop<select className="field body-3" value={state.source} onChange={(event) => change({ source: event.target.value })}><option value="">{demoMode ? "All demo items" : "All shops"}</option>{optionList(keep(shopOptions, state.source, shopName(state.source)))}</select></label>
        <label className="title-5">Category<select className="field body-3" value={state.category} onChange={(event) => change({ category: event.target.value })}><option value="">All categories</option>{optionList(keep(categoryOptions, state.category, capitalised(state.category)))}</select></label>
        <label className="title-5">Colour<select className="field body-3" value={state.colour.trim()} onChange={(event) => change({ colour: event.target.value })}><option value="">Any colour</option>{optionList(keep(colourOptions, state.colour.trim(), capitalised(state.colour.trim())))}</select></label>
        <div className="price-field" role="group" aria-labelledby={fieldId("price")}>
          <span className="filter-label title-5" id={fieldId("price")}>{text ? "Price · Ft" : "Highest price · Ft"}</span>
          <div className="price-inputs">
            {text && <label className="price-box"><span className="visually-hidden">Lowest price in forints</span><input className="field body-3" inputMode="numeric" autoComplete="off" enterKeyHint="done" value={minDraft ?? (state.minPrice ? money.format(Number(state.minPrice)) : "")} placeholder={price ? `from ${money.format(price.min)}` : "from"} aria-invalid={Boolean(priceError) || undefined} aria-describedby={priceError ? fieldId("price-error") : undefined} onChange={(event) => typePrice("min", event.target.value)} onBlur={() => applyPrice("min", minDraft)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applyPrice("min", minDraft); } }} /></label>}
            {text && <span className="price-dash" aria-hidden="true">–</span>}
            <label className="price-box"><span className="visually-hidden">Highest price in forints</span><input className="field body-3" inputMode="numeric" autoComplete="off" enterKeyHint="done" value={maxDraft ?? (state.maxPrice ? money.format(Number(state.maxPrice)) : "")} placeholder={price ? `to ${money.format(price.max)}` : text ? "to" : "No limit"} aria-invalid={Boolean(priceError) || undefined} aria-describedby={priceError ? fieldId("price-error") : undefined} onChange={(event) => typePrice("max", event.target.value)} onBlur={() => applyPrice("max", maxDraft)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applyPrice("max", maxDraft); } }} /></label>
          </div>
          {priceError && <p className="price-error caption-5" id={fieldId("price-error")}>{priceError}</p>}
        </div>
        {text && <button type="button" className="filter-chip sale-toggle button-sm" aria-pressed={state.onSale} disabled={!state.onSale && facets?.onSale === 0} onClick={() => change({ onSale: !state.onSale })}>On sale only{facets?.onSale != null && <Count value={facets.onSale} />}</button>}
      </div>
    </>
  );

  return (
    <div className="live-filters" role="region" aria-label="Filters">
      {!isPhone && <div className="filter-panel">{controls}</div>}
      <div className="filter-toolbar">
        <button ref={opener} type="button" className="filters-open btn btn-secondary btn-sm button-sm" aria-haspopup="dialog" aria-expanded={sheetShown} onClick={openSheet}><Icon name="sliders-horizontal" size={16} />Filters{chips.length > 0 && <span className="filter-count caption-3">{chips.length}<span className="visually-hidden"> set</span></span>}</button>
        {chips.length > 0 && (
          <div className="active-filters" role="group" aria-label="Chosen filters">
            {chips.map((chip) => <button key={chip.key} type="button" className="active-chip button-xsm" onClick={() => change({ [chip.key]: chip.key === "onSale" ? false : "" })}><span className="visually-hidden">Remove filter: </span>{chip.label}<Icon name="x" size={14} /></button>)}
            <button type="button" className="text-button button-sm" onClick={() => change(withoutFilters(state))}>Clear all</button>
          </div>
        )}
        {text && (
          <label className="sort-field">
            <span className="sort-label title-5">Sort</span>
            <select className="field body-3" value={sort} onChange={(event) => change({ sort: isSort(event.target.value) ? event.target.value : null })}><option value="relevance">Best match</option><option value="price-asc">Lowest price</option><option value="price-desc">Highest price</option><option value="recent">Freshest price</option><option value="discount">Biggest discount</option></select>
          </label>
        )}
      </div>
      {isPhone && (
        <dialog ref={sheet} className="filter-sheet" aria-labelledby="filter-sheet-title" onClose={sheetClosed} onKeyDown={trapFocus} onClick={(event) => { if (event.target === event.currentTarget) setSheetOpen(false); }}>
          <div className="sheet-head">
            <h2 className="heading-6" id="filter-sheet-title">Filters</h2>
            <button type="button" className="sheet-close btn btn-secondary btn-sm button-sm" onClick={() => setSheetOpen(false)}><Icon name="x" size={16} /><span className="visually-hidden">Close filters</span></button>
          </div>
          <div className="sheet-body">{controls}</div>
          <div className="sheet-foot">
            <button type="button" className="text-button button-sm" disabled={chips.length === 0} onClick={() => change(withoutFilters(state))}>Clear all</button>
            <button type="button" className="btn btn-primary button-md" aria-busy={updating || undefined} onClick={() => setSheetOpen(false)}>{updating ? "Updating…" : `Show ${countLabel}`}</button>
          </div>
        </dialog>
      )}
    </div>
  );
}
