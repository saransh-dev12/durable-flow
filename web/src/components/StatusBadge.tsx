import { STATUS_LABELS } from "../format";

/** Status is always shown as text, so colour is never the only signal. */
export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge badge-${status}`}>{STATUS_LABELS[status] ?? status}</span>;
}
