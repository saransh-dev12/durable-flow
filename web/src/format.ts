const dateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "medium",
});

export function formatTime(iso: string | null | undefined): string {
  if (!iso) {
    return "not yet";
  }
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : dateTime.format(parsed);
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) {
    return "in progress";
  }
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export const STATUS_LABELS: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  sleeping: "Sleeping (timer)",
  waiting: "Waiting for input",
  succeeded: "Succeeded",
  dead_lettered: "Dead-lettered",
  cancelled: "Cancelled",
};

const EVENT_LABELS: Record<string, string> = {
  "run.created": "Run created",
  "step.scheduled": "Step scheduled",
  "attempt.started": "Attempt started",
  "step.succeeded": "Step succeeded",
  "step.failed": "Step failed",
  "step.retry_scheduled": "Retry scheduled",
  "lease.expired": "Lease expired; work reclaimed",
  "commit.rejected_stale": "Stale commit rejected",
  "run.dead_lettered": "Dead-lettered",
  "run.replayed": "Replayed",
  "timer.fired": "Timer fired",
  "signal.awaited": "Waiting for signal",
  "signal.buffered": "Signal buffered",
  "signal.received": "Signal received",
  "outbox.recorded": "Outbox message recorded",
  "run.cancel_requested": "Cancel requested",
  "run.cancelled": "Cancelled",
  "run.succeeded": "Succeeded",
};

export function eventLabel(type: string): string {
  return EVENT_LABELS[type] ?? type;
}

const STAGE_LABELS: Record<string, string> = {
  validate: "Validation",
  score: "Scoring",
  review: "Awaiting review",
  decide: "Decision",
  record_invalid: "Recording invalid",
  notify: "Notification",
  approved: "Approved",
  rejected: "Rejected",
  invalid: "Invalid",
  dead_lettered: "Dead-lettered",
  cancelled: "Cancelled",
};

export function stageLabel(stage: string): string {
  return STAGE_LABELS[stage] ?? stage;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong. Try again.";
}

/** A random idempotency key. Uses the Web Crypto API, which every modern browser provides. */
export function newIdempotencyKey(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
