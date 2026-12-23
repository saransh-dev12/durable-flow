# Design notes

This file records the decisions that shape the code, what each one buys, and what it costs. Each decision
names the place in the code where it is enforced. Measured numbers are in [BENCHMARKS.md](BENCHMARKS.md).

## 1. PostgreSQL is the queue, the state store and the lock manager

**Decision.** Tasks are rows. Workers claim them with `SELECT ... FOR UPDATE SKIP LOCKED`, ordered by
due time (`backend/engine/runtime.py`, `claim_next`). The run, its task, its attempts, its events and its
outbox messages change in one transaction.

**Why.** A transition and the event that records it commit together, so there is no second system that
can disagree with the first. Nothing else needs to run: no Redis, no broker, no separate scheduler.

**Cost.** All claims go through one database. Throughput rises with workers but not linearly
(see BENCHMARKS.md). A broker would scale the queue separately, at the price of a second commit point
that cannot be made atomic with the run's state.

## 2. One live task per run

**Decision.** `Run.current_task` names the single task the run is waiting on. Every writer locks the
task first and then the run, and re-checks the pointer after locking (`_lock_live_task`). The order is
the same everywhere, so two writers cannot deadlock on each other.

**Why.** A run's steps are strictly ordered. A commit can only apply to the task the run is waiting on,
which makes "which step is this result for?" answerable from the row alone.

**Cost.** There are no parallel branches. Fan-out and join would need a set of live tasks and a join
rule. `Branch` chooses one path; it does not fork.

## 3. Fencing tokens on every claim

**Decision.** Each claim increments `Task.fence`. A heartbeat, a success commit and a failure commit
must present the fence that the worker was issued, and the task must still be claimed. Otherwise the
write is refused and recorded as `commit.rejected_stale` (`_lock_claim`, `commit_success`,
`commit_failure`, `heartbeat`).

**Why.** A worker that pauses, loses its lease and wakes up later must not apply its result. The fence
makes that refusal exact. The SIGSTOP test in `backend/tests/test_crash_recovery.py` exercises it with a
real process.

**Cost.** The fence protects the engine's state, not the outside world. A handler's side effects happen
before the commit and are not undone when the commit is refused. That is why the guarantee is
at-least-once execution, and why handlers must be idempotent.

## 4. Leases with a heartbeat thread, judged by the database clock

**Decision.** A claim sets a lease. A `LeaseKeeper` thread renews it while the handler runs
(`backend/engine/worker.py`). Lease expiry is compared with `CURRENT_TIMESTAMP`, read once per
transaction (`_db_now`), so workers whose clocks disagree still agree about whether a lease has expired.

**Why.** Recovery needs no coordinator. Any worker that polls after the lease expires can reclaim the
task, and the reclaimed attempt is closed as `lease_expired`.

**Cost.** A short lease recovers quickly but reclaims more eagerly when a heartbeat is late, and the
reclaimed work is wasted. Fencing keeps that safe. Defaults are a 30 s lease with a 10 s heartbeat. The
compose demo uses 10 s and 2 s so that a killed worker is recovered within seconds.

## 5. Retries, dead letters and manual replay

**Decision.** Each step has a `RetryPolicy`. The delay before retry *n* is
`scale × min(max, initial × multiplier^(n-1)) × (1 - jitter + jitter × r)`, where `r` is uniform in
[0, 1). A `PermanentError` or an exhausted budget dead-letters the task. The task stays the run's live
task with status `dead`, so the dead-lettered step is visible from the run. Replay sets
`max_attempts = attempts + budget` (`replay_run`), so the attempt numbers keep increasing and the history
stays readable.

**Why.** Exponential backoff with jitter stops a burst of failures from retrying in lockstep. Keeping the
dead task as the live task means nothing is hidden and nothing needs a separate table to explain it.

**Cost.** A replay grants a fresh budget but does not replay earlier successful steps. It resumes at the
step that failed.

## 6. Timers and signals are tasks

**Decision.** A `sleep` step creates a ready task due at now + duration. A `wait_for_signal` step creates
a waiting task. Delivering a signal completes the waiting task if the run is waiting for that signal
(`deliver_signal`). Otherwise the signal is buffered in the `Signal` table, but only when the workflow can
still reach that signal (`Workflow.can_consume_later`). Otherwise the caller gets a 409.

**Why.** Timers and signals then use the same claim and commit path as everything else. Refusing signals
that can never be consumed keeps the buffer from filling with messages that no step will read.

**Cost.** A buffered signal is consumed only when the workflow reaches its wait. Timer precision is the
polling interval (`DURABLE_POLL_SECONDS`), not a wall-clock alarm.

## 7. Append-only history enforced by the database

**Decision.** Migration `0002_event_append_only` installs a trigger that raises on `UPDATE` and `DELETE`
of `engine_event`. The sequence number comes from `Run.event_seq`, incremented under the run lock, and
`(run, seq)` is unique (`event_run_seq_uniq`).

**Why.** Application code can have bugs, and the history is the audit trail. A trigger holds even when a
client bypasses the application or a future change edits a row by mistake.

**Cost.** A wrong event cannot be corrected in place. The correction is a new event. Migrations that
rewrite history must drop the trigger deliberately.

## 8. Typed graphs checked at import, a strict JSON codec

**Decision.** `Workflow.__post_init__` rejects unknown transition targets, duplicate step names, a wait for a
signal the workflow does not declare, steps that cannot be reached, and type mismatches between a step's
input and the output of the step before it (`backend/engine/definitions.py`). Inputs and outputs pass through a
strict codec (`backend/engine/codec.py`): `bool` is not accepted for `int`, unknown dataclass fields are
rejected, and dataclasses are rebuilt through their own `__post_init__`.

**Why.** A workflow that cannot run should fail when the code loads, not in the middle of a run. A strict
codec makes a stored input mean exactly what it meant when it was accepted.

**Cost.** Changing a step's types means changing the workflow. Existing stored runs must be drained or
replayed under code that still accepts their data.

## 9. Idempotency keys

**Decision.** A run may carry an `Idempotency-Key`. The pair (workflow, key) is unique among keyed runs.
The stored request hash decides the outcome: the same hash returns the existing run with
`replayed: true`, and a different hash raises `IdempotencyConflict` (409).

**Why.** Clients retry after timeouts. Without a key, a retry starts a second application. The hash stops
a reused key from silently returning an unrelated run.

**Cost.** Keys are kept with their runs and never expire, because there is no cleanup job. The web
console keeps a key per payload; a changed form gets a new key.

## 10. The outbox records; nothing sends

**Decision.** `ctx.emit(topic, payload)` buffers a message. It is written in the same commit as the
transition that produced it, with a dedupe key of `task id : index : topic`.

**Why.** The decision and its notification cannot disagree: either both are recorded or neither is. The
brief asked for no email, so the notification is a row, and the table is the contract for a future
dispatcher.

**Cost.** No dispatcher exists in this repository. Messages stay in `outbox` until something marks them.

## 11. Sessions, CSRF, two roles and database rate limits

**Decision.** The console uses session cookies, not tokens, because it is same-origin and every unsafe
request carries a CSRF token. DRF enforces CSRF for signed-in unsafe requests. Login is a plain Django view
with explicit `csrf_protect`. Roles are groups: `viewer` reads, `operator` acts (`accounts/roles.py`). The
demo viewer's password is public by design, and that account can only read.

Rate limits are fixed one-minute windows in `api_ratelimitbucket`, incremented with
`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`. The window comes from `current_window()`, which tests
replace with a fixed value.

**Why.** Sessions with CSRF are the simplest correct design for a browser console. A rate limit in the
same database needs no extra service, and the upsert is atomic.

**Cost.** Each limited request writes one row. Fixed windows allow a burst at a window boundary. The limits
are per IP for anonymous requests and login, and per user for authenticated reads and writes.

**Embedding.** The portfolio site shows the console in an iframe, and `frame-ancestors` names that one
origin. vercel.app is on the Public Suffix List, so the frame is cross-site: with `EMBEDDED_COOKIES=1` the
session and CSRF cookies are `SameSite=None; Secure; Partitioned`. This gives up the protection that
`SameSite=Lax` added, so CSRF safety rests on the token and the Origin check, both unchanged. The one
allowed parent could still overlay the frame to steer clicks. A browser that refuses partitioned cookies
in frames can use the console only in its own tab.

## 12. One worker core, two drivers

**Decision.** `drain()` is the only loop that claims and executes tasks. `manage.py worker` calls it with a
poll interval and runs until stopped. `manage.py tick` and `POST /api/tick` call it with a deadline and a
task limit (`tick`).

**Why.** Long-running workers and serverless ticks then behave the same way, and the tests of one cover
the other.

**Cost.** A tick cannot run longer than its budget, so a slow step can outlast the tick that started it.
The lease covers that case: the next tick reclaims the work once the lease has expired.

## 13. Polling in the console, not push

**Decision.** The run list refreshes every 5 seconds. A run in progress refreshes its detail every
2 seconds, and stops once it reaches a final state. The dashboard refreshes every 10 seconds. Events are
read in pages of 500 after the last sequence number on screen.

**Why.** Polling needs nothing beyond plain HTTP, which works through the proxy and on Vercel. Server-sent
events or WebSockets would lower latency but need a long-lived connection that serverless functions do
not provide.

**Cost.** The screen can be up to 2 seconds behind. A run detail reads the run before its events, so a
run that reports a final state has all of its events in view when polling stops.

## Bugs found by the tests, and fixed

1. **Unlocked run row on the stale-commit and claim paths.** `_lock_claim` and `claim_next` read the run
   row without locking it, then saved every column. A live commit running at the same time could make
   the stale path fail with a duplicate `(run, seq)` error, so a correct commit could fail too. The
   race test `backend/tests/test_fencing_races.py` reproduced it. The fix locks the run row after the task
   row, everywhere (commit `42710d8`).
2. **Unbounded claim-latency list in long-running workers.** Samples were kept in a list that grew with
   every claim. They are now a deque bounded at 100,000 samples (commit `aba47eb`).
3. **Signal handlers left installed after the worker command returned.** `manage.py worker` now saves
   the previous SIGTERM and SIGINT handlers and restores them, so the command can be called from other code
   in the same process (commit `aba47eb`).
