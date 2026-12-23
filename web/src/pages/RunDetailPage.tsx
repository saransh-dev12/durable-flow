import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { api } from "../api";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import { ACTIVE_STATUSES, type EventPage, type EventRow, type RunDetail } from "../types";
import { errorMessage, eventLabel, formatDuration, formatTime } from "../format";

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

function eventDetails(event: EventRow): string[] {
  return DETAIL_KEYS.flatMap((key) => {
    const value = event.data[key];
    if (value === undefined || value === null || value === "") {
      return [];
    }
    return [`${key.replace(/_/g, " ")}: ${String(value)}`];
  });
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

  if (!run) {
    return (
      <>
        <p>
          <Link to="/">Back to runs</Link>
        </p>
        {error ? (
          <p className="form-error" role="alert">
            {error}
          </p>
        ) : (
          <p role="status">Loading run…</p>
        )}
      </>
    );
  }

  const awaitingReview = run.status === "waiting" && run.current_step === "review";
  const active = ACTIVE_STATUSES.includes(run.status);

  return (
    <>
      <p>
        <Link to="/">Back to runs</Link>
      </p>
      <header className="page-header">
        <h1>
          {run.workflow} <span className="mono">{run.id.slice(0, 8)}</span>
        </h1>
        <StatusBadge status={run.status} />
      </header>
      <p className="muted" role="status">
        {active ? "Live: refreshing every 2 seconds." : "Final state. Updates have stopped."}
        {checkedAt && ` Last checked ${formatTime(checkedAt.toISOString())}.`}
      </p>

      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}

      <section aria-labelledby="summary-heading">
        <h2 id="summary-heading">Summary</h2>
        <dl className="facts">
          <div>
            <dt>Current step</dt>
            <dd>{run.current_step || "—"}</dd>
          </div>
          <div>
            <dt>Outcome</dt>
            <dd>{run.outcome || "—"}</dd>
          </div>
          <div>
            <dt>Created</dt>
            <dd>{formatTime(run.created_at)}</dd>
          </div>
          <div>
            <dt>Completed</dt>
            <dd>{formatTime(run.completed_at)}</dd>
          </div>
          <div>
            <dt>Started by</dt>
            <dd>{run.created_by || "—"}</dd>
          </div>
          <div>
            <dt>Cancel requested</dt>
            <dd>{run.cancel_requested ? "Yes" : "No"}</dd>
          </div>
          {Object.entries(run.labels).map(([key, value]) => (
            <div key={key}>
              <dt>{key.replace("_", " ")}</dt>
              <dd>{value}</dd>
            </div>
          ))}
          {run.last_error && (
            <div className="wide">
              <dt>Last error</dt>
              <dd>{run.last_error}</dd>
            </div>
          )}
        </dl>
      </section>

      <section aria-labelledby="actions-heading">
        <h2 id="actions-heading">Actions</h2>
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
            <div>
              <button type="submit" className="button button-primary" disabled={busy}>
                Send decision
              </button>
            </div>
          </form>
        )}

        {operator && run.status === "dead_lettered" && (
          <p>
            <button
              type="button"
              className="button button-primary"
              disabled={busy}
              onClick={() => act(() => api.post(`/api/runs/${runId}/replay`), "Run queued for replay.")}
            >
              Replay run
            </button>{" "}
            <span className="muted">Gives the failed step a fresh retry budget.</span>
          </p>
        )}

        {operator && active && (
          <div className="inline-actions">
            {!confirmCancel ? (
              <button type="button" className="button" onClick={() => setConfirmCancel(true)}>
                Cancel run
              </button>
            ) : (
              <>
                <p className="form-error" role="alert">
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
                </button>{" "}
                <button type="button" className="button" onClick={() => setConfirmCancel(false)}>
                  Keep running
                </button>
              </>
            )}
          </div>
        )}
      </section>

      <section aria-labelledby="timeline-heading">
        <h2 id="timeline-heading">Timeline</h2>
        {events.length === 0 ? (
          <p className="muted">No events yet.</p>
        ) : (
          <ol className="timeline">
            {events.map((event) => (
              <li key={event.seq}>
                <div className="timeline-head">
                  <span className="mono">#{event.seq}</span> <strong>{eventLabel(event.type)}</strong>{" "}
                  <time dateTime={event.created_at ?? undefined}>{formatTime(event.created_at)}</time>
                </div>
                {eventDetails(event).length > 0 && (
                  <p className="timeline-detail">{eventDetails(event).join(" · ")}</p>
                )}
              </li>
            ))}
          </ol>
        )}
      </section>

      <section aria-labelledby="attempts-heading">
        <h2 id="attempts-heading">Attempts</h2>
        <div className="table-wrap" role="region" aria-label="Attempts table" tabIndex={0}>
          <table>
            <caption className="visually-hidden">Every attempt of every step, with its outcome</caption>
            <thead>
              <tr>
                <th scope="col">Task</th>
                <th scope="col">Attempt</th>
                <th scope="col">Outcome</th>
                <th scope="col">Worker</th>
                <th scope="col">Duration</th>
                <th scope="col">Error</th>
              </tr>
            </thead>
            <tbody>
              {run.attempts.length === 0 && (
                <tr>
                  <td colSpan={6}>No attempts yet.</td>
                </tr>
              )}
              {run.attempts.map((attempt) => {
                const task = run.tasks.find((row) => row.id === attempt.task_id);
                return (
                  <tr key={attempt.id}>
                    <th scope="row">{task?.step ?? attempt.task_id}</th>
                    <td>{attempt.number}</td>
                    <td>{attempt.outcome.replace(/_/g, " ")}</td>
                    <td className="mono">{attempt.worker_id}</td>
                    <td>{formatDuration(attempt.duration_ms)}</td>
                    <td>{attempt.error || "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="tasks-heading">
        <h2 id="tasks-heading">Steps</h2>
        <div className="table-wrap" role="region" aria-label="Steps table" tabIndex={0}>
          <table>
            <caption className="visually-hidden">Each step the run has scheduled</caption>
            <thead>
              <tr>
                <th scope="col">Step</th>
                <th scope="col">Kind</th>
                <th scope="col">Status</th>
                <th scope="col">Attempts</th>
                <th scope="col">Fence</th>
                <th scope="col">Lease held by</th>
              </tr>
            </thead>
            <tbody>
              {run.tasks.map((task) => (
                <tr key={task.id}>
                  <th scope="row">{task.step}</th>
                  <td>{task.kind}</td>
                  <td>{task.status}</td>
                  <td>
                    {task.attempts} of {task.max_attempts}
                  </td>
                  <td>{task.fence}</td>
                  <td className="mono">{task.lease_owner || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {run.outbox.length > 0 && (
        <section aria-labelledby="outbox-heading">
          <h2 id="outbox-heading">Outbox</h2>
          <p className="muted">Messages are recorded here. Nothing is sent by this application.</p>
          <ul className="plain-list">
            {run.outbox.map((message) => (
              <li key={message.id}>
                <strong>{message.topic}</strong> <span className="mono">{JSON.stringify(message.payload)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {run.signals.length > 0 && (
        <section aria-labelledby="signals-heading">
          <h2 id="signals-heading">Signals</h2>
          <ul className="plain-list">
            {run.signals.map((signal) => (
              <li key={signal.id}>
                {signal.name} from {signal.actor || "unknown"} at {formatTime(signal.received_at)} ·{" "}
                {signal.consumed_at ? `consumed ${formatTime(signal.consumed_at)}` : "waiting to be consumed"}
              </li>
            ))}
          </ul>
        </section>
      )}

      <details className="state">
        <summary>Stored state and input</summary>
        <pre>{JSON.stringify({ input: run.input, state: run.state }, null, 2)}</pre>
      </details>
    </>
  );
}
