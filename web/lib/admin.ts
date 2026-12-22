// The admin pages (/admin and /admin/shops): what the API's /api/v1/admin/* answers, and the small
// rules the pages apply to it. The API is src/fashion_finder_data/catalogue/admin_api.py.
//
// The admin always calls the API on this site's own origin, through the /api/v1 rewrite in
// next.config.ts, never on NEXT_PUBLIC_API_BASE_URL: the session cookie then belongs to this
// origin, and the API's CORS answers never carry credentials.

export const ADMIN_API = "/api/v1/admin";
// Set by the API at sign-in, removed at sign-out or when the session is gone. It holds nothing
// secret; it only tells the header to show the Admin tab without asking the API on every page.
export const ADMIN_HINT_COOKIE = "ff_admin";
// The header listens for this after a sign-in or sign-out on this tab.
export const ADMIN_HINT_EVENT = "ff-admin-hint";

export type Command = "discover" | "refresh";
export type Outcome = "ok" | "partial" | "blocked" | "failed" | "empty";
export type PipelineKey = "clothes" | "deals";

export type AdminSession = { authenticated: boolean; username: string | null; csrfToken: string };

export type Run = {
  id: number | null;
  number: number | null;
  status: string;
  conclusion: string;
  event: string;
  startedAt: string | null;
  durationSeconds: number | null;
  url: string;
};

export type HealthSummary = Record<"shops" | "changed" | Outcome | "never", number>;

export type Pipeline = {
  key: PipelineKey;
  label: string;
  summary: string;
  workflowFile: string;
  workflowUrl: string;
  schedule: { time: string; command: Command }[];
  timezone: string;
  crawlMinutes: number;
  scheduledShops: number;
  shops: { key: string; name: string; scheduled: boolean }[];
  health: HealthSummary;
  runs: Run[];
  runsError: string | null;
  activeRun: Run | null;
  startRefusal: string | null;
};

export type Overview = {
  github: { configured: boolean; error: string | null; repo: string; ref: string; actionsUrl: string; tokenEnv: string; repoEnv: string; refEnv: string; tokenDocs: string };
  limits: { default: number; max: number };
  pipelines: Pipeline[];
  catalogue: { offers: number; deals: number; shops: number; shopsWithOffers: number; lastCheckAt: string | null };
  health: HealthSummary;
};

export type ShopCheck = {
  outcome: Outcome;
  command: Command;
  startedAt: string | null;
  finishedAt: string | null;
  recordsDiscovered: number;
  recordsSaved: number;
  statusCounts: Record<string, number>;
  stopReason: string;
  errorSummary: string;
  runUrl: string;
};

export type ShopRow = {
  key: string;
  name: string;
  pipeline: PipelineKey;
  type: string;
  configStatus: string;
  scheduled: boolean;
  crawlable: boolean;
  notes: string;
  offers: number;
  deals: number;
  changes: string[];
  failing: boolean;
  checks: number;
  idleAfter: number;
  latest: ShopCheck | null;
  previous: ShopCheck | null;
};

export type ShopsData = {
  shops: ShopRow[];
  summary: HealthSummary;
  pipelines: Record<string, string>;
  types: Record<string, string>;
  configStatuses: Record<string, string>;
};

// The two buttons on each pipeline, in the owner's words, and what the limit means for each.
export const COMMANDS: Record<Command, { label: string; short: string; limit: string }> = {
  discover: { label: "Find new products", short: "finds new products", limit: "products per shop" },
  refresh: { label: "Update prices", short: "updates known prices", limit: "offers in total" },
};

export const OUTCOMES: Record<Outcome | "never", { label: string; meaning: string }> = {
  ok: { label: "OK", meaning: "Offers saved, nothing went wrong" },
  partial: { label: "Partial", meaning: "Offers saved, but the shop stopped us part-way or some pages failed" },
  blocked: { label: "Blocked", meaning: "Nothing saved: the shop refused us (403, 429, a bot check or an opt-out)" },
  failed: { label: "Failed", meaning: "Nothing saved: the shop could not be read (server or network errors)" },
  empty: { label: "Empty", meaning: "The shop answered, but nothing was saved" },
  never: { label: "Never checked", meaning: "No run has checked this shop yet" },
};
export const OUTCOME_ORDER = ["ok", "partial", "blocked", "failed", "empty", "never"] as const;

// shop_health.changes markers, with a tone for their badge.
export const CHANGES: Record<string, { label: string; tone: Tone }> = {
  new: { label: "New", tone: "info" },
  recovered: { label: "Recovered", tone: "ok" },
  "started failing": { label: "Started failing", tone: "bad" },
  "now blocked": { label: "Now blocked", tone: "blocked" },
  "big drop": { label: "Big drop", tone: "warn" },
};

export type Tone = "ok" | "warn" | "blocked" | "bad" | "muted" | "info" | "active";

const object = (value: unknown): value is Record<string, unknown> => Boolean(value) && typeof value === "object" && !Array.isArray(value);

/** The session answer, or null when the body is not one. */
export function parseSession(value: unknown): AdminSession | null {
  if (!object(value) || typeof value.authenticated !== "boolean" || typeof value.csrfToken !== "string") return null;
  return { authenticated: value.authenticated, username: typeof value.username === "string" ? value.username : null, csrfToken: value.csrfToken };
}

/** The overview, or null when the body does not have its shape. */
export function parseOverview(value: unknown): Overview | null {
  if (!object(value) || !object(value.github) || !object(value.catalogue) || !object(value.limits) || !Array.isArray(value.pipelines)) return null;
  if (!value.pipelines.every((pipeline) => object(pipeline) && typeof pipeline.key === "string" && Array.isArray(pipeline.runs) && Array.isArray(pipeline.schedule) && Array.isArray(pipeline.shops))) return null;
  return value as unknown as Overview;
}

/** The shop rows, or null when the body does not have their shape. */
export function parseShops(value: unknown): ShopsData | null {
  if (!object(value) || !Array.isArray(value.shops) || !object(value.summary) || !object(value.types)) return null;
  if (!value.shops.every((row) => object(row) && typeof row.key === "string" && typeof row.name === "string" && Array.isArray(row.changes))) return null;
  return value as unknown as ShopsData;
}

/** True when the page's cookies hold the API's sign-in hint. */
export function hasAdminHint(cookies: string): boolean {
  return cookies.split(";").some((pair) => pair.trim() === `${ADMIN_HINT_COOKIE}=1`);
}

/**
 * The fetch arguments for one admin call: always this origin, with the session cookie; a POST
 * carries Django's CSRF token in X-CSRFToken and a JSON body.
 */
export function adminRequest(path: string, post?: { csrfToken: string; body?: unknown }): [string, RequestInit] {
  if (!/^\/[a-z0-9/_-]+$/.test(path)) throw new Error(`not an admin path: ${path}`);
  const init: RequestInit = { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } };
  if (post) {
    init.method = "POST";
    init.headers = { Accept: "application/json", "Content-Type": "application/json", "X-CSRFToken": post.csrfToken };
    init.body = JSON.stringify(post.body ?? {});
  }
  return [`${ADMIN_API}${path}`, init];
}

/** The limit as a number, or the reason it cannot be used. */
export function checkLimit(text: string, max: number): { limit: number } | { error: string } {
  const value = text.trim();
  if (!/^\d{1,6}$/.test(value) || Number(value) < 1 || Number(value) > max) return { error: `Enter a whole number from 1 to ${max.toLocaleString("en-GB")}.` };
  return { limit: Number(value) };
}

/** A run's badge: what it is doing or how it ended. */
export function runBadge(run: Pick<Run, "status" | "conclusion">): { label: string; tone: Tone } {
  if (run.status === "in_progress") return { label: "Running", tone: "active" };
  if (run.status !== "completed") return { label: run.status === "queued" ? "Queued" : "Waiting", tone: "active" };
  switch (run.conclusion) {
    case "success":
      return { label: "Succeeded", tone: "ok" };
    case "failure":
    case "timed_out":
    case "startup_failure":
      return { label: run.conclusion === "timed_out" ? "Timed out" : "Failed", tone: "bad" };
    case "cancelled":
      return { label: "Cancelled", tone: "muted" };
    case "skipped":
      return { label: "Skipped", tone: "muted" };
    default:
      return { label: run.conclusion ? run.conclusion.replace(/_/g, " ") : "Finished", tone: "muted" };
  }
}

/** What started a run, in plain words. */
export function runTrigger(event: string): string {
  if (event === "schedule") return "On schedule";
  if (event === "workflow_dispatch") return "Started by hand";
  return event ? event.replace(/_/g, " ") : "";
}

/** "40 s", "46 min", "1 h 5 min"; empty when unknown. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return "";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return rest ? `${Math.floor(minutes / 60)} h ${rest} min` : `${minutes / 60} h`;
}

const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

/** "in 3 hours", "12 minutes ago", "yesterday". */
export function relativeTime(target: Date, now: Date): string {
  const seconds = (target.getTime() - now.getTime()) / 1000;
  const size = Math.abs(seconds);
  if (size < 45) return seconds >= 0 ? "in under a minute" : "just now";
  if (size < 45 * 60) return relative.format(Math.round(seconds / 60), "minute");
  if (size < 22 * 3600) return relative.format(Math.round(seconds / 3600), "hour");
  return relative.format(Math.round(seconds / 86400), "day");
}

// --------------------------------------------------------------------------- schedule

const zoneParts = new Map<string, Intl.DateTimeFormat>();

function partsIn(instant: number, timeZone: string): Record<"year" | "month" | "day" | "hour" | "minute" | "second", number> {
  let format = zoneParts.get(timeZone);
  if (!format) {
    format = new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" });
    zoneParts.set(timeZone, format);
  }
  const parts = Object.fromEntries(format.formatToParts(new Date(instant)).map((part) => [part.type, Number(part.value)]));
  return { year: parts.year, month: parts.month, day: parts.day, hour: parts.hour, minute: parts.minute, second: parts.second };
}

/** The instant when the clocks in `timeZone` show this wall time. */
export function wallTimeIn(timeZone: string, year: number, month: number, day: number, hour: number, minute: number): Date {
  const asUtc = Date.UTC(year, month - 1, day, hour, minute);
  const offset = (instant: number) => {
    const wall = partsIn(instant, timeZone);
    return Date.UTC(wall.year, wall.month - 1, wall.day, wall.hour, wall.minute, wall.second) - (instant - (instant % 1000));
  };
  // The zone's offset at a first guess, then at the corrected instant (they differ only near a clock change).
  const first = asUtc - offset(asUtc);
  return new Date(asUtc - offset(first));
}

/** Each scheduled run's next start after `now`, soonest first. */
export function nextRuns(schedule: { time: string; command: Command }[], timeZone: string, now: Date): { at: Date; command: Command; time: string }[] {
  const today = partsIn(now.getTime(), timeZone);
  const runs = [];
  for (const entry of schedule) {
    const match = /^(\d{2}):(\d{2})$/.exec(entry.time);
    if (!match) continue;
    for (let ahead = 0; ahead < 3; ahead += 1) {
      const day = new Date(Date.UTC(today.year, today.month - 1, today.day + ahead));
      const at = wallTimeIn(timeZone, day.getUTCFullYear(), day.getUTCMonth() + 1, day.getUTCDate(), Number(match[1]), Number(match[2]));
      if (at.getTime() > now.getTime()) {
        runs.push({ at, command: entry.command, time: entry.time });
        break;
      }
    }
  }
  return runs.sort((a, b) => a.at.getTime() - b.at.getTime());
}

// --------------------------------------------------------------------------- shops

export type ShopFilters = { query: string; changed: boolean; failing: boolean; parked: boolean; pipeline: PipelineKey | ""; type: string };
export const NO_SHOP_FILTERS: ShopFilters = { query: "", changed: false, failing: false, parked: false, pipeline: "", type: "" };

/** The outcome a shop's row shows: its last check's, or "never". */
export function shopOutcome(row: Pick<ShopRow, "latest">): Outcome | "never" {
  return row.latest ? row.latest.outcome : "never";
}

/** Kept out of the scheduled runs by its config: blocked, parked (candidate) or feed only. */
export function isParked(row: Pick<ShopRow, "scheduled">): boolean {
  return !row.scheduled;
}

const fold = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

export function filterShops(rows: ShopRow[], filters: ShopFilters): ShopRow[] {
  const words = fold(filters.query).split(/\s+/).filter(Boolean);
  return rows.filter((row) => {
    if (filters.changed && row.changes.length === 0) return false;
    if (filters.failing && !row.failing) return false;
    if (filters.parked && !isParked(row)) return false;
    if (filters.pipeline && row.pipeline !== filters.pipeline) return false;
    if (filters.type && row.type !== filters.type) return false;
    const text = fold(`${row.name} ${row.key}`);
    return words.every((word) => text.includes(word));
  });
}

export function hasShopFilters(filters: ShopFilters): boolean {
  return Boolean(filters.query.trim() || filters.changed || filters.failing || filters.parked || filters.pipeline || filters.type);
}

/** Filters from the page address (?changed=1&failing=1&parked=1&pipeline=deals&type=mixed&q=…). */
export function shopFiltersFromUrl(search: string): ShopFilters {
  const params = new URLSearchParams(search);
  const pipeline = params.get("pipeline");
  const type = params.get("type") ?? "";
  return {
    query: (params.get("q") ?? "").slice(0, 80),
    changed: params.get("changed") === "1",
    failing: params.get("failing") === "1",
    parked: params.get("parked") === "1",
    pipeline: pipeline === "clothes" || pipeline === "deals" ? pipeline : "",
    type: /^[a-z]{1,20}$/.test(type) ? type : "",
  };
}

export function shopFiltersToUrl(filters: ShopFilters): string {
  const params = new URLSearchParams();
  if (filters.query.trim()) params.set("q", filters.query.trim());
  for (const flag of ["changed", "failing", "parked"] as const) if (filters[flag]) params.set(flag, "1");
  if (filters.pipeline) params.set("pipeline", filters.pipeline);
  if (filters.type) params.set("type", filters.type);
  return params.toString();
}
