"use client";

import { useEffect, useEffectEvent, useMemo, useState } from "react";
import { CHANGES, COMMANDS, filterShops, hasShopFilters, isParked, NO_SHOP_FILTERS, OUTCOME_ORDER, OUTCOMES, parseShops, relativeTime, type ShopFilters, shopFiltersFromUrl, shopFiltersToUrl, shopOutcome, type ShopRow, type ShopsData } from "../../../lib/admin";
import { Icon } from "../../_components/icons";
import { type CallResult, useAdmin } from "./admin-shell";
import { Badge, ChangeBadge } from "./badge";

const number = new Intl.NumberFormat("hu-HU");
// shop_health.changes, as docs/admin.md explains them.
const CHANGE_MEANINGS: Record<string, string> = {
  new: "The shop's first check.",
  recovered: "Saved offers again after a blocked or failed check.",
  "started failing": "Failed after a check that saved offers.",
  "now blocked": "Blocked, and the check before was not.",
  "big drop": "Saved less than half as many offers as the previous check of the same kind.",
};
const when = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Budapest" });

export function ShopsView() {
  const { call } = useAdmin();
  const [data, setData] = useState<ShopsData | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  // The filters live in the page address, so a link from the Pipelines page opens them set. This
  // view only renders in the browser, after the session check, so the address is there to read.
  const [filters, setFilters] = useState<ShopFilters>(() => (typeof window === "undefined" ? NO_SHOP_FILTERS : shopFiltersFromUrl(window.location.search)));
  const [now, setNow] = useState<Date | null>(null);

  // Shows what the API answered.
  function show(result: CallResult<ShopsData>) {
    if (result.ok) {
      setData(result.data);
      setStatus("ready");
      setNow(new Date());
    } else if (result.status !== 401) {
      setError(result.detail);
      setStatus("error");
    }
  }

  // A press of Reload or Try again: shows that it is working.
  async function reload() {
    setStatus("loading");
    show(await call("/shops", parseShops));
  }

  const firstLoad = useEffectEvent(() => void call("/shops", parseShops).then(show));
  useEffect(() => {
    firstLoad();
  }, []);

  function change(next: Partial<ShopFilters>) {
    const merged = { ...filters, ...next };
    setFilters(merged);
    const query = shopFiltersToUrl(merged);
    window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
  }

  const rows = useMemo(() => (data ? filterShops(data.shops, filters) : []), [data, filters]);
  const counts = useMemo(() => {
    const shops = data?.shops ?? [];
    return {
      changed: shops.filter((row) => row.changes.length > 0).length,
      failing: shops.filter((row) => row.failing).length,
      parked: shops.filter(isParked).length,
      clothes: shops.filter((row) => row.pipeline === "clothes").length,
      deals: shops.filter((row) => row.pipeline === "deals").length,
      types: shops.reduce<Record<string, number>>((all, row) => ({ ...all, [row.type]: (all[row.type] ?? 0) + 1 }), {}),
    };
  }, [data]);

  if (!data) {
    if (status === "error") {
      return (
        <div className="empty-state error-state" role="alert">
          <span className="empty-icon" aria-hidden="true"><Icon name="warning-circle" size={24} /></span>
          <h2 className="heading-6">The shops did not load</h2>
          <p className="body-6">{error}</p>
          <button className="btn btn-secondary button-md" type="button" onClick={() => void reload()}>Try again</button>
        </div>
      );
    }
    return <p className="loading-note body-6" role="status">Loading every shop and its last check…</p>;
  }

  const filtered = hasShopFilters(filters);
  const types = Object.entries(data.types).filter(([key]) => counts.types[key]);
  const countLine = filtered ? `${number.format(rows.length)} of ${number.format(data.shops.length)} shops` : `${number.format(data.shops.length)} shops`;
  return (
    <section className="admin-section" aria-labelledby="shops-title">
      <p className="visually-hidden" role="status" aria-live="polite">{status === "loading" ? "Reloading the shops…" : `Showing ${countLine}.`}</p>
      <div className="admin-section-head">
        <h2 id="shops-title" className="heading-6">Shops</h2>
        <p className="admin-refresh caption-2">
          {now && <span>Updated {when.format(now)}</span>}
          <button className="text-button caption-1" type="button" onClick={() => void reload()} aria-busy={status === "loading" || undefined}>{status === "loading" ? "Reloading…" : "Reload"}</button>
        </p>
      </div>
      {status === "error" && <p className="admin-error body-6" role="alert"><Icon name="warning-circle" size={18} />Could not reload: {error}</p>}
      <ul className="health-counts shop-summary" aria-label="Shops by their last check">
        {OUTCOME_ORDER.map((outcome) => <li key={outcome}><Badge outcome={outcome} count={data.summary[outcome]} /></li>)}
      </ul>
      <details className="outcome-legend">
        <summary className="body-5">What the outcomes and changes mean</summary>
        <dl className="caption-2">
          {OUTCOME_ORDER.map((outcome) => <div key={outcome}><dt><Badge outcome={outcome} /></dt><dd>{OUTCOMES[outcome].meaning}.</dd></div>)}
          {Object.keys(CHANGES).map((change) => <div key={change}><dt><ChangeBadge change={change} /></dt><dd>{CHANGE_MEANINGS[change]}</dd></div>)}
        </dl>
      </details>

      <div className="live-filters shop-filters" role="region" aria-label="Filters">
        <div className="search-bar shop-search">
          <Icon name="magnifying-glass" size={20} />
          <label className="visually-hidden" htmlFor="shop-words">Find a shop by name or key</label>
          <input id="shop-words" className="search-input body-3" type="search" maxLength={80} value={filters.query} onChange={(event) => change({ query: event.target.value })} placeholder="Find a shop, e.g. reserved" autoComplete="off" />
        </div>
        <div className="filter-panel">
          <button type="button" className="sale-toggle button-xsm" aria-pressed={filters.changed} onClick={() => change({ changed: !filters.changed })}>Changed <span className="chip-count">{counts.changed}</span></button>
          <button type="button" className="sale-toggle button-xsm" aria-pressed={filters.failing} onClick={() => change({ failing: !filters.failing })}>Failing or blocked <span className="chip-count">{counts.failing}</span></button>
          <button type="button" className="sale-toggle button-xsm" aria-pressed={filters.parked} onClick={() => change({ parked: !filters.parked })}>Parked or blocked in config <span className="chip-count">{counts.parked}</span></button>
          <label className={`pill-select${filters.pipeline ? " is-set" : ""}`}>
            <span className="visually-hidden">Pipeline</span>
            <select className="pill-field body-5" value={filters.pipeline} onChange={(event) => change({ pipeline: event.target.value === "clothes" || event.target.value === "deals" ? event.target.value : "" })}>
              <option value="">Both pipelines</option>
              <option value="clothes">Clothes ({counts.clothes})</option>
              <option value="deals">Deals ({counts.deals})</option>
            </select>
          </label>
          <label className={`pill-select${filters.type ? " is-set" : ""}`}>
            <span className="visually-hidden">Type of shop</span>
            <select className="pill-field body-5" value={filters.type} onChange={(event) => change({ type: event.target.value })}>
              <option value="">Every type</option>
              {types.map(([key, label]) => <option key={key} value={key}>{label} ({counts.types[key]})</option>)}
            </select>
          </label>
          {filtered && <button type="button" className="text-button caption-1 clear-filters" onClick={() => change(NO_SHOP_FILTERS)}>Clear all</button>}
        </div>
      </div>

      <p className="results-count caption-2 shop-count">Showing {countLine}</p>
      {rows.length === 0 ? (
        <div className="empty-state">
          <span className="empty-icon" aria-hidden="true"><Icon name="magnifying-glass" size={24} /></span>
          <h3 className="heading-6">No shops match these filters.</h3>
          <p className="body-6">Try fewer filters or other words.</p>
          <button className="btn btn-secondary button-md" type="button" onClick={() => change(NO_SHOP_FILTERS)}>Clear filters</button>
        </div>
      ) : (
        <table className="shop-table">
          <caption className="visually-hidden">Every configured shop with its last check, what it saved and what changed</caption>
          <thead>
            <tr>
              <th scope="col">Shop</th>
              <th scope="col">Last check</th>
              <th scope="col" className="numeric">Saved</th>
              <th scope="col" className="numeric">In the catalogue</th>
              <th scope="col">What changed</th>
            </tr>
          </thead>
          <tbody>{rows.map((row) => <ShopLine key={row.key} row={row} data={data} now={now} />)}</tbody>
        </table>
      )}
      <p className="caption-2 flow-note">A refresh with nothing due records an empty check without contacting the shop, so each shop is judged by its last check that reached it. &quot;Parked or blocked in config&quot; shops stay out of the scheduled runs until their status in source_definitions.toml changes; they are listed here for a later look.</p>
    </section>
  );
}

function ShopLine({ row, data, now }: { row: ShopRow; data: ShopsData; now: Date | null }) {
  const latest = row.latest;
  const problem = latest ? latest.stopReason || latest.errorSummary : "";
  const finished = latest?.finishedAt ? new Date(latest.finishedAt) : null;
  return (
    <tr className={row.failing ? "is-failing" : undefined}>
      <th scope="row" data-label="Shop">
        <span className="shop-name body-4" lang="hu">{row.name}</span>
        <span className="shop-meta caption-5"><code>{row.key}</code> · {data.pipelines[row.pipeline] ?? row.pipeline} · {data.types[row.type] ?? row.type}</span>
        {isParked(row) && <span className="shop-config"><span className={`admin-badge caption-3 ${row.configStatus === "blocked" ? "tone-blocked" : "tone-never"}`}>{data.configStatuses[row.configStatus] ?? row.configStatus}</span>{row.crawlable ? <span className="caption-5"> can run by hand</span> : <span className="caption-5"> not crawlable</span>}</span>}
        {isParked(row) && row.notes && <span className="shop-notes caption-5">{row.notes}</span>}
      </th>
      <td data-label="Last check">
        <span className="check-head"><Badge outcome={shopOutcome(row)} />{latest && <span className="caption-2">{COMMANDS[latest.command]?.label ?? latest.command}{finished && <> · <time dateTime={latest.finishedAt!} title={when.format(finished)}>{now ? relativeTime(finished, now) : when.format(finished)}</time></>}</span>}</span>
        {problem && <span className="check-problem caption-5">{problem}</span>}
        {row.idleAfter > 0 && <span className="caption-5 check-idle">+{row.idleAfter} later with nothing due</span>}
        {latest?.runUrl && <a className="check-run caption-5" href={latest.runUrl} target="_blank" rel="noopener noreferrer">Run on GitHub<Icon name="arrow-up-right" size={12} /></a>}
      </td>
      <td data-label="Saved" className="numeric">
        {latest ? <><span className="body-5">{number.format(latest.recordsSaved)}</span><span className="caption-5 cell-sub">{row.previous ? `prev. ${number.format(row.previous.recordsSaved)}` : `of ${number.format(latest.recordsDiscovered)} found`}</span></> : <span className="caption-2 cell-none">–</span>}
      </td>
      <td data-label="In the catalogue" className="numeric">
        <span className="body-5">{number.format(row.offers)} offers</span>
        <span className="caption-5 cell-sub">{number.format(row.deals)} deals</span>
      </td>
      <td data-label="What changed">
        {row.changes.length ? <span className="change-list">{row.changes.map((change) => <ChangeBadge key={change} change={change} />)}</span> : <span className="caption-2 cell-none">No change</span>}
      </td>
    </tr>
  );
}
