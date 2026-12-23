export type RunStatus =
  | "queued"
  | "running"
  | "sleeping"
  | "waiting"
  | "succeeded"
  | "dead_lettered"
  | "cancelled";

export const ACTIVE_STATUSES: readonly RunStatus[] = ["queued", "running", "sleeping", "waiting"];

export interface RunSummary {
  id: string;
  workflow: string;
  workflow_version: number;
  status: RunStatus;
  current_step: string;
  outcome: string;
  labels: Record<string, string>;
  cancel_requested: boolean;
  last_error: string;
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
  idempotency_key: string;
}

export interface TaskRow {
  id: number;
  step: string;
  kind: string;
  status: string;
  attempts: number;
  max_attempts: number;
  fence: number;
  lease_owner: string;
  due_at: string | null;
  last_error: string;
  finished_at: string | null;
}

export interface AttemptRow {
  id: number;
  task_id: number;
  number: number;
  fence: number;
  worker_id: string;
  outcome: string;
  error: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
}

export interface OutboxRow {
  id: number;
  topic: string;
  dedupe_key: string;
  payload: Record<string, unknown>;
  created_at: string | null;
}

export interface SignalRow {
  id: number;
  name: string;
  payload: Record<string, unknown>;
  actor: string;
  received_at: string | null;
  consumed_at: string | null;
}

export interface RunDetail extends RunSummary {
  input: unknown;
  state: Record<string, unknown>;
  event_seq: number;
  tasks: TaskRow[];
  attempts: AttemptRow[];
  outbox: OutboxRow[];
  signals: SignalRow[];
}

export interface RunPage {
  count: number;
  limit: number;
  offset: number;
  results: RunSummary[];
}

export interface EventRow {
  seq: number;
  type: string;
  task_id: number | null;
  data: Record<string, unknown>;
  created_at: string | null;
}

export interface EventPage {
  events: EventRow[];
  next_after: number;
}

export interface Group {
  key: string;
  total: number;
  stages: Record<string, number>;
}

export interface Dashboard {
  workflow: string;
  total: number;
  stages: string[];
  by_university: Group[];
  by_role: Group[];
  by_stage: { stage: string; total: number }[];
}

export interface WorkflowInfo {
  name: string;
  version: number;
  description: string;
  start: string;
  input_type: string;
  signals: Record<string, string>;
  steps: { name: string; kind: string; input_type: string; output_type: string }[];
}

export type Role = "viewer" | "operator";

export interface SessionUser {
  username: string;
  role: Role;
}

export interface DemoViewer {
  username: string;
  password: string;
  role: "viewer";
}
