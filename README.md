# Durable workflow engine

A workflow engine that keeps its state in PostgreSQL and nowhere else. Workflows are typed step graphs
written in Python. Each run and each step attempt is a row. Workers claim work with
`SELECT ... FOR UPDATE SKIP LOCKED`, hold it under a lease, and commit results under a fencing token.
The demo is a campus-hiring application pipeline plus a fault-injection workflow, shown in a React console.

**Live demo:** https://durable-flow-six.vercel.app. The login page shows a read-only demo account.

## The problem

Background work has to survive crashes, retries and duplicate requests. An application may wait days
for a reviewer, a timer may fire after a restart, and a retried request must not start a second
application. The usual answer is a queue, a scheduler and a state store that must agree with each other.
This project puts all three in one PostgreSQL database and states exactly what it guarantees.

## Architecture

```mermaid
flowchart LR
  Browser[Browser: React console]
  Scheduler[Scheduled tick: GitHub Actions]
  Web[nginx: static app, proxies /api]
  API[Django REST API]
  W1[Worker process]
  W2[Worker process]
  PG[(PostgreSQL)]

  Browser --> Web --> API
  API -- "create, signal, cancel, replay" --> PG
  W1 -- "claim, heartbeat, fenced commit" --> PG
  W2 -- "claim, heartbeat, fenced commit" --> PG
  Scheduler -- "POST /api/tick (bearer)" --> API
  API -. "optional bounded tick after writes" .-> PG
```

The worker core (`engine.worker.drain`) runs in two ways. As `manage.py worker`, it is a long-lived
process. As `manage.py tick` or `POST /api/tick`, it is a bounded call. The Docker Compose stack uses the
first. The Vercel deployment uses the second, and the section on deployment explains the difference.

## Guarantees

- **At-least-once execution.** A step handler can run more than once. A worker can die after its side
  effects and before its commit, and the step is then retried. Handlers must be idempotent. Use
  `ctx.idempotency_key` (run id and task id, stable across retries of one step visit) as the idempotency key for any external call.
- **Exactly-once state transitions.** A transition commits at most once per claim. A commit must present the
  current fencing token and the live task, under row locks. A stale or duplicate commit is refused and
  recorded as `commit.rejected_stale`.
- **Append-only history.** A database trigger rejects `UPDATE` and `DELETE` on events. Each run's events have
  unique, increasing sequence numbers.
- **Idempotent creation.** The same `Idempotency-Key` with the same payload returns the existing run
  (`replayed: true`). The same key with a different payload returns 409.
- **Outbox recorded in the commit.** A notification is written in the same transaction as the decision that
  produced it. Nothing sends it yet (see Limitations).

These guarantees hold for the database state only. Ordering across runs, and effects outside the database,
are not guaranteed.

## Failure modes

| Failure | What happens | Where it is checked |
|---|---|---|
| A worker is killed (SIGKILL) during a step | Its lease expires. Another worker reclaims the task, closes the old attempt as `lease_expired`, and runs the step again. | `scripts/e2e.py` (kill scenario); `backend/tests/test_crash_recovery.py` |
| A worker stalls past its lease, then wakes | Its commit is refused, because its fence no longer matches. The refusal is recorded as `commit.rejected_stale`. | `backend/tests/test_crash_recovery.py` (SIGSTOP); `test_fencing.py`; `test_fencing_races.py` |
| A step raises a retryable error | It is retried with exponential backoff and jitter, up to `max_attempts`, then dead-lettered. | `scripts/e2e.py` (transient); `test_retries.py` |
| A step raises `PermanentError` | The run is dead-lettered at once. | `scripts/e2e.py` (permanent) |
| A dead-lettered run is replayed | The failed step gets a fresh retry budget, and the run continues from that step. | `scripts/e2e.py` (dead-letter and replay) |
| A client retries a create after a timeout | It gets the existing run back (`replayed: true`). | `test_idempotency.py`; `scripts/e2e.py` |
| Cancel races with a worker's commit | Row locks serialise them. A claimed step is asked to stop, and the run ends `cancelled`. | `test_cancel.py`; `test_concurrency.py` |
| A signal arrives before the run waits for it | It is buffered if the workflow can still reach that signal. Otherwise the request gets 409. | `test_signals.py` |
| Several workers poll at once | Claims use `SKIP LOCKED`, so each task is claimed by one worker at a time. | `test_concurrency.py` (8 threads, 40 runs) |
| The database is unavailable | Requests fail. Transactions mean no partial transition is written. Workers retry on the next poll. | Not tested with a real outage. |
| Ticks stop arriving (serverless deployment) | Timers and retries wait for the next tick. The delay depends on the scheduler; GitHub can run scheduled workflows late. | Not tested. |

## Run it locally with Docker Compose

Requirements: Docker with Compose v2, and [uv](https://docs.astral.sh/uv/) 0.13.16 (the version this
project was tested with). Node 22 is needed only to build the web app outside Docker.

```sh
make setup                      # creates .env with generated secrets (never overwrites it)
make up                         # database, migrate and seed, API, two workers, web app
open http://127.0.0.1:8080
```

- Operator: user `operator`. The password is in `.env`: `grep '^OPERATOR_PASSWORD=' .env`.
- Demo viewer: user `demo-viewer`. Its password is shown on the login page. It is public by design, and the
  account can only read.
- `make e2e` runs an end-to-end check through the web proxy. It covers sign-in and roles, the pipeline, retries,
  dead-letter and replay, cancel, a SIGKILL of a worker container, the dashboard and the tick endpoint. It
  takes under a minute, and it restarts any worker it kills.
- `make down` stops the stack. The database volume survives. `docker compose down -v` removes it.

Ports on the host, all bound to 127.0.0.1: web app `8080`, API `8000`, PostgreSQL `55434`.
The API port is for development. Do not publish it when you deploy.

Without Docker, with a PostgreSQL you run yourself (`DATABASE_URL` in `.env`):

```sh
make db-up                      # or point DATABASE_URL at your own PostgreSQL
make bootstrap                  # migrate, seed the operator and viewer, add demo applications
make api                        # Django development server on 127.0.0.1:8000
make worker                     # one worker per terminal; run as many as you like
npm --prefix web run dev        # Vite on :5173, proxying /api to :8000
```

The Vite development server was not exercised during verification. The production build of the same code was.

## Tests and checks

| Command | What it runs |
|---|---|
| `make test` | The Python suite, against the database in `DATABASE_URL` (default: the compose database). It includes real-process crash, race and concurrency tests. |
| `make lint` | `ruff check` and `ruff format --check` on the Python code, the scripts and the Vercel entry point. |
| `make web-typecheck`, `make web-build` | TypeScript in strict mode, then the production build into `web/dist`. |
| `make ci` | The lint, test, typecheck and build steps in the order CI runs them. |
| `make e2e` | The end-to-end check above. Needs `make up`. |
| `make bench` | The throughput benchmark. Stop the compose workers first, or they will claim benchmark tasks. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md). |

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | none (required) | PostgreSQL connection string |
| `DJANGO_SECRET_KEY` | none (required) | Django secret key |
| `DJANGO_DEBUG` | `false` | Debug mode. Keep it off in any deployment. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host names the API answers to |
| `CSRF_TRUSTED_ORIGINS` | empty | Comma-separated origins allowed to send unsafe requests, for example `https://app.example` |
| `SECURE_COOKIES` | `true` unless debug | Send session and CSRF cookies only over HTTPS. Set `0` for plain HTTP. |
| `EMBEDDED_COOKIES` | `false` | Make sign-in work inside the portfolio's cross-site iframe: `__Host-` cookies with `SameSite=None; Secure; Partitioned`. HTTPS only. |
| `TRUST_PROXY_HEADERS` | `false` | Trust `X-Forwarded-*` from a proxy you control. Enables `X-Forwarded-For` for rate limits and `X-Forwarded-Proto` for HTTPS detection. |
| `OPERATOR_PASSWORD` | none (required by `bootstrap`) | Password for the `operator` account. At least 12 characters. |
| `DEMO_VIEWER_ENABLED` | `true` | Show and allow the public read-only demo account |
| `DEMO_VIEWER_PASSWORD` | `demo-viewer` | Password of the demo account |
| `TICK_SECRET` | empty (tick disabled) | Bearer token for `POST /api/tick` |
| `INLINE_TICK_AFTER_WRITE` | `false` | Run a bounded tick after each write request. Used on Vercel. |
| `TICK_BUDGET_SECONDS` | `5` | Time limit for one tick |
| `MAX_HOLD_SECONDS` | `600` | Longest the fault demo's `hang` step holds. Use `8` on Vercel. |
| `TICK_MAX_TASKS` | `25` | Task limit for one tick |
| `DURABLE_LEASE_SECONDS` | `30` | How long a claim is held without a heartbeat |
| `DURABLE_HEARTBEAT_SECONDS` | `10` | How often a running handler renews its lease |
| `DURABLE_POLL_SECONDS` | `0.5` | Idle poll interval of a worker |
| `DURABLE_BACKOFF_SCALE` | `1.0` | Multiplies every retry delay (tests use `0.01`) |
| `DB_CONN_MAX_AGE` | `60` | Persistent connection lifetime in seconds. Use `0` on serverless. |
| `DB_DISABLE_PREPARED_STATEMENTS` | `false` | Set `1` behind a transaction-mode pooler such as PgBouncer |
| `RATE_LOGIN_PER_MINUTE` | `10` | Sign-in attempts per IP per minute |
| `RATE_ANON_PER_MINUTE` | `60` | Anonymous requests per IP per minute |
| `RATE_TICK_PER_MINUTE` | `30` | Tick requests per IP per minute |
| `RATE_WRITE_PER_MINUTE` | `120` | Writes per user per minute |
| `RATE_READ_PER_MINUTE` | `600` | Reads per user per minute |
| `LOG_LEVEL` | `INFO` | Root log level |

## Deploying

### Long-running containers

Run the `api` (gunicorn, see `backend/Dockerfile`), one or more `worker` processes (`manage.py worker`), and
the static app behind a reverse proxy that forwards `/api/` (see `web/nginx.conf`). This is the
configuration with the strongest guarantees, because workers poll continuously, timers fire on time, and a
dead worker's step is recovered within its lease.

### Vercel and Neon

The live demo runs this way. `vercel.json` builds `web/` into `web/dist` and routes `/api/*` to
the Python function in `api/index.py`, which exposes the Django WSGI application. `requirements.txt`
is generated from `uv.lock` with `make requirements`. `.vercelignore` keeps `.env` out of the upload.

Serverless changes how steps run, and the difference matters:

- **No worker stays alive between requests.** Steps run in two places: a bounded tick after write
  requests (`INLINE_TICK_AFTER_WRITE=1`), and the scheduled workflow `.github/workflows/tick.yml`, which calls
  `POST /api/tick` every five minutes at best. A timer or retry fires on the next tick, and GitHub can run scheduled
  workflows later than asked.
- **The tick budget is checked between tasks, not during one.** A handler that runs longer than the
  function's `maxDuration` is killed and retried, and never completes on Vercel.
- **Steps run inside a web request** (`INLINE_TICK_AFTER_WRITE`), so set `MAX_HOLD_SECONDS=8` to keep the
  fault demo's `hang` mode inside the function limit.
- **The demo viewer can read every run**, including inputs and signal payloads. Enter synthetic data only.
- **Each tick is bounded** by `TICK_BUDGET_SECONDS`, `TICK_MAX_TASKS` and the function's `maxDuration`
  (30 seconds in `vercel.json`).
- **Leases still decide correctness.** A tick that dies in the middle of a step is recovered by a later
  tick, once the lease has expired.
- **Connections.** Neon's direct connection string runs migrations. The pooled one serves the app, with
  `DB_DISABLE_PREPARED_STATEMENTS=1` and `DB_CONN_MAX_AGE=0`.

Steps to deploy:

1. **Neon.** Create a project. Note the direct and the pooled connection strings, both with `sslmode=require`.
2. **Migrate and seed**, using the direct string:
   ```sh
   DATABASE_URL='<direct string>' DJANGO_SECRET_KEY='<value>' OPERATOR_PASSWORD='<value>' \
     python3 backend/manage.py bootstrap --demo-applications 24
   ```
   Install `requirements.txt` first (`pip install -r requirements.txt`), or use `uv run`.
   `bootstrap` migrates the schema, creates the operator and demo viewer accounts, and adds demo applications.
   Running it again is safe.
3. **Vercel.** Import the repository with the repository root as the project root. Vercel reads `vercel.json`.
   Set these production environment variables:
   - `DATABASE_URL`: the pooled Neon string
   - `DJANGO_SECRET_KEY`, `OPERATOR_PASSWORD`, `TICK_SECRET`: generate each with
     `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
   - `DJANGO_ALLOWED_HOSTS`: your host name without a scheme, for example `app.example.vercel.app`
   - `CSRF_TRUSTED_ORIGINS`: `https://` followed by the same host name
   - `SECURE_COOKIES=1`, `TRUST_PROXY_HEADERS=1`, `INLINE_TICK_AFTER_WRITE=1`, `EMBEDDED_COOKIES=1`
   - `DB_CONN_MAX_AGE=0`, `DB_DISABLE_PREPARED_STATEMENTS=1`
   - `DEMO_VIEWER_PASSWORD` (optional; the default is public anyway)
4. **Deploy** from the Vercel dashboard, or with `vercel --prod`.
5. **GitHub.** Add the repository variable `APP_URL` (the `https://` address of the deployment) and the
   repository secret `TICK_SECRET` (the same value as on Vercel). Run the "Scheduled tick" workflow once
   with `workflow_dispatch`, and check that it succeeds.
6. **Check.** `curl -s https://<host>/api/health` should return `{"status":"ok","database":"ok"}`. Sign in as
   the demo viewer, and as the operator.

## Limitations

- **No outbox dispatcher.** The `candidate.decision` message is recorded in the `outbox` table. Nothing
  sends it, and nothing sends email. A dispatcher would read unsent rows and mark them sent.
- **No parallel branches.** A run waits for one step at a time. `Branch` chooses a path. It does not fork.
- **Handlers must be idempotent.** The engine does not make external side effects exactly-once.
- **Serverless timing is coarse.** Timers, retries and recovery wait for the next tick. See Deploying.
- **Rate limits are approximate.** They are fixed one-minute windows in PostgreSQL. A client can use up to
  twice the limit across a window boundary.
- **Trusting forwarded headers is a deployment decision.** Enable `TRUST_PROXY_HEADERS` only behind a proxy you
  control, and do not publish the API port.
- **The benchmark is one laptop** with PostgreSQL in Docker. It measures the engine's claim and commit path
  with no-op steps. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md).
- **The web console has no automated browser tests.** It is type-checked, built, and exercised through the
  API by `make e2e`. Its accessibility follows from its structure (labels, headings, table captions, a skip
  link, visible focus). It has not been audited with an accessibility tool.
- **The deployed check is narrower than the local one.** `python3 scripts/e2e.py --base <url> --serverless`
  passed 16 of 16 against the live demo. It skips cancelling a running step and killing a worker, which need a
  long-running worker; `make e2e` covers both locally.
- **One database, one region.** Backups and restores are the database provider's.

## Repository layout

| Path | Contents |
|---|---|
| `backend/engine/` | Workflow definitions, the runtime (claims, commits, retries, timers, signals), the worker, the benchmark |
| `backend/workflows/` | The candidate pipeline, the fault-injection workflow, the benchmark chain |
| `backend/api/` | REST views, session sign-in, roles, rate limits, the dashboard and the tick endpoint |
| `backend/accounts/` | Roles, and the `seed` and `bootstrap` commands |
| `backend/tests/` | The test suite |
| `web/` | The React, TypeScript and Vite console, plus `Dockerfile` and `nginx.conf` |
| `api/index.py`, `vercel.json`, `requirements.txt` | Vercel deployment |
| `scripts/` | `e2e.py` (end-to-end check) and `make_env.py` (creates `.env`) |
| `.github/workflows/` | CI (`ci.yml`) and the scheduled tick (`tick.yml`) |
| `docs/` | [DESIGN.md](docs/DESIGN.md) (decisions and trade-offs) and [BENCHMARKS.md](docs/BENCHMARKS.md) (measured numbers) |
