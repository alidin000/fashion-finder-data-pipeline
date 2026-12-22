import { CHANGES, type Outcome, OUTCOMES, type Tone } from "../../../lib/admin";

const OUTCOME_TONES: Record<Outcome | "never", Tone | "never"> = { ok: "ok", partial: "warn", blocked: "blocked", failed: "bad", empty: "muted", never: "never" };
const number = new Intl.NumberFormat("hu-HU");

// A shop's last outcome, in words and colour; with `count`, how many shops have it.
export function Badge({ outcome, count }: { outcome: Outcome | "never"; count?: number }) {
  return (
    <span className={`admin-badge tone-${OUTCOME_TONES[outcome]} caption-3`} title={OUTCOMES[outcome].meaning}>
      {OUTCOMES[outcome].label}
      {count !== undefined && <span className="badge-count">{number.format(count)}</span>}
    </span>
  );
}

// One of shop_health's change markers ("now blocked", "big drop"…).
export function ChangeBadge({ change }: { change: string }) {
  const known = CHANGES[change];
  return <span className={`admin-badge tone-${known?.tone ?? "muted"} caption-3`}>{known?.label ?? change}</span>;
}
