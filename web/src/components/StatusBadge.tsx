import { STATUS_LABELS, STATUS_TONES, type Tone } from "../format";

/** A small dot and a word. The word carries the meaning, so colour is never the only signal. */
export function Status({ tone, children }: { tone: Tone; children: string }) {
  return <span className={`status tone-${tone}`}>{children}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  return <Status tone={STATUS_TONES[status] ?? "muted"}>{STATUS_LABELS[status] ?? status}</Status>;
}
