# Benchmarks

Every number in this file was produced by `manage.py bench`, on the machine described below. Each run
wrote a JSON file, named in its section, and the tables are computed from those files. Nothing here is
estimated. When engine code changes, run `make bench` again and add a section; do not edit the numbers
by hand.

## What is measured

- Each measurement runs **500 runs** of a three-step chain (`bench_chain`: one, then two, then three),
  which is **1,500 tasks**. N worker processes (`manage.py worker`, one OS process each) start at the same
  moment against the same PostgreSQL database and drain the queue.
- **Tasks per second** is the number of succeeded tasks divided by the span from the first attempt's
  `started_at` to the last attempt's `finished_at`, both stored in the database.
- **Claim latency** is the wall-clock time, measured in the worker with `perf_counter`, of each
  successful `claim_next` call. One call is one transaction that locks the due task and its run and
  returns the claim.
- Each measurement is checked before it counts: every run succeeded, attempts equal claims, no task
  needed a retry, and no stale commit was recorded. All 18 measurements in the two runs below passed
  these checks (`ok: true` in the JSON).
- Each worker count was measured **three times** (`--repeats 3`). The tables show the median of the three
  and the per-repeat values, so the spread is visible.

Handlers are no-ops. The numbers measure the engine's claim and commit path, not business logic.

## Machine and software

| Item | Value |
|---|---|
| CPU | Apple M5, 10 logical CPUs |
| Memory | 16.0 GB |
| OS | macOS 27.0.1, arm64 |
| Python | 3.12.16 |
| uv | 0.13.16 |
| Django | 5.2.20 |
| PostgreSQL | 16.16, `postgres:16-alpine` in a Docker container, published on `127.0.0.1:55434` |

Other containers were running on the same machine during both runs, including idle database containers
of unrelated projects. The database container was the only durable-flow container in run A.
In run B the durable-flow `api`, `web` and `db` containers were also running, and the two `worker`
containers were stopped with `docker compose stop worker` before measuring. Both workers were
restarted afterwards.

## Run B (final code): `make bench`

- Command: `make bench`, which runs
  `uv run python backend/manage.py bench --workers 1 4 8 --runs 500 --repeats 3 --json bench-results/bench.json --markdown bench-results/bench.md`
- Measured at: 2026-12-23 08:22:33 UTC (`measured_at_utc` in `bench-results/bench.json`)
- Engine code: identical to run A (no change under `backend/engine`, `backend/api`, `backend/workflows` or
  `backend/config` between the two runs)

| Workers | Tasks/s, median | Claim p50 ms, median | Claim p95 ms, median | Claim p99 ms, median |
|---:|---:|---:|---:|---:|
| 1 | 101.9 | 3.897 | 6.199 | 11.771 |
| 4 | 406.9 | 4.103 | 5.595 | 7.315 |
| 8 | 536.3 | 6.170 | 8.345 | 16.694 |

Per repeat (tasks/s, then claim p99 ms):

| Workers | Repeat 1 | Repeat 2 | Repeat 3 |
|---:|---|---|---|
| 1 | 89.3 tasks/s, p99 13.540 | 101.9 tasks/s, p99 11.771 | 114.1 tasks/s, p99 6.791 |
| 4 | 400.9 tasks/s, p99 7.568 | 406.9 tasks/s, p99 7.090 | 411.8 tasks/s, p99 7.315 |
| 8 | 536.3 tasks/s, p99 16.694 | 548.0 tasks/s, p99 10.689 | 503.3 tasks/s, p99 43.577 |

## Run A (earlier, same command and parameters)

- Command: `uv run python backend/manage.py bench --workers 1 4 8 --runs 500 --repeats 3 --json bench-results/bench-20261223T080204Z.json --markdown <scratch file>`
- Measured at: 2026-12-23 08:03:43 UTC (`measured_at_utc` in `bench-results/bench-20261223T080204Z.json`)
- Only the database container of this project was running. The compose workers were not started.

| Workers | Tasks/s, median | Claim p50 ms, median | Claim p95 ms, median | Claim p99 ms, median |
|---:|---:|---:|---:|---:|
| 1 | 130.9 | 3.296 | 4.079 | 5.809 |
| 4 | 379.7 | 4.429 | 6.215 | 7.907 |
| 8 | 568.1 | 5.884 | 7.472 | 9.974 |

Per repeat (tasks/s, then claim p99 ms):

| Workers | Repeat 1 | Repeat 2 | Repeat 3 |
|---:|---|---|---|
| 1 | 126.9 tasks/s, p99 7.525 | 130.9 tasks/s, p99 4.912 | 139.2 tasks/s, p99 5.809 |
| 4 | 379.7 tasks/s, p99 7.907 | 365.9 tasks/s, p99 9.501 | 398.5 tasks/s, p99 7.218 |
| 8 | 571.3 tasks/s, p99 9.974 | 568.1 tasks/s, p99 9.910 | 543.1 tasks/s, p99 13.280 |

## Reading the numbers

- Scaling on this machine: in run B, four workers reached 4.0 times the one-worker median throughput,
  and eight workers reached 5.3 times. Run A gave 2.9 and 4.3 times. Adding workers helps, but the
  curve flattens. All workers claim from the same due-task queue, and the cause was not profiled.
- Variance is large between runs. The one-worker median was 130.9 tasks/s in run A and 101.9 in run B,
  although the engine code is the same. Within one run, every repeat was within 12.5 percent of its
  median. Treat differences smaller than that as noise, and compare versions only with several runs of
  each.
- Tail latency is noisy. The claim p99 at eight workers ranged from 10.7 to 43.6 ms across repeats in
  run B. Medians are reported because single repeats are unstable.
- Claim latency rises with the worker count (p50 3.9 ms at one worker, 6.2 ms at eight in run B). The
  cause was not profiled.

## What these numbers do not cover

- One laptop. The database runs in a local Docker container, not on a managed or networked PostgreSQL.
  Neon and Vercel were not measured.
- Workers and the database share one machine, so they compete for CPU.
- No-op handlers. Real steps add their own time, and a step that calls out to other systems is limited by
  those systems, not by the engine.
- No API, web or end-to-end latency was measured here. `make e2e` checks behaviour, not speed.
- The raw JSON files are in `bench-results/`, which is git-ignored. Regenerate them with `make bench`.
