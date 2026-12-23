import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import { api } from "../api";
import { RunLanes } from "../components/RunLanes";
import { ErrorState, Skeleton } from "../components/States";
import { Status, StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import { ACTIVE_STATUSES, type EventPage, type EventRow, type RunDetail } from "../types";
import {
  OUTCOME_TONES,
  errorMessage,
  eventLabel,
  eventTone,
  formatClock,
  formatDuration,
  formatShort,
  formatSpan,
  formatTime,
  millisBetween,
} from "../format";

const POLL_MS = 2000;
const EVENT_PAGE = 500;
const DETAIL_KEYS = [
  "step",
  "fence",
  "attempt",
  "worker",
  "reason",
  "error",
  "signal",
  "actor",
  "topic",
  "outcome",
  "permanent",
  "seconds",
  "delay_seconds",
  "buffered",
  "offered_fence",
  "current_fence",
];

function eventDetails(event: EventRow): { key: string; value: string }[] {
  return DETAIL_KEYS.flatMap((key) => {
    const value = event.data[key];
    if (value === undefined || value === null || value === "") {
      return [];
    }
    return [{ key: key.replace(/_/g, " "), value: String(value) }];
  });
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

// Adds events the page has not shown yet. Events are unique by sequence number.
function mergeEvents(previous: EventRow[], incoming: EventRow[]): EventRow[] {
  const seen = new Set(previous.map((event) => event.seq));
  const fresh = incoming.filter((event) => !seen.has(event.seq));
  return fresh.length === 0 ? previous : [...previous, ...fresh];
}

export function RunDetailPage() {
  const { runId = "" } = useParams();
  const { user } = useSession();
  const operator = user?.role === "operator";

  const [run, setRun] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<EventRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pollKey, setPollKey] = useState(0);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [decision, setDecision] = useState<"approve" | "reject">("approve");
  const [note, setNote] = useState("");
  // Sequence number of the newest event on screen. It only moves after a poll has been applied,
  // so an abandoned poll (StrictMode, a fast re-render or a failed read) cannot skip events.
  const lastSeq = useRef(0);

  useEffect(() => {
    lastSeq.current = 0;
    setRun(null);
    setEvents([]);
    setError(null);
  }, [runId]);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    // Reads every event after the newest one on screen, one page at a time.
    async function readNewEvents(): Promise<EventRow[]> {
      const collected: EventRow[] = [];
      let after = lastSeq.current;
      for (;;) {
        const page = await api.get<EventPage>(`/api/runs/${runId}/events?after=${after}&limit=${EVENT_PAGE}`);
        collected.push(...page.events);
        after = page.next_after;
        if (page.events.length < EVENT_PAGE) {
          return collected;
        }
      }
    }

    async function poll() {
      try {
        // The run is read before its events. Any event committed before the run reached a final
        // status is then visible to the event read, so polling can stop without missing one.
        const detail = await api.get<RunDetail>(`/api/runs/${runId}`);
        const fresh = await readNewEvents();
        if (cancelled) {
          return;
        }
        setRun(detail);
        setEvents((previous) => mergeEvents(previous, fresh));
        const newest = fresh[fresh.length - 1];
        if (newest) {
          lastSeq.current = newest.seq;
        }
        setCheckedAt(new Date());
        setError(null);
        if (ACTIVE_STATUSES.includes(detail.status)) {
          timer = window.setTimeout(poll, POLL_MS);
        }
      } catch (err) {
        if (!cancelled) {
          setError(errorMessage(err));
          timer = window.setTimeout(poll, POLL_MS * 3);
        }
      }
    }

    void poll();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [runId, pollKey]);

  async function act(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      setPollKey((key) => key + 1);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function sendDecision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void act(
      () => api.post(`/api/runs/${runId}/signals/review`, { decision, note }),
      decision === "approve" ? "Approval sent." : "Rejection sent.",
    );
  }

  const crumbs = (
    <nav className="crumbs" aria-label="Breadcrumb">
      <Link to="/">Runs</Link>
      <span aria-hidden="true">/</span>
      <span className="mono">{runId.slice(0, 8)}</span>
    </nav>
  );

  if (!run) {
    return (
      <>
        {crumbs}
        <section className="sheet">
          {error ? (
            <ErrorState
              title="Could not load this run"
              message={error}
              onRetry={() => {
                setError(null);
                setPollKey((key) => key + 1);
              }}
            />
          ) : (
            <Skeleton rows={10} label="Loading run…" />
          )}
        </section>
      </>
    );
  }

  const awaitingReview = run.status === "waiting" && run.current_step === "review";
  const active = ACTIVE_STATUSES.includes(run.status);
  const startedAt = events[0]?.created_at ?? run.created_at;
  const duration = millisBetween(run.created_at, run.completed_at);
  const actionable = operator && (active || run.status === "dead_lettered");

  return (
    <>
      {crumbs}
      <div className="page-head">
        <div className="title-row">
          <h1>
            {run.workflow} <span className="mono muted">{run.id.slice(0, 8)}</span>
          </h1>
          <StatusBadge status={run.status} />
        </div>
        <p className={active ? "live tone-info" : "live tone-muted"} role="status">
          {active ? "Live, every 2 s" : "Final state"}
          {checkedAt && <span className="visually-hidden"> Last checked {formatClock(checkedAt)}.</span>}
        </p>
      </div>

      <dl className="facts">
        {run.current_step && <Fact label="Step">{run.current_step}</Fact>}
        {run.outcome && <Fact label="Outcome">{run.outcome}</Fact>}
        <Fact label="Created">{formatShort(run.created_at)}</Fact>
        {duration !== null && <Fact label="Took">{formatSpan(duration)}</Fact>}
        {Object.entries(run.labels).map(([key, value]) => (
          <Fact key={key} label={key.replace(/_/g, " ")}>
            {value}
          </Fact>
        ))}
        <Fact label="Started by">{run.created_by || "—"}</Fact>
        <Fact label="Run ID">
          <span className="mono id">{run.id}</span>
        </Fact>
        {run.cancel_requested && <Fact label="Cancel requested">yes</Fact>}
      </dl>

      {error && (
        <p className="banner tone-bad" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="banner tone-ok" role="status">
          {notice}
        </p>
      )}
      {run.last_error && (run.status === "dead_lettered" || run.status === "cancelled") && (
        <p className="banner tone-bad">
          <strong>Last error</strong> <span className="mono">{run.last_error}</span>
        </p>
      )}

      <section className="sheet" aria-labelledby="lanes-heading">
        <div className="sheet-head">
          <h2 id="lanes-heading">Execution</h2>
          <span className="muted">one lane per worker</span>
        </div>
        <RunLanes tasks={run.tasks} attempts={run.attempts} events={events} />
      </section>

      {actionable && (
        <section className="sheet" aria-labelledby="actions-heading">
          <div className="sheet-head">
            <h2 id="actions-heading">Actions</h2>
            {awaitingReview && <span className="status tone-warn">Waiting for a reviewer decision</span>}
          </div>
          <div className="actions">
            {awaitingReview && (
              <form className="review" onSubmit={sendDecision}>
                <fieldset className="choice">
                  <legend>Reviewer decision</legend>
                  <label>
                    <input type="radio" name="decision" value="approve" checked={decision === "approve"} onChange={() => setDecision("approve")} />
                    Approve
                  </label>
                  <label>
                    <input type="radio" name="decision" value="reject" checked={decision === "reject"} onChange={() => setDecision("reject")} />
                    Reject
                  </label>
                </fieldset>
                <div className="field">
                  <label htmlFor="note">Note (optional)</label>
                  <textarea id="note" maxLength={500} rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
                </div>
                <button type="submit" className="button button-primary" disabled={busy}>
                  Send decision
                </button>
              </form>
            )}

            {run.status === "dead_lettered" && (
              <div className="inline-actions">
                <button
                  type="button"
                  className="button button-primary"
                  disabled={busy}
                  onClick={() => act(() => api.post(`/api/runs/${runId}/replay`), "Run queued for replay.")}
                >
                  Replay run
                </button>
                <span className="muted">Gives the failed step a fresh retry budget.</span>
              </div>
            )}

            {active && (
              <div className="inline-actions">
                {!confirmCancel ? (
                  <button type="button" className="button" onClick={() => setConfirmCancel(true)}>
                    Cancel run
                  </button>
                ) : (
                  <>
                    <span role="alert">Cancel this run? A running step is asked to stop.</span>
                    <button
                      type="button"
                      className="button button-danger"
                      disabled={busy}
                      onClick={() => {
                        setConfirmCancel(false);
                        void act(() => api.post(`/api/runs/${runId}/cancel`), "Cancel requested.");
                      }}
                    >
                      Yes, cancel the run
                    </button>
                    <button type="button" className="button" onClick={() => setConfirmCancel(false)}>
                      Keep running
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        </section>
      )}

      {run.attempts.length > 0 && (
        <section className="sheet" aria-labelledby="attempts-heading">
          <div className="sheet-head">
            <h2 id="attempts-heading">Attempts</h2>
          </div>
          <div className="table-wrap" role="region" aria-label="Attempts table" tabIndex={0}>
            <table className="attempts-table" role="table">
              <caption className="visually-hidden">Every attempt of every step, with its outcome</caption>
              <thead role="rowgroup">
                <tr role="row">
                  {["Step", "Attempt", "Fence", "Worker", "Outcome", "Duration", "Error"].map((heading) => (
                    <th role="columnheader" scope="col" key={heading}>
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody role="rowgroup">
                {run.attempts.map((attempt) => {
                  const task = run.tasks.find((row) => row.id === attempt.task_id);
                  return (
                    <tr role="row" key={attempt.id}>
                      <th role="rowheader" scope="row" className="mono c-step">
                        {task?.step ?? attempt.task_id}
                      </th>
                      <td role="cell" className="mono c-number">
                        {attempt.number}
                        {task && <span className="muted"> of {task.max_attempts}</span>}
                      </td>
                      <td role="cell" className="mono c-fence">
                        {attempt.fence}
                      </td>
                      <td role="cell" className="mono muted c-worker">
                        {attempt.worker_id}
                      </td>
                      <td role="cell" className="c-outcome">
                        <Status tone={OUTCOME_TONES[attempt.outcome] ?? "muted"}>{attempt.outcome.replace(/_/g, " ")}</Status>
                      </td>
                      <td role="cell" className="mono c-duration">
                        {formatDuration(attempt.duration_ms)}
                      </td>
                      <td role="cell" className={attempt.error ? "mono wrap c-error" : "is-empty"}>
                        {attempt.error}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="sheet" aria-labelledby="timeline-heading">
        <div className="sheet-head">
          <h2 id="timeline-heading">Event log</h2>
          <span className="muted">{events.length} events, append-only</span>
        </div>
        {events.length === 0 ? (
          <Skeleton rows={5} label="No events yet." />
        ) : (
          <ol className="log">
            {events.map((event) => {
              const offset = millisBetween(startedAt, event.created_at);
              return (
                <li key={event.seq} className={`tone-${eventTone(event.type)}`}>
                  <span className="log-seq mono">{event.seq}</span>
                  <time className="mono" dateTime={event.created_at ?? undefined} title={formatTime(event.created_at)}>
                    {offset === null ? "" : `+${formatSpan(offset)}`}
                  </time>
                  <span className="log-title">{eventLabel(event.type)}</span>
                  <span className="log-detail mono">
                    {eventDetails(event).map((detail) => (
                      <span key={detail.key}>
                        <span className="muted">{detail.key}=</span>
                        {detail.value}
                      </span>
                    ))}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </section>

      {run.outbox.length > 0 && (
        <section className="sheet" aria-labelledby="outbox-heading">
          <div className="sheet-head">
            <h2 id="outbox-heading">Outbox</h2>
            <span className="muted">recorded with the step, not sent</span>
          </div>
          <ul className="records">
            {run.outbox.map((message) => (
              <li key={message.id}>
                <strong>{message.topic}</strong>
                <span className="mono muted">{JSON.stringify(message.payload)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <details className="sheet state">
        <summary>Stored input and state</summary>
        <pre tabIndex={0}>{JSON.stringify({ input: run.input, state: run.state }, null, 2)}</pre>
      </details>
    </>
  );
}
