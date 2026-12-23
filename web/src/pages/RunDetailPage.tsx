import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import { api } from "../api";
import { RunPath } from "../components/RunPath";
import { ErrorState, Skeleton } from "../components/States";
import { Status, StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import { ACTIVE_STATUSES, type EventPage, type EventRow, type RunDetail } from "../types";
import {
  OUTCOME_TONES,
  TASK_TONES,
  errorMessage,
  eventLabel,
  eventTone,
  formatClock,
  formatDuration,
  formatShort,
  formatSpan,
  formatTime,
  millisBetween,
  stageLabel,
} from "../format";

const POLL_MS = 2000;
const EVENT_PAGE = 500;
const DETAIL_KEYS = [
  "step",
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

/** "candidate_ref" reads as "Candidate ref". */
function labelName(key: string): string {
  const words = key.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function Fact({ label, children, mono }: { label: string; children: ReactNode; mono?: boolean }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd className={mono ? "mono" : undefined}>{children}</dd>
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
        <section className="panel">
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

  return (
    <>
      {crumbs}
      <div className="page-head">
        <div>
          <div className="title-row">
            <h1>
              {run.workflow} <span className="mono muted">{run.id.slice(0, 8)}</span>
            </h1>
            <StatusBadge status={run.status} />
          </div>
          <p className="page-sub mono id-line">{run.id}</p>
        </div>
        <p className={active ? "live tone-info" : "live tone-muted"} role="status">
          {active ? "Live: refreshing every 2 seconds." : "Final state. Updates have stopped."}
          {checkedAt && <span className="visually-hidden"> Last checked {formatClock(checkedAt)}.</span>}
        </p>
      </div>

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

      <section className="panel summary" aria-labelledby="summary-heading">
        <h2 id="summary-heading" className="visually-hidden">
          Summary
        </h2>
        <dl className="facts">
          <Fact label="Current step">{run.current_step ? stageLabel(run.current_step) : "—"}</Fact>
          <Fact label="Outcome">{run.outcome || "—"}</Fact>
          <Fact label="Created">{formatShort(run.created_at)}</Fact>
          <Fact label="Completed">{run.completed_at ? formatShort(run.completed_at) : active ? "not yet" : "—"}</Fact>
          <Fact label="Duration">{duration !== null ? formatSpan(duration) : active ? "in progress" : "—"}</Fact>
          <Fact label="Started by">{run.created_by || "—"}</Fact>
          {Object.entries(run.labels).map(([key, value]) => (
            <Fact key={key} label={labelName(key)} mono={key === "candidate_ref"}>
              {value}
            </Fact>
          ))}
          {run.cancel_requested && <Fact label="Cancel requested">Yes</Fact>}
        </dl>
        <RunPath tasks={run.tasks} />
      </section>

      {run.last_error && (
        <p className={run.status === "succeeded" ? "banner tone-warn" : "banner tone-bad"}>
          <strong>Last error</strong> <span className="mono">{run.last_error}</span>
        </p>
      )}

      <div className={operator && (active || run.status === "dead_lettered") ? "detail-grid actions-first" : "detail-grid"}>
        <section className="panel detail-timeline" aria-labelledby="timeline-heading">
          <div className="panel-head">
            <h2 id="timeline-heading">Timeline</h2>
            <span className="muted">
              {events.length} events · offsets from {formatShort(startedAt)}
            </span>
          </div>
          {events.length === 0 ? (
            <Skeleton rows={5} label="No events yet." />
          ) : (
            <ol className="timeline">
              {events.map((event) => {
                const offset = millisBetween(startedAt, event.created_at);
                return (
                  <li key={event.seq} className={`tone-${eventTone(event.type)}`}>
                    <time dateTime={event.created_at ?? undefined} title={formatTime(event.created_at)}>
                      {offset === null ? "" : `+${formatSpan(offset)}`}
                    </time>
                    <div className="timeline-body">
                      <p className="timeline-head">
                        <span className="timeline-title">{eventLabel(event.type)}</span>
                        <span className="timeline-seq mono">#{event.seq}</span>
                      </p>
                      {eventDetails(event).length > 0 && (
                        <p className="timeline-detail">
                          {eventDetails(event).map((detail) => (
                            <span key={detail.key}>
                              {detail.key} <b>{detail.value}</b>
                            </span>
                          ))}
                        </p>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
        </section>

        <div className="detail-side">
          <section className="panel" aria-labelledby="actions-heading">
            <div className="panel-head">
              <h2 id="actions-heading">Actions</h2>
            </div>
            <div className="panel-body">
              {awaitingReview && <p className="status tone-warn">Waiting for a reviewer decision</p>}
              {!operator && <p className="muted">You are signed in as a viewer. Operators can act on runs.</p>}

              {operator && awaitingReview && (
                <form className="stack" onSubmit={sendDecision}>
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
                    <label htmlFor="note">Note for the record (optional, 500 characters at most)</label>
                    <textarea id="note" maxLength={500} rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
                  </div>
                  <button type="submit" className="button button-primary" disabled={busy}>
                    Send decision
                  </button>
                </form>
              )}

              {operator && run.status === "dead_lettered" && (
                <>
                  <button
                    type="button"
                    className="button button-primary"
                    disabled={busy}
                    onClick={() => act(() => api.post(`/api/runs/${runId}/replay`), "Run queued for replay.")}
                  >
                    Replay run
                  </button>
                  <p className="muted">Gives the failed step a fresh retry budget.</p>
                </>
              )}

              {operator && active && (
                <div className="inline-actions">
                  {!confirmCancel ? (
                    <button type="button" className="button" onClick={() => setConfirmCancel(true)}>
                      Cancel run
                    </button>
                  ) : (
                    <>
                      <p className="banner tone-bad" role="alert">
                        Cancel this run? A running step is asked to stop, and the run ends as cancelled.
                      </p>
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

              {operator && !active && run.status !== "dead_lettered" && <p className="muted">This run is finished. There is nothing to do.</p>}
            </div>
          </section>

          {run.signals.length > 0 && (
            <section className="panel" aria-labelledby="signals-heading">
              <div className="panel-head">
                <h2 id="signals-heading">Signals</h2>
              </div>
              <ul className="records">
                {run.signals.map((signal) => (
                  <li key={signal.id}>
                    <strong>{signal.name}</strong>
                    <span className="muted">
                      from {signal.actor || "unknown"} at {formatShort(signal.received_at)} ·{" "}
                      {signal.consumed_at ? "consumed" : "waiting to be consumed"}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {run.outbox.length > 0 && (
            <section className="panel" aria-labelledby="outbox-heading">
              <div className="panel-head">
                <h2 id="outbox-heading">Outbox</h2>
              </div>
              <ul className="records">
                {run.outbox.map((message) => (
                  <li key={message.id}>
                    <strong>{message.topic}</strong>
                    <span className="mono muted">{JSON.stringify(message.payload)}</span>
                  </li>
                ))}
              </ul>
              <p className="panel-note">Messages are recorded here. Nothing is sent by this application.</p>
            </section>
          )}

          <details className="panel state">
            <summary>Stored state and input</summary>
            <pre tabIndex={0}>{JSON.stringify({ input: run.input, state: run.state }, null, 2)}</pre>
          </details>
        </div>
      </div>

      <section className="panel" aria-labelledby="attempts-heading">
        <div className="panel-head">
          <h2 id="attempts-heading">Attempts</h2>
        </div>
        <div className="table-wrap" role="region" aria-label="Attempts table" tabIndex={0}>
          <table>
            <caption className="visually-hidden">Every attempt of every step, with its outcome</caption>
            <thead>
              <tr>
                <th scope="col">Step</th>
                <th scope="col" className="num">
                  Attempt
                </th>
                <th scope="col">Outcome</th>
                <th scope="col">Worker</th>
                <th scope="col" className="num">
                  Duration
                </th>
                <th scope="col">Error</th>
              </tr>
            </thead>
            <tbody>
              {run.attempts.length === 0 && (
                <tr>
                  <td colSpan={6} className="muted">
                    No attempts yet.
                  </td>
                </tr>
              )}
              {run.attempts.map((attempt) => {
                const task = run.tasks.find((row) => row.id === attempt.task_id);
                return (
                  <tr key={attempt.id}>
                    <th scope="row">{task?.step ?? attempt.task_id}</th>
                    <td className="num">{attempt.number}</td>
                    <td>
                      <Status tone={OUTCOME_TONES[attempt.outcome] ?? "muted"}>{attempt.outcome.replace(/_/g, " ")}</Status>
                    </td>
                    <td className="mono muted">{attempt.worker_id}</td>
                    <td className="num">{formatDuration(attempt.duration_ms)}</td>
                    <td className={attempt.error ? "mono wrap" : "muted"}>{attempt.error || "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" aria-labelledby="tasks-heading">
        <div className="panel-head">
          <h2 id="tasks-heading">Steps</h2>
        </div>
        <div className="table-wrap" role="region" aria-label="Steps table" tabIndex={0}>
          <table>
            <caption className="visually-hidden">Each step the run has scheduled</caption>
            <thead>
              <tr>
                <th scope="col">Step</th>
                <th scope="col">Kind</th>
                <th scope="col">Status</th>
                <th scope="col" className="num">
                  Attempts
                </th>
                <th scope="col" className="num">
                  Fence
                </th>
                <th scope="col">Lease held by</th>
              </tr>
            </thead>
            <tbody>
              {run.tasks.map((task) => (
                <tr key={task.id}>
                  <th scope="row">{task.step}</th>
                  <td>{task.kind}</td>
                  <td>
                    <Status tone={TASK_TONES[task.status] ?? "muted"}>{task.status}</Status>
                  </td>
                  <td className="num">
                    {task.attempts} of {task.max_attempts}
                  </td>
                  <td className="num">{task.fence}</td>
                  <td className="mono muted">{task.lease_owner || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
