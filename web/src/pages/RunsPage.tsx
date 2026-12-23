import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { api } from "../api";
import { StatusBadge } from "../components/StatusBadge";
import { errorMessage, formatTime } from "../format";
import type { RunPage, WorkflowInfo } from "../types";

const PAGE_SIZE = 25;
const STATUSES = ["queued", "running", "sleeping", "waiting", "succeeded", "dead_lettered", "cancelled"];
const ROLES = ["backend", "data", "frontend", "platform"];

interface Filters {
  status: string;
  workflow: string;
  stage: string;
  university: string;
  role: string;
  q: string;
}

function filtersFrom(params: URLSearchParams): Filters {
  return {
    status: params.get("status") ?? "",
    workflow: params.get("workflow") ?? "",
    stage: params.get("stage") ?? "",
    university: params.get("university") ?? "",
    role: params.get("role") ?? "",
    q: params.get("q") ?? "",
  };
}

function queryFrom(params: URLSearchParams): string {
  const out = new URLSearchParams();
  for (const key of ["status", "workflow", "stage", "university", "role", "q"]) {
    const value = params.get(key);
    if (value) {
      out.set(key, value);
    }
  }
  out.set("limit", String(PAGE_SIZE));
  out.set("offset", String(Number(params.get("offset") ?? 0) || 0));
  return out.toString();
}

export function RunsPage() {
  const [params, setParams] = useSearchParams();
  const query = queryFrom(params);
  const [draft, setDraft] = useState<Filters>(() => filtersFrom(params));
  const [data, setData] = useState<RunPage | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);

  useEffect(() => {
    api
      .get<{ workflows: WorkflowInfo[] }>("/api/workflows")
      .then((body) => setWorkflows(body.workflows))
      .catch(() => setWorkflows([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const page = await api.get<RunPage>(`/api/runs?${query}`);
        if (!cancelled) {
          setData(page);
          setError(null);
          setCheckedAt(new Date());
        }
      } catch (err) {
        if (!cancelled) {
          setError(errorMessage(err));
        }
      }
    }
    void load();
    const timer = window.setInterval(load, 5000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [query]);

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = new URLSearchParams();
    for (const [key, value] of Object.entries(draft)) {
      if (value.trim()) {
        next.set(key, value.trim());
      }
    }
    setParams(next);
  }

  const offset = Number(params.get("offset") ?? 0) || 0;
  const count = data?.count ?? 0;
  const first = count === 0 ? 0 : offset + 1;
  const last = Math.min(offset + PAGE_SIZE, count);

  function goToOffset(nextOffset: number) {
    const next = new URLSearchParams(params);
    next.set("offset", String(Math.max(0, nextOffset)));
    setParams(next);
  }

  return (
    <>
      <h1>Runs</h1>
      <form className="filters" onSubmit={apply} aria-label="Filter runs">
        <div className="field">
          <label htmlFor="f-status">Status</label>
          <select id="f-status" value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
            <option value="">Any status</option>
            {STATUSES.map((status) => (
              <option key={status} value={status}>
                {status.replace("_", " ")}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="f-workflow">Workflow</label>
          <select id="f-workflow" value={draft.workflow} onChange={(e) => setDraft({ ...draft, workflow: e.target.value })}>
            <option value="">Any workflow</option>
            {workflows.map((workflow) => (
              <option key={workflow.name} value={workflow.name}>
                {workflow.name}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="f-stage">Stage</label>
          <input id="f-stage" value={draft.stage} placeholder="for example review" onChange={(e) => setDraft({ ...draft, stage: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="f-university">University</label>
          <input id="f-university" value={draft.university} onChange={(e) => setDraft({ ...draft, university: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="f-role">Role</label>
          <select id="f-role" value={draft.role} onChange={(e) => setDraft({ ...draft, role: e.target.value })}>
            <option value="">Any role</option>
            {ROLES.map((role) => (
              <option key={role} value={role}>
                {role}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="f-q">Candidate or run ID</label>
          <input id="f-q" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
        </div>
        <div className="filter-actions">
          <button type="submit" className="button button-primary">
            Apply filters
          </button>
        </div>
      </form>

      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      <p className="muted" role="status">
        {data
          ? `Showing ${first}–${last} of ${count} runs.`
          : "Loading runs…"}
        {checkedAt && ` Updated ${formatTime(checkedAt.toISOString())}.`}
      </p>

      <div className="table-wrap" role="region" aria-label="Runs table" tabIndex={0}>
        <table>
          <caption className="visually-hidden">Runs, newest first</caption>
          <thead>
            <tr>
              <th scope="col">Run</th>
              <th scope="col">Workflow</th>
              <th scope="col">Status</th>
              <th scope="col">Current step</th>
              <th scope="col">Candidate</th>
              <th scope="col">University</th>
              <th scope="col">Role</th>
              <th scope="col">Created</th>
            </tr>
          </thead>
          <tbody>
            {data?.results.map((run) => (
              <tr key={run.id}>
                <th scope="row">
                  <Link to={`/runs/${run.id}`}>{run.id.slice(0, 8)}</Link>
                </th>
                <td>{run.workflow}</td>
                <td>
                  <StatusBadge status={run.status} />
                </td>
                <td>{run.current_step || "—"}</td>
                <td>{run.labels.candidate_ref ?? "—"}</td>
                <td>{run.labels.university ?? "—"}</td>
                <td>{run.labels.role ?? "—"}</td>
                <td>{formatTime(run.created_at)}</td>
              </tr>
            ))}
            {data && data.results.length === 0 && (
              <tr>
                <td colSpan={8}>No runs match these filters.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <nav className="pager" aria-label="Pages">
        <button type="button" className="button" disabled={offset === 0} onClick={() => goToOffset(offset - PAGE_SIZE)}>
          Previous page
        </button>
        <button type="button" className="button" disabled={offset + PAGE_SIZE >= count} onClick={() => goToOffset(offset + PAGE_SIZE)}>
          Next page
        </button>
      </nav>
    </>
  );
}
