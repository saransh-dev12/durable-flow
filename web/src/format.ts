const dateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "medium",
});

const shortTime = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

const clockTime = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function parse(iso: string | null | undefined): Date | null {
  const parsed = iso ? new Date(iso) : null;
  return parsed && !Number.isNaN(parsed.getTime()) ? parsed : null;
}

/** Month, day, hour and minute, for table cells. */
export function formatShort(iso: string | null | undefined): string {
  const parsed = parse(iso);
  return parsed ? shortTime.format(parsed) : "—";
}

export function formatClock(date: Date): string {
  return clockTime.format(date);
}

/** A length of time between two instants, or null when either is missing. */
export function millisBetween(from: string | null | undefined, to: string | null | undefined): number | null {
  const start = parse(from);
  const end = parse(to);
  return start && end ? Math.max(0, end.getTime() - start.getTime()) : null;
}

export function formatSpan(ms: number): string {
  if (ms < 1000) {
    return `${Math.round(ms)} ms`;
  }
  if (ms < 60_000) {
    return `${(ms / 1000).toFixed(1)} s`;
  }
  const seconds = Math.round(ms / 1000);
  if (seconds < 3600) {
    return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
  }
  const minutes = Math.round(seconds / 60);
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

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

export type Tone = "ok" | "info" | "warn" | "bad" | "muted";

export const STATUS_TONES: Record<string, Tone> = {
  queued: "muted",
  running: "info",
  sleeping: "info",
  waiting: "warn",
  succeeded: "ok",
  dead_lettered: "bad",
  cancelled: "muted",
};

export const TASK_TONES: Record<string, Tone> = {
  ready: "muted",
  claimed: "info",
  waiting: "warn",
  succeeded: "ok",
  dead: "bad",
  cancelled: "muted",
};

export const OUTCOME_TONES: Record<string, Tone> = {
  running: "info",
  succeeded: "ok",
  failed: "warn",
  permanent_failure: "bad",
  lease_expired: "bad",
  cancelled: "muted",
};

const EVENT_TONES: Record<string, Tone> = {
  "step.succeeded": "ok",
  "run.succeeded": "ok",
  "signal.received": "ok",
  "step.failed": "bad",
  "lease.expired": "bad",
  "commit.rejected_stale": "bad",
  "run.dead_lettered": "bad",
  "step.retry_scheduled": "warn",
  "signal.awaited": "warn",
  "run.cancel_requested": "warn",
  "run.replayed": "info",
  "timer.fired": "info",
};

export function eventTone(type: string): Tone {
  return EVENT_TONES[type] ?? "muted";
}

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

const STAGE_TONES: Record<string, string> = {
  review: "info",
  approved: "ok",
  rejected: "bad",
  invalid: "warn",
  dead_lettered: "dead",
  cancelled: "muted",
};

/** Stages a run passes through on its own share one quieter colour. */
export function stageTone(stage: string): string {
  return STAGE_TONES[stage] ?? "progress";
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
