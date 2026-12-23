import { useEffect, useState, type FormEvent, type MouseEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { api } from "../api";
import { EmptyState, ErrorState, Skeleton } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { STATUS_LABELS, errorMessage, formatClock, formatShort, formatTime, stageLabel } from "../format";
import type { RunPage, RunSummary, WorkflowInfo } from "../types";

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

/** A table cell for a label that only some workflows set. Empty ones are dropped from the phone layout. */
function Label({ className, value }: { className: string; value: string | undefined }) {
  return (
    <td role="cell" className={value ? className : "is-empty"}>
      {value ?? "—"}
    </td>
  );
}

export function RunsPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const query = queryFrom(params);
  const applied = JSON.stringify(filtersFrom(params));
  const [draft, setDraft] = useState<Filters>(() => filtersFrom(params));
  const [loaded, setLoaded] = useState<{ query: string; page: RunPage } | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  // The controls follow the address, so Back, a dashboard link and "Clear" all show what is applied.
  useEffect(() => {
    setDraft(JSON.parse(applied) as Filters);
  }, [applied]);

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
          setLoaded({ query, page });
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
  }, [query, reloadKey]);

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

  const data = loaded?.page ?? null;
  const stale = loaded !== null && loaded.query !== query;
  const filtered = Object.values(filtersFrom(params)).some(Boolean);
  const offset = Number(params.get("offset") ?? 0) || 0;
  const count = data?.count ?? 0;
  const first = count === 0 ? 0 : offset + 1;
  const last = Math.min(offset + PAGE_SIZE, count);

  function goToOffset(nextOffset: number) {
    const next = new URLSearchParams(params);
    next.set("offset", String(Math.max(0, nextOffset)));
    setParams(next);
  }

  // The whole row opens the run. The link in the first cell stays the keyboard and new-tab route.
  function openRun(event: MouseEvent<HTMLTableRowElement>, run: RunSummary) {
    const onLink = (event.target as HTMLElement).closest("a");
    if (onLink || event.metaKey || event.ctrlKey || event.shiftKey || window.getSelection()?.toString()) {
      return;
    }
    navigate(`/runs/${run.id}`);
  }

  function select(key: keyof Filters, label: string, any: string, options: { value: string; label: string }[]) {
    return (
      <div className={`field filter-${key}`}>
        <label htmlFor={`f-${key}`} className="visually-hidden">
          {label}
        </label>
        <select id={`f-${key}`} value={draft[key]} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}>
          <option value="">{any}</option>
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
    );
  }

  function input(key: keyof Filters, label: string, placeholder: string) {
    return (
      <div className={`field filter-${key}`}>
        <label htmlFor={`f-${key}`} className="visually-hidden">
          {label}
        </label>
        <input
          id={`f-${key}`}
          value={draft[key]}
          placeholder={placeholder}
          onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
        />
      </div>
    );
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Runs</h1>
          <p className="page-sub">Every workflow execution, newest first. Open one to see each attempt, retry and recovery.</p>
        </div>
        {checkedAt && (
          <p className={error ? "live tone-bad" : "live tone-ok"}>
            {error ? "Not updating" : `Updated ${formatClock(checkedAt)}`}
          </p>
        )}
      </div>

      <form className="filters" onSubmit={apply} aria-label="Filter runs">
        {input("q", "Candidate or run ID", "Candidate or run ID")}
        {select("status", "Status", "Any status", STATUSES.map((value) => ({ value, label: STATUS_LABELS[value] ?? value })))}
        {select("workflow", "Workflow", "Any workflow", workflows.map((item) => ({ value: item.name, label: item.name })))}
        {input("stage", "Stage", "Stage, e.g. review")}
        {input("university", "University", "University")}
        {select("role", "Role", "Any role", ROLES.map((value) => ({ value, label: value })))}
        <div className="filter-actions">
          <button type="submit" className="button">
            Apply filters
          </button>
          {filtered && (
            <button type="button" className="button button-quiet" onClick={() => setParams(new URLSearchParams())}>
              Clear
            </button>
          )}
        </div>
      </form>

      {error && data && (
        <p className="banner tone-bad" role="alert">
          {error}
        </p>
      )}

      <section className="panel" aria-label="Results">
        {!data && !error && <Skeleton rows={10} label="Loading runs…" />}
        {!data && error && (
          <ErrorState title="Could not load runs" message={error} onRetry={() => setReloadKey((key) => key + 1)} />
        )}
        {data && data.results.length === 0 && (
          <EmptyState
            title={filtered ? "No runs match these filters." : "No runs yet."}
            action={
              filtered ? (
                <button type="button" className="button" onClick={() => setParams(new URLSearchParams())}>
                  Clear filters
                </button>
              ) : undefined
            }
          >
            {filtered ? "Try a wider status or stage, or clear the filters." : "Runs appear here as soon as one is started."}
          </EmptyState>
        )}
        {data && data.results.length > 0 && (
          <div className={stale ? "table-wrap is-stale" : "table-wrap"} role="region" aria-label="Runs table" tabIndex={0}>
            <table className="runs-table" role="table">
              <caption className="visually-hidden">Runs, newest first</caption>
              <thead role="rowgroup">
                <tr role="row">
                  {["Run", "Workflow", "Status", "Step", "Candidate", "University", "Role", "Created"].map((heading) => (
                    <th role="columnheader" scope="col" key={heading}>
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody role="rowgroup">
                {data.results.map((run) => (
                  <tr role="row" key={run.id} className="is-link" onClick={(event) => openRun(event, run)}>
                    <th role="rowheader" scope="row" className="c-run">
                      <Link to={`/runs/${run.id}`} className="mono">
                        {run.id.slice(0, 8)}
                      </Link>
                    </th>
                    <td role="cell" className="c-workflow">
                      {run.workflow}
                    </td>
                    <td role="cell" className="c-status">
                      <StatusBadge status={run.status} />
                    </td>
                    <td role="cell" className="c-step">
                      {run.current_step ? stageLabel(run.current_step) : "—"}
                      {run.outcome && run.outcome !== "completed" && <span className="muted"> · {run.outcome}</span>}
                    </td>
                    <Label className="c-candidate mono" value={run.labels.candidate_ref} />
                    <Label className="c-university" value={run.labels.university} />
                    <Label className="c-role" value={run.labels.role} />
                    <td role="cell" className="c-created">
                      <time dateTime={run.created_at ?? undefined} title={formatTime(run.created_at)}>
                        {formatShort(run.created_at)}
                      </time>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && data.count > 0 && (
          <div className="panel-foot">
            <p role="status">
              Showing {first}–{last} of {count} runs.
            </p>
            <nav className="pager" aria-label="Pages">
              <button type="button" className="button button-small" disabled={offset === 0} onClick={() => goToOffset(offset - PAGE_SIZE)}>
                Previous page
              </button>
              <button type="button" className="button button-small" disabled={offset + PAGE_SIZE >= count} onClick={() => goToOffset(offset + PAGE_SIZE)}>
                Next page
              </button>
            </nav>
          </div>
        )}
      </section>
    </>
  );
}
