"use client";

import { KeyboardEvent as ReactKeyboardEvent, ReactNode, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { activeFilters, BASIC_COLOURS, type Facets, GENDER_LABELS, normalisePrice, visibleSizes, withoutFilters } from "../../lib/filters";
import { CATEGORIES, effectiveSort, GENDERS, isSort, type SearchState } from "../../lib/search-url";
import { Icon } from "./icons";

type Shop = { key: string; name: string; offers: number };
type Option = { value: string; label: string; count?: number; disabled?: boolean };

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

// One compact dropdown per filter. In the bar the field name lives in the first option ("Any
// size") and in a hidden label; in the phone sheet the label shows above a full-width field.
function Dropdown({ name, label, value, empty, options, onPick, inSheet }: { name: string; label: string; value: string; empty: string; options: Option[]; onPick: (value: string) => void; inSheet: boolean }) {
  return (
    <label className={`pill-select${value ? " is-set" : ""}`}>
      <span className={inSheet ? "filter-label title-5" : "visually-hidden"}>{label}</span>
      <select className="pill-field body-5" name={name} value={value} onChange={(event) => onPick(event.target.value)}>
        <option value="">{empty}</option>
        {options.map((option) => <option key={option.value} value={option.value} disabled={option.disabled}>{withCount(option.label, option.count)}</option>)}
      </select>
    </label>
  );
}

// The order of the results. On wider screens it sits at the end of the results heading row; on
// phones the filters render it beside the Filters button.
export function SortSelect({ state, onChange }: { state: SearchState; onChange: (patch: Partial<SearchState>) => void }) {
  return (
    <label className="sort-field">
      <span className="sort-label caption-2">Sort</span>
      <select className="pill-field body-5" value={effectiveSort(state)} onChange={(event) => onChange({ sort: isSort(event.target.value) ? event.target.value : null })}><option value="relevance">Best match</option><option value="price-asc">Lowest price</option><option value="price-desc">Highest price</option><option value="recent">Freshest price</option><option value="discount">Biggest discount</option></select>
    </label>
  );
}

/**
 * The live filters above the results. Every change calls `onChange` with the fields it changes;
 * the page runs the search again at once. On wider screens each dropdown shows its own choice and
 * one "Clear all" ends the row. On phones the controls open in a bottom sheet from a
 * "Filters (n)" button, the order sits beside that button, and the chosen filters show as chips.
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
  const shopOptions: Option[] = facets
    ? facets.sources
    : demoMode ? [{ value: "demo", label: "Local demo" }] : shops ? shops.map((shop) => ({ value: shop.key, label: shop.name, count: shop.offers })) : FALLBACK_SHOPS.map(([value, label]) => ({ value, label }));
  const categoryOptions: Option[] = (facets ? facets.categories : CATEGORIES.map((value) => ({ value }))).map((entry) => ({ ...entry, label: capitalised(entry.value) }));
  const colourOptions: Option[] = (facets ? facets.colours : BASIC_COLOURS.map((value) => ({ value }))).map((entry) => ({ ...entry, label: capitalised(entry.value) }));
  // A chosen value the list does not hold (none of it left, or from an old link) still shows.
  const keep = (options: Option[], chosen: string, label: string) => (chosen && !options.some((option) => option.value === chosen) ? [{ value: chosen, label }, ...options] : options);
  const price = facets?.price;
  const fieldId = (name: string) => `${isPhone ? "sheet" : "bar"}-${name}`;

  const genderOptions: Option[] = GENDERS.map((gender) => {
    const count = genderCounts.get(gender);
    return { value: gender, label: GENDER_LABELS[gender], count, disabled: state.gender !== gender && count === 0 };
  });
  // Every size the results list, in size order; a size that only shops without size lists match
  // shows no count (choosing it keeps those shops' offers, after the ones that list it).
  const sizeOptions: Option[] | null = facets ? visibleSizes(facets.sizes, state.size.trim(), facets.sizes.length).shown.map((size) => ({ value: size.value, label: `Size ${size.label}`, count: size.count > 0 ? size.count : undefined })) : null;

  // Only one copy shows at a time: the bar on wider screens, the sheet on phones.
  const inSheet = isPhone;
  const controls: ReactNode = (
    <>
      {text && <Dropdown name="gender" label="For" value={state.gender} empty="For anyone" options={genderOptions} onPick={(value) => change({ gender: value })} inSheet={inSheet} />}
      {sizeOptions
        ? sizeOptions.length > 0 && <Dropdown name="size" label="Size" value={state.size.trim()} empty="Any size" options={sizeOptions} onPick={(value) => change({ size: value })} inSheet={inSheet} />
        : (
          <label className={`pill-input size-input${state.size ? " is-set" : ""}`}>
            <span className={inSheet ? "filter-label title-5" : "visually-hidden"}>Size</span>
            <input className="pill-field body-5" value={sizeDraft ?? state.size} placeholder="Any size" enterKeyHint="done" onChange={(event) => setSizeDraft(event.target.value)} onBlur={applySize} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applySize(); } }} />
          </label>
        )}
      <Dropdown name="source" label="Shop" value={state.source} empty={demoMode ? "All demo items" : "All shops"} options={keep(shopOptions, state.source, shopName(state.source))} onPick={(value) => change({ source: value })} inSheet={inSheet} />
      <Dropdown name="category" label="Category" value={state.category} empty="All categories" options={keep(categoryOptions, state.category, capitalised(state.category))} onPick={(value) => change({ category: value })} inSheet={inSheet} />
      <Dropdown name="colour" label="Colour" value={state.colour.trim()} empty="Any colour" options={keep(colourOptions, state.colour.trim(), capitalised(state.colour.trim()))} onPick={(value) => change({ colour: value })} inSheet={inSheet} />
      <div className={`price-field${state.minPrice || state.maxPrice ? " is-set" : ""}`} role="group" aria-labelledby={fieldId("price")}>
        <span className={inSheet ? "filter-label title-5" : "visually-hidden"} id={fieldId("price")}>{text ? "Price in forints" : "Highest price in forints"}</span>
        <div className="price-inputs">
          {text && <label className="price-box"><span className="visually-hidden">Lowest price in forints</span><input className="pill-field body-5" inputMode="numeric" autoComplete="off" enterKeyHint="done" value={minDraft ?? (state.minPrice ? money.format(Number(state.minPrice)) : "")} placeholder={price ? `${money.format(price.min)} Ft` : "Min Ft"} aria-invalid={Boolean(priceError) || undefined} aria-describedby={priceError ? fieldId("price-error") : undefined} onChange={(event) => typePrice("min", event.target.value)} onBlur={() => applyPrice("min", minDraft)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applyPrice("min", minDraft); } }} /></label>}
          {text && <span className="price-dash" aria-hidden="true">–</span>}
          <label className="price-box"><span className="visually-hidden">Highest price in forints</span><input className="pill-field body-5" inputMode="numeric" autoComplete="off" enterKeyHint="done" value={maxDraft ?? (state.maxPrice ? money.format(Number(state.maxPrice)) : "")} placeholder={price ? `${money.format(price.max)} Ft` : text ? "Max Ft" : "Any price"} aria-invalid={Boolean(priceError) || undefined} aria-describedby={priceError ? fieldId("price-error") : undefined} onChange={(event) => typePrice("max", event.target.value)} onBlur={() => applyPrice("max", maxDraft)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applyPrice("max", maxDraft); } }} /></label>
        </div>
        {priceError && <p className="price-error caption-5" id={fieldId("price-error")}>{priceError}</p>}
      </div>
      {text && <button type="button" className="sale-toggle body-5" aria-pressed={state.onSale} disabled={!state.onSale && facets?.onSale === 0} onClick={() => change({ onSale: !state.onSale })}>On sale{facets?.onSale != null && <Count value={facets.onSale} />}</button>}
      {!inSheet && chips.length > 0 && <button type="button" className="text-button caption-1 clear-filters" onClick={() => change(withoutFilters(state))}>Clear all</button>}
    </>
  );


  return (
    <div className="live-filters" role="region" aria-label="Filters">
      <div className="filter-bar">
        {!isPhone && <div className="filter-panel">{controls}</div>}
        {isPhone && <button ref={opener} type="button" className="filters-open body-5" aria-haspopup="dialog" aria-expanded={sheetShown} onClick={openSheet}><Icon name="sliders-horizontal" size={16} />Filters{chips.length > 0 && <span className="filter-count caption-3">{chips.length}<span className="visually-hidden"> set</span></span>}</button>}
        {text && isPhone && <SortSelect state={state} onChange={change} />}
      </div>
      {isPhone && chips.length > 0 && (
        <div className="active-filters" role="group" aria-label="Chosen filters">
          {chips.map((chip) => <button key={chip.key} type="button" className="active-chip caption-1" onClick={() => change({ [chip.key]: chip.key === "onSale" ? false : "" })}><span className="visually-hidden">Remove filter: </span>{chip.label}<Icon name="x" size={12} /></button>)}
          <button type="button" className="text-button caption-1" onClick={() => change(withoutFilters(state))}>Clear all</button>
        </div>
      )}
      {isPhone && (
        <dialog ref={sheet} className="filter-sheet" aria-labelledby="filter-sheet-title" onClose={sheetClosed} onKeyDown={trapFocus} onClick={(event) => { if (event.target === event.currentTarget) setSheetOpen(false); }}>
          <div className="sheet-head">
            <h2 className="heading-6" id="filter-sheet-title">Filters</h2>
            <button type="button" className="sheet-close" onClick={() => setSheetOpen(false)}><Icon name="x" size={20} /><span className="visually-hidden">Close filters</span></button>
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
