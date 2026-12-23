"use client";

import Link from "next/link";
import { useEffect, useEffectEvent, useId, useRef, useState } from "react";
import { checkLimit, type Command, COMMANDS, formatDuration, type HealthSummary, nextRuns, OUTCOME_ORDER, type Overview, parseOverview, type Pipeline, relativeTime, type Run, runBadge, runTrigger } from "../../../lib/admin";
import { ADMIN_SECTION } from "../../../lib/sections";
import { Icon } from "../../_components/icons";
import { type CallResult, useAdmin } from "./admin-shell";
import { Badge } from "./badge";

const number = new Intl.NumberFormat("hu-HU");
const when = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Budapest" });
const clock = new Intl.DateTimeFormat("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Budapest" });
// While a run is going, the page looks again this often; GitHub allows a token 5,000 calls an hour.
const POLL_MS = 30_000;
// After a start, the buttons stay off until GitHub lists the new run, or this long at most.
const JUST_STARTED_MS = 90_000;

type Started = { started: true; message: string; run: { id: number | null; url: string } };
const parseStarted = (value: unknown): Started | null => (value && typeof value === "object" && (value as Started).started === true && typeof (value as Started).message === "string" ? (value as Started) : null);

export function PipelinesView() {
  const { call } = useAdmin();
  const [overview, setOverview] = useState<Overview | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [now, setNow] = useState<Date | null>(null);
  const [reloading, setReloading] = useState(false);
  const loading = useRef(false);

  // Shows what the API answered.
  function show(result: CallResult<Overview>) {
    loading.current = false;
    setReloading(false);
    if (result.ok) {
      setOverview(result.data);
      setStatus("ready");
      setError("");
      setLoadedAt(new Date());
      setNow(new Date());
    } else if (result.status !== 401) {
      setError(result.detail);
      setStatus("error");
    }
  }

  async function load() {
    if (loading.current) return;
    loading.current = true;
    show(await call("/overview", parseOverview));
  }

  // A press of Reload or Try again: shows that it is working.
  function reload() {
    setReloading(true);
    setStatus((current) => (current === "ready" ? "ready" : "loading"));
    void load();
  }

  const firstLoad = useEffectEvent(() => {
    loading.current = true;
    void call("/overview", parseOverview).then(show);
  });
  useEffect(() => {
    firstLoad();
    // Relative times ("in 3 hours") move on while the page is open.
    const timer = setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(timer);
  }, []);

  const active = Boolean(overview?.pipelines.some((pipeline) => pipeline.activeRun));
  const poll = useEffectEvent(() => {
    if (document.visibilityState === "visible") void load();
  });
  useEffect(() => {
    if (!active || !overview?.github.configured) return;
    const timer = setInterval(() => poll(), POLL_MS);
    return () => clearInterval(timer);
  }, [active, overview?.github.configured]);

  // GitHub lists a started run within seconds; look twice so the card shows it.
  function afterStart() {
    for (const delay of [4_000, 15_000]) setTimeout(() => void load(), delay);
  }

  if (status === "loading" && !overview) {
    return (
      <div className="admin-section" aria-busy="true">
        <p className="loading-note body-6">Loading the pipelines and their last runs from GitHub…</p>
        <div className="pipeline-grid" aria-hidden="true">{[0, 1].map((key) => <div className="pipeline-card skeleton" key={key}><span className="skeleton-line" /><span className="skeleton-line" /><span className="skeleton-line" /></div>)}</div>
      </div>
    );
  }
  if (!overview) {
    return (
      <div className="empty-state error-state" role="alert">
        <span className="empty-icon" aria-hidden="true"><Icon name="warning-circle" size={24} /></span>
        <h2 className="heading-6">The pipelines did not load</h2>
        <p className="body-6">{error}</p>
        <button className="btn btn-secondary button-md" type="button" onClick={reload}>Try again</button>
      </div>
    );
  }

  const { catalogue, github, health } = overview;
  return (
    <>
      <section className="admin-section" aria-labelledby="catalogue-title">
        <div className="admin-section-head">
          <h2 id="catalogue-title" className="heading-6">The catalogue now</h2>
          <p className="admin-refresh caption-2">
            {loadedAt && <span>Updated <time dateTime={loadedAt.toISOString()}>{clock.format(loadedAt)}</time>{active && " · looks again every 30 s while a run is going"}</span>}
            <button className="text-button caption-1" type="button" onClick={reload} aria-busy={reloading || undefined}>{reloading ? "Reloading…" : "Reload"}</button>
          </p>
        </div>
        {status === "error" && <p className="admin-error body-6" role="alert"><Icon name="warning-circle" size={18} />Could not reload: {error}</p>}
        <dl className="admin-stats">
          <div><dt className="caption-3">Offers</dt><dd className="heading-5">{number.format(catalogue.offers)}</dd><dd className="caption-2">priced and in stock</dd></div>
          <div><dt className="caption-3">Deals</dt><dd className="heading-5">{number.format(catalogue.deals)}</dd><dd className="caption-2">with the shop&apos;s old price</dd></div>
          <div><dt className="caption-3">Shops with offers</dt><dd className="heading-5">{number.format(catalogue.shopsWithOffers)}<span className="admin-stat-of body-5"> of {number.format(catalogue.shops)}</span></dd><dd className="caption-2">configured shops</dd></div>
          <div><dt className="caption-3">Last shop check</dt><dd className="heading-5">{catalogue.lastCheckAt && now ? relativeTime(new Date(catalogue.lastCheckAt), now) : "None yet"}</dd><dd className="caption-2">{catalogue.lastCheckAt ? when.format(new Date(catalogue.lastCheckAt)) : "No run has reported yet"}</dd></div>
        </dl>
        <HealthStrip health={health} />
      </section>

      <GitHubBox github={github} />

      <section className="admin-section" aria-labelledby="pipelines-title">
        <div className="admin-section-head">
          <h2 id="pipelines-title" className="heading-6">Pipelines</h2>
          <a className="clothing-link caption-1" href={github.actionsUrl} target="_blank" rel="noopener noreferrer">All runs on GitHub<Icon name="arrow-up-right" size={14} /></a>
        </div>
        <div className="pipeline-grid">
          {overview.pipelines.map((pipeline) => <PipelineCard key={pipeline.key} pipeline={pipeline} limits={overview.limits} now={now} onStarted={afterStart} />)}
        </div>
      </section>

      <HowItWorks pipelines={overview.pipelines} />
    </>
  );
}

// Counts of each shop's last outcome, with links to the shops that need a look.
function HealthStrip({ health, pipeline }: { health: HealthSummary; pipeline?: string }) {
  const scope = pipeline ? `pipeline=${pipeline}&` : "";
  const failing = health.blocked + health.failed;
  return (
    <div className="health-strip">
      <ul className="health-counts" aria-label="Shops by their last check">
        {OUTCOME_ORDER.map((outcome) => <li key={outcome}><Badge outcome={outcome} count={health[outcome]} /></li>)}
      </ul>
      <p className="health-links caption-1">
        <Link href={`${ADMIN_SECTION.shopsHref}?${scope}changed=1`}>{number.format(health.changed)} changed</Link>
        <Link href={`${ADMIN_SECTION.shopsHref}?${scope}failing=1`}>{number.format(failing)} failing or blocked</Link>
      </p>
    </div>
  );
}

function GitHubBox({ github }: { github: Overview["github"] }) {
  if (github.configured && !github.error) {
    return (
      <p className="github-line body-6">
        <Icon name="info" size={18} />
        <span>Runs start on GitHub in <a href={`https://github.com/${github.repo}`} target="_blank" rel="noopener noreferrer">{github.repo}</a>, branch <code>{github.ref}</code>.</span>
      </p>
    );
  }
  return (
    <section className="demo-banner github-setup" aria-labelledby="github-setup-title">
      <Icon name="warning" size={20} />
      <div>
        <h2 id="github-setup-title" className="body-4">{github.error ? "GitHub settings on the API are invalid" : "GitHub is not connected, so the start buttons are off"}</h2>
        {github.error && <p className="body-6">{github.error}</p>}
        <p className="body-6">The run lists below are read without a token. To start runs from here:</p>
        <ol className="body-6">
          <li>On GitHub open Settings, Developer settings, Personal access tokens, <strong>Fine-grained tokens</strong>, Generate new token (<a href={github.tokenDocs} target="_blank" rel="noopener noreferrer">GitHub&apos;s guide</a>).</li>
          <li>Repository access: <strong>Only select repositories</strong>, then <code>{github.repo}</code> only.</li>
          <li>Repository permissions: <strong>Actions: Read and write</strong>. Leave everything else at &quot;No access&quot;, and pick an expiry date.</li>
          <li>In the Render dashboard open the API service, Environment, and add <code>{github.tokenEnv}</code> with the token. Saving restarts the API.</li>
        </ol>
      </div>
    </section>
  );
}

function PipelineCard({ pipeline, limits, now, onStarted }: { pipeline: Pipeline; limits: Overview["limits"]; now: Date | null; onStarted: () => void }) {
  const { call } = useAdmin();
  const id = useId();
  const [source, setSource] = useState("");
  const [limitText, setLimitText] = useState(String(limits.default));
  const [limitError, setLimitError] = useState("");
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [confirming, setConfirming] = useState<Command | null>(null);
  const [starting, setStarting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string; url?: string } | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const confirmButton = useRef<HTMLButtonElement | null>(null);
  const limitInput = useRef<HTMLInputElement | null>(null);
  const buttons = useRef<HTMLDivElement | null>(null);
  const returnFocus = useRef<Command | null>(null);

  const scheduled = pipeline.shops.filter((shop) => shop.scheduled);
  const byHand = pipeline.shops.filter((shop) => !shop.scheduled);
  const shopName = source ? pipeline.shops.find((shop) => shop.key === source)?.name ?? source : "";
  const waitingForRun = startedAt !== null && !pipeline.activeRun && now !== null && now.getTime() - startedAt < JUST_STARTED_MS;
  const refusal = pipeline.startRefusal ?? (waitingForRun ? "Just started: the buttons come back once GitHub lists the run, within a minute or two." : null);
  const upcoming = now ? nextRuns(pipeline.schedule, pipeline.timezone, now) : [];

  useEffect(() => {
    if (confirming) {
      confirmButton.current?.focus();
    } else if (returnFocus.current) {
      buttons.current?.querySelector<HTMLButtonElement>(`button[data-command="${returnFocus.current}"]`)?.focus();
      returnFocus.current = null;
    }
  }, [confirming]);

  function ask(command: Command) {
    const checked = checkLimit(limitText, limits.max);
    if ("error" in checked) {
      setLimitError(checked.error);
      setOptionsOpen(true);
      requestAnimationFrame(() => limitInput.current?.focus());
      return;
    }
    setLimitError("");
    setResult(null);
    setConfirming(command);
  }

  /** Close the confirm step and give focus back to the button that opened it. */
  function cancel() {
    returnFocus.current = confirming;
    setConfirming(null);
  }

  async function start() {
    if (!confirming || starting) return;
    const checked = checkLimit(limitText, limits.max);
    if ("error" in checked) return;
    setStarting(true);
    const answer = await call(`/pipelines/${pipeline.key}/start`, parseStarted, { body: { command: confirming, limit: checked.limit, source } });
    setStarting(false);
    setConfirming(null);
    if (answer.ok) {
      setResult({ ok: true, text: `${COMMANDS[confirming].label} started on GitHub${shopName ? ` for ${shopName}` : ""}. The run shows below within a minute.`, url: answer.data.run.url || undefined });
      setStartedAt(Date.now());
      onStarted();
    } else if (answer.status !== 401) {
      setResult({ ok: false, text: answer.detail });
    }
    requestAnimationFrame(() => buttons.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus());
  }

  const scope = source ? <>only <strong>{shopName}</strong></> : <>every {pipeline.key === "clothes" ? "clothing shop" : "shop"} on the schedule ({scheduled.length})</>;
  return (
    <article className="pipeline-card" aria-labelledby={`${id}-title`}>
      <header className="pipeline-head">
        <h3 id={`${id}-title`} className="heading-6">{pipeline.label}</h3>
        <RunState run={pipeline.activeRun} />
      </header>
      <p className="pipeline-summary body-6">{pipeline.summary}</p>

      <dl className="pipeline-facts">
        <div>
          <dt className="caption-3">Next runs</dt>
          <dd>
            <ul className="next-runs">
              {upcoming.map((run) => <li key={run.time} className="body-6"><span className="next-what body-5">{COMMANDS[run.command].label}</span><time dateTime={run.at.toISOString()}>{clock.format(run.at)}</time>{now && <span className="next-in caption-2">{relativeTime(run.at, now)}</span>}</li>)}
            </ul>
            <p className="caption-2 fact-note">Daily at {pipeline.schedule.map((entry) => entry.time).join(" and ")}, Budapest time. GitHub often starts scheduled runs late, sometimes by hours.</p>
          </dd>
        </div>
        <div>
          <dt className="caption-3">Shops</dt>
          <dd>
            <details className="shop-names">
              <summary className="body-6"><strong>{scheduled.length}</strong> on the schedule{byHand.length > 0 && <>, {byHand.length} more by hand only</>}</summary>
              <p className="caption-2">{scheduled.map((shop) => shop.name).join(", ")}</p>
              {byHand.length > 0 && <p className="caption-2"><strong>By hand only</strong> (parked or blocked in the config): {byHand.map((shop) => shop.name).join(", ")}</p>}
            </details>
          </dd>
        </div>
        <div>
          <dt className="caption-3">Last checks</dt>
          <dd><HealthStrip health={pipeline.health} pipeline={pipeline.key} /></dd>
        </div>
      </dl>

      <div className="pipeline-actions" role="group" aria-labelledby={`${id}-actions`}>
        <h4 id={`${id}-actions`} className="visually-hidden">Start {pipeline.label}</h4>
        {confirming ? (
          <div className="start-confirm" role="group" aria-label="Confirm the start" onKeyDown={(event) => { if (event.key === "Escape" && !starting) cancel(); }}>
            <p className="body-6"><strong>{COMMANDS[confirming].label}</strong> in {scope}, up to {number.format(Number(limitText))} {COMMANDS[confirming].limit}? A run can take up to three hours on GitHub.</p>
            <div className="start-buttons">
              <button ref={confirmButton} className="btn btn-primary btn-lg button-md" type="button" onClick={() => void start()} aria-busy={starting || undefined}>{starting ? "Starting…" : "Start on GitHub"}</button>
              <button className="btn btn-secondary btn-lg button-md" type="button" onClick={cancel} disabled={starting}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="start-buttons" ref={buttons}>
            <button className="btn btn-primary btn-lg button-md" type="button" data-command="discover" disabled={Boolean(refusal)} aria-describedby={refusal ? `${id}-refusal` : undefined} onClick={() => ask("discover")}>{COMMANDS.discover.label}</button>
            <button className="btn btn-secondary btn-lg button-md" type="button" data-command="refresh" disabled={Boolean(refusal)} aria-describedby={refusal ? `${id}-refusal` : undefined} onClick={() => ask("refresh")}>{COMMANDS.refresh.label}</button>
          </div>
        )}
        {refusal && !confirming && <p className="action-note body-6" id={`${id}-refusal`}><Icon name="warning-circle" size={18} />{refusal}</p>}
        {result && <p className={result.ok ? "action-result body-6" : "admin-error body-6"} role={result.ok ? "status" : "alert"}>{!result.ok && <Icon name="warning-circle" size={18} />}<span>{result.text}{result.url && <> <a href={result.url} target="_blank" rel="noopener noreferrer">Open the run<Icon name="arrow-up-right" size={14} /></a></>}</span></p>}
        <details className="start-options" open={optionsOpen} onToggle={(event) => setOptionsOpen(event.currentTarget.open)}>
          <summary className="body-5">Options: {source ? shopName : "every shop"}, limit {limitText || "?"}</summary>
          <div className="start-fields">
            <label className="admin-field">
              <span className="body-5">Shop</span>
              <select className="field body-6" value={source} onChange={(event) => setSource(event.target.value)}>
                <option value="">Every shop on the schedule ({scheduled.length})</option>
                <optgroup label="On the schedule">{scheduled.map((shop) => <option key={shop.key} value={shop.key}>{shop.name}</option>)}</optgroup>
                {byHand.length > 0 && <optgroup label="By hand only (parked or blocked)">{byHand.map((shop) => <option key={shop.key} value={shop.key}>{shop.name}</option>)}</optgroup>}
              </select>
            </label>
            <label className="admin-field">
              <span className="body-5">Limit</span>
              <input ref={limitInput} className="field body-6" inputMode="numeric" value={limitText} onChange={(event) => { setLimitText(event.target.value); setLimitError(""); }} onBlur={() => { const checked = checkLimit(limitText, limits.max); setLimitError("error" in checked ? checked.error : ""); }} aria-invalid={Boolean(limitError) || undefined} aria-describedby={`${id}-limit-hint${limitError ? ` ${id}-limit-error` : ""}`} />
            </label>
          </div>
          <p className="caption-2" id={`${id}-limit-hint`}>Find new products: up to this many products per shop. Update prices: up to this many offers in total. Default {limits.default}.</p>
          {limitError && <p className="price-error caption-5" id={`${id}-limit-error`}>{limitError}</p>}
        </details>
      </div>

      <div className="pipeline-runs">
        <h4 className="title-4">Last runs</h4>
        {pipeline.runsError ? <p className="admin-error body-6"><Icon name="warning-circle" size={18} />{pipeline.runsError}</p>
          : pipeline.runs.length === 0 ? <p className="caption-2">No runs yet.</p>
          : <ol className="run-list">{pipeline.runs.map((run) => <RunRow key={run.id ?? run.number} run={run} now={now} />)}</ol>}
        {pipeline.workflowUrl && <a className="clothing-link caption-1" href={pipeline.workflowUrl} target="_blank" rel="noopener noreferrer">Every {pipeline.label} run on GitHub<Icon name="arrow-up-right" size={14} /></a>}
      </div>
    </article>
  );
}

function RunState({ run }: { run: Run | null }) {
  if (!run) return <span className="admin-badge tone-muted caption-3">Idle</span>;
  return <span className="admin-badge tone-active caption-3"><span className="recheck-dot" aria-hidden="true" />{runBadge(run).label} #{run.number}</span>;
}

function RunRow({ run, now }: { run: Run; now: Date | null }) {
  const badge = runBadge(run);
  const started = run.startedAt ? new Date(run.startedAt) : null;
  const length = run.durationSeconds !== null ? formatDuration(run.durationSeconds) : started && now && run.status === "in_progress" ? `running for ${formatDuration((now.getTime() - started.getTime()) / 1000)}` : "";
  return (
    <li className="run-row">
      <span className={`admin-badge tone-${badge.tone} caption-3`}>{badge.label}</span>
      <span className="run-main body-5">{run.url ? <a href={run.url} target="_blank" rel="noopener noreferrer">Run #{run.number}<span className="visually-hidden">, opens on GitHub</span></a> : `Run #${run.number}`}<span className="run-trigger caption-2">{runTrigger(run.event)}</span></span>
      <span className="run-meta caption-2">{started && <time dateTime={run.startedAt!} title={when.format(started)}>{now ? relativeTime(started, now) : when.format(started)}</time>}{length && <span>{length}</span>}</span>
    </li>
  );
}

// The path a run takes, in four steps, and the loop that brings the catalogue back after a sleep.
function HowItWorks({ pipelines }: { pipelines: Pipeline[] }) {
  const minutes = Math.max(0, ...pipelines.map((pipeline) => pipeline.crawlMinutes));
  const steps = [
    { title: "Start", text: "On the schedule, twice a day, or now with the buttons above. GitHub Actions runs it and first wakes the free API." },
    { title: "Crawl the shops", text: `It reads product pages of all its shops at once, about one a second from each, for up to ${minutes} minutes. New products in the morning, every known price at night.` },
    { title: "Send to the API", text: "Offers, prices and one check per shop go to the API, which saves them in the catalogue the site searches. At night this happens while the crawl runs." },
    { title: "Save a snapshot", text: "The whole catalogue is saved as a release file on GitHub. Clothes also builds the photo index first." },
  ];
  return (
    <section className="admin-section how-it-works" aria-labelledby="how-title">
      <div className="admin-section-head">
        <h2 id="how-title" className="heading-6">How it works</h2>
      </div>
      <ol className="flow">
        {steps.map((step, index) => (
          <li className="flow-step" key={step.title}>
            <span className="flow-number caption-3" aria-hidden="true">{index + 1}</span>
            <h3 className="title-4">{step.title}</h3>
            <p className="caption-2">{step.text}</p>
            {index < steps.length - 1 && <span className="flow-arrow" aria-hidden="true"><Icon name="arrow-right" size={18} /></span>}
          </li>
        ))}
      </ol>
      <div className="flow-loop">
        <Icon name="arrow-left" size={18} />
        <p className="body-6"><strong>When the free API wakes up.</strong> It sleeps after 15 minutes without visitors and forgets its data. When it starts again it restores the latest snapshot (step 4) before it answers, so shoppers find the catalogue again. Sign-ins do not survive this: sign in again.</p>
      </div>
      <p className="caption-2 flow-note">The two pipelines share one queue: only one runs at a time, so a second start waits, and a waiting run is replaced by a newer one.</p>
    </section>
  );
}
