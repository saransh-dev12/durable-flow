#!/usr/bin/env python3
"""End-to-end check of a running stack, through the web proxy by default.

Covers sign-in and roles, idempotent run creation, the candidate pipeline with a reviewer decision,
transient failures retried to success, dead-lettering and manual replay, cancellation, a worker
killed mid-step (lease-expiry recovery), the dashboard counts and the tick endpoint.

Start the stack first (README.md). The operator password and the tick secret are read from .env
and are never printed. The demo viewer's credentials come from the public sign-in config, as on
the login page. Standard library only.

    python3 scripts/e2e.py                                  # through http://127.0.0.1:8080
    python3 scripts/e2e.py --base http://127.0.0.1:8000     # the API directly
    python3 scripts/e2e.py --skip-kill                      # no docker commands
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


class E2EError(AssertionError):
    """A check that did not hold. The message says what was expected."""


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise E2EError(message)


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            values[key.strip()] = value.strip().strip("\"'")
    return values


def parse_body(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw.decode(errors="replace")


class Session:
    """A browser-like client with its own cookie jar. Unsafe methods send the CSRF token."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def cookie(self, name: str) -> str | None:
        return next((cookie.value for cookie in self.jar if cookie.name == name), None)

    def csrf_token(self) -> str | None:
        # The name depends on whether the deployment may be embedded (EMBEDDED_COOKIES).
        return self.cookie("__Host-csrftoken") or self.cookie("csrftoken")

    def call(
        self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None
    ) -> tuple[int, Any]:
        request_headers = {"Accept": "application/json", **(headers or {})}
        # Browsers send Origin on writes; Django's CSRF check needs it over HTTPS.
        request_headers.setdefault("Origin", self.base)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            request_headers["Content-Type"] = "application/json"
        if method != "GET":
            if self.csrf_token() is None:
                self.call("GET", "/api/auth/csrf")
            token = self.csrf_token()
            if token is not None:
                request_headers["X-CSRFToken"] = token
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=request_headers
        )
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.status, parse_body(response.read())
        except urllib.error.HTTPError as error:
            return error.code, parse_body(error.read())

    def get(self, path: str) -> tuple[int, Any]:
        return self.call("GET", path)

    def post(
        self, path: str, body: Any = None, headers: dict[str, str] | None = None
    ) -> tuple[int, Any]:
        return self.call("POST", path, {} if body is None else body, headers)

    def sign_in(self, username: str, password: str) -> dict[str, Any]:
        status, body = self.post("/api/auth/login", {"username": username, "password": password})
        expect(status == 200, f"sign-in as {username!r} returned HTTP {status}")
        return body["user"]


class Report:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, name: str, detail: str = "") -> None:
        self.passed += 1
        print(f"PASS  {name}" + (f" ({detail})" if detail else ""), flush=True)


def detail(session: Session, run_id: str) -> dict[str, Any]:
    status, body = session.get(f"/api/runs/{run_id}")
    expect(status == 200, f"GET run {run_id} returned HTTP {status}")
    return body


def create(session: Session, workflow: str, payload: Any, key: str | None = None) -> dict[str, Any]:
    headers = {"Idempotency-Key": key or uuid.uuid4().hex}
    status, body = session.post("/api/runs", {"workflow": workflow, "input": payload}, headers)
    expect(status == 201, f"creating a {workflow} run returned HTTP {status}: {body}")
    return body


def wait_for(description: str, check: Callable[[], Any], timeout: float) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise E2EError(f"timed out after {timeout:.0f} s waiting for {description}")
        time.sleep(0.5)


def wait_for_status(
    session: Session, run_id: str, status: str, timeout: float = 60.0
) -> dict[str, Any]:
    def check() -> dict[str, Any] | None:
        current = detail(session, run_id)
        return current if current["status"] == status else None

    return wait_for(f"status {status!r}", check, timeout)


def wait_at_step(
    session: Session, run_id: str, status: str, step: str, timeout: float = 60.0
) -> dict[str, Any]:
    def check() -> dict[str, Any] | None:
        current = detail(session, run_id)
        return current if current["status"] == status and current["current_step"] == step else None

    return wait_for(f"{step!r} to be {status}", check, timeout)


def attempts_of(run: dict[str, Any], step: str) -> list[dict[str, Any]]:
    names = {task["id"]: task["step"] for task in run["tasks"]}
    return [attempt for attempt in run["attempts"] if names.get(attempt["task_id"]) == step]


def hanging_owner(session: Session, run_id: str) -> str | None:
    """The worker holding the first attempt of the flaky step, once that attempt is running."""
    current = detail(session, run_id)
    for task in current["tasks"]:
        if (
            task["step"] == "flaky"
            and task["status"] == "claimed"
            and task["attempts"] == 1
            and task["lease_owner"]
        ):
            return task["lease_owner"]
    return None


def application(candidate_ref: str, graduation_year: int = 2027) -> dict[str, Any]:
    return {
        "candidate_ref": candidate_ref,
        "university": "Northfield University",
        "role": "backend",
        "graduation_year": graduation_year,
        "cgpa": 8.4,
        "skills": ["python", "sql", "django", "postgresql", "docker", "linux"],
        "resume": {"filename": "cv.pdf", "size_bytes": 800_000, "pages": 2, "sha256": "a" * 64},
    }


def run_docker(args: list[str]) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise E2EError(f"docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def container_for(worker_id: str) -> str:
    """Workers name themselves hostname:pid, and a container's hostname is its short ID."""
    host = worker_id.split(":", 1)[0]
    for container_id in run_docker(["ps", "-q", "--filter", "name=durable-flow-worker"]).split():
        if run_docker(["inspect", "-f", "{{.Config.Hostname}}", container_id]).strip() == host:
            return container_id
    raise E2EError(f"no running worker container has hostname {host!r}")


def scenario_access(base: str, env: dict[str, str], report: Report) -> tuple[Session, Session]:
    anon = Session(base)
    status, health = anon.get("/api/health")
    expect(
        status == 200 and health.get("database") == "ok", f"health returned HTTP {status}: {health}"
    )
    report.ok("health reports the database as reachable")

    status, _ = anon.get("/api/runs")
    expect(status == 401, f"anonymous GET /api/runs returned HTTP {status}, expected 401")
    report.ok("anonymous reads are refused", "HTTP 401")

    status, config = anon.get("/api/auth/config")
    expect(
        status == 200 and config.get("demo_viewer"),
        "the sign-in config does not list the demo viewer",
    )
    demo = config["demo_viewer"]

    viewer = Session(base)
    user = viewer.sign_in(demo["username"], demo["password"])
    expect(user["role"] == "viewer", f"demo viewer signed in with role {user['role']!r}")
    report.ok("demo viewer signs in", f"role {user['role']}")

    operator = Session(base)
    password = env.get("OPERATOR_PASSWORD", "")
    expect(password != "", "OPERATOR_PASSWORD is not set in .env")
    user = operator.sign_in("operator", password)
    expect(user["role"] == "operator", f"operator signed in with role {user['role']!r}")
    report.ok("operator signs in", f"role {user['role']}")

    status, _ = viewer.get("/api/runs")
    expect(status == 200, f"viewer GET /api/runs returned HTTP {status}")
    status, body = viewer.post("/api/runs", {"workflow": "fault_demo", "input": {"mode": "ok"}})
    expect(status == 403, f"viewer POST /api/runs returned HTTP {status}, expected 403: {body}")
    report.ok("viewer may read but not start runs", "HTTP 403 on write")
    return viewer, operator


def scenario_pipeline(operator: Session, viewer: Session, report: Report) -> None:
    candidate = f"cand-e2e-{uuid.uuid4().hex[:8]}"
    key = uuid.uuid4().hex
    first = create(operator, "application_pipeline", application(candidate), key)
    run_id = first["id"]

    status, again = operator.post(
        "/api/runs",
        {"workflow": "application_pipeline", "input": application(candidate)},
        {"Idempotency-Key": key},
    )
    expect(
        status == 200 and again.get("replayed") is True and again["id"] == run_id,
        f"repeating a key returned HTTP {status} replayed={again.get('replayed')}",
    )
    status, _ = operator.post(
        "/api/runs",
        {"workflow": "application_pipeline", "input": application(candidate + "-other")},
        {"Idempotency-Key": key},
    )
    expect(status == 409, f"same key with a different payload returned HTTP {status}, expected 409")
    report.ok("idempotency key returns the same run and refuses a different payload")

    wait_at_step(operator, run_id, "waiting", "review")
    status, _ = operator.post(
        f"/api/runs/{run_id}/signals/review", {"decision": "approve", "note": "e2e"}
    )
    expect(status == 202, f"approving the review returned HTTP {status}")
    done = wait_for_status(operator, run_id, "succeeded")
    expect(
        done["outcome"] == "approved",
        f"pipeline outcome is {done['outcome']!r}, expected 'approved'",
    )
    topics = [message["topic"] for message in done["outbox"]]
    expect("candidate.decision" in topics, f"outbox topics are {topics}")
    report.ok(
        "pipeline: valid application, approved by a reviewer, notification in the outbox",
        f"run {run_id[:8]}",
    )

    status, seen = viewer.get(f"/api/runs/{run_id}")
    expect(status == 200 and seen["outcome"] == "approved", "viewer cannot read the finished run")
    report.ok("viewer reads the finished run")

    invalid = create(
        operator, "application_pipeline", application(f"cand-e2e-{uuid.uuid4().hex[:8]}", 2024)
    )
    finished = wait_for_status(operator, invalid["id"], "succeeded")
    expect(
        finished["outcome"] == "invalid", f"invalid application outcome is {finished['outcome']!r}"
    )
    report.ok("pipeline: invalid application is recorded without a review", "outcome invalid")


def scenario_transient(operator: Session, report: Report) -> None:
    run = create(
        operator, "fault_demo", {"mode": "transient", "failing_attempts": 2, "sleep_seconds": 0}
    )
    run_id = run["id"]
    waiting = wait_at_step(operator, run_id, "waiting", "await_go", timeout=120)
    flaky = attempts_of(waiting, "flaky")
    outcomes = [attempt["outcome"] for attempt in flaky]
    expect(
        len(flaky) == 3 and outcomes[-1] == "succeeded" and "succeeded" not in outcomes[:-1],
        f"flaky attempts were {outcomes}, expected two failures then a success",
    )
    status, _ = operator.post(f"/api/runs/{run_id}/signals/go", {"note": "e2e"})
    expect(status == 202, f"sending go returned HTTP {status}")
    wait_for_status(operator, run_id, "succeeded")
    report.ok(
        "transient faults are retried until the step succeeds", "3 attempts: 2 failed, 1 succeeded"
    )


def scenario_dead_letter_and_replay(operator: Session, report: Report) -> None:
    run = create(
        operator, "fault_demo", {"mode": "transient", "failing_attempts": 3, "sleep_seconds": 0}
    )
    run_id = run["id"]
    dead = wait_for_status(operator, run_id, "dead_lettered", timeout=120)
    expect(
        len(attempts_of(dead, "flaky")) == 3, "the retry budget was not spent before dead-lettering"
    )
    report.ok("retry budget exhausted: run is dead-lettered", "3 attempts")

    status, _ = operator.post(f"/api/runs/{run_id}/replay")
    expect(status == 202, f"replay returned HTTP {status}")
    wait_at_step(operator, run_id, "waiting", "await_go", timeout=120)
    replayed = detail(operator, run_id)
    flaky = attempts_of(replayed, "flaky")
    expect(
        len(flaky) == 4 and flaky[-1]["outcome"] == "succeeded",
        f"after replay the flaky attempts were {[a['outcome'] for a in flaky]}",
    )
    event_types = {
        event["type"]
        for event in operator.get(f"/api/runs/{run_id}/events?after=0&limit=500")[1]["events"]
    }
    expect(
        {"run.dead_lettered", "run.replayed"} <= event_types,
        "the timeline lacks the dead-letter or replay event",
    )
    operator.post(f"/api/runs/{run_id}/signals/go", {"note": "e2e"})
    wait_for_status(operator, run_id, "succeeded")
    report.ok("replay gives a fresh budget and the run completes", "4th attempt succeeded")


def scenario_permanent(operator: Session, report: Report) -> None:
    run = create(operator, "fault_demo", {"mode": "permanent", "sleep_seconds": 0})
    dead = wait_for_status(operator, run["id"], "dead_lettered", timeout=60)
    expect(len(attempts_of(dead, "flaky")) == 1, "a permanent error was retried")
    report.ok("permanent error is dead-lettered on the first attempt")


def scenario_cancel_waiting(operator: Session, report: Report) -> None:
    run = create(operator, "application_pipeline", application(f"cand-e2e-{uuid.uuid4().hex[:8]}"))
    run_id = run["id"]
    wait_at_step(operator, run_id, "waiting", "review")
    status, _ = operator.post(f"/api/runs/{run_id}/cancel")
    expect(status == 200, f"cancel returned HTTP {status}")
    wait_for_status(operator, run_id, "cancelled", timeout=60)
    report.ok("cancelling a run that waits for review ends it as cancelled")


def scenario_cancel(operator: Session, report: Report) -> None:
    run = create(
        operator,
        "fault_demo",
        {"mode": "hang", "hang_attempts": 1, "hold_seconds": 60, "sleep_seconds": 0},
    )
    run_id = run["id"]
    wait_for("the hanging step to start", lambda: hanging_owner(operator, run_id), 60)
    status, _ = operator.post(f"/api/runs/{run_id}/cancel")
    expect(status == 200, f"cancel returned HTTP {status}")
    cancelled = wait_for_status(operator, run_id, "cancelled", timeout=60)
    expect(cancelled["cancel_requested"] is True, "the run does not record the cancel request")
    report.ok("cancelling a running step ends the run as cancelled")


def scenario_worker_killed(operator: Session, report: Report) -> None:
    run = create(
        operator,
        "fault_demo",
        {"mode": "hang", "hang_attempts": 1, "hold_seconds": 60, "sleep_seconds": 0},
    )
    run_id = run["id"]
    owner = wait_for(
        "a worker to start the hanging step", lambda: hanging_owner(operator, run_id), 60
    )
    container = container_for(owner)
    try:
        run_docker(["kill", "-s", "KILL", container])
        waiting = wait_at_step(operator, run_id, "waiting", "await_go", timeout=150)
        flaky = attempts_of(waiting, "flaky")
        expect(len(flaky) >= 2, f"only {len(flaky)} flaky attempt(s) after the kill")
        expect(
            flaky[0]["outcome"] == "lease_expired",
            f"killed attempt outcome is {flaky[0]['outcome']!r}",
        )
        expect(
            flaky[1]["outcome"] == "succeeded",
            f"recovery attempt outcome is {flaky[1]['outcome']!r}",
        )
        expect(flaky[1]["worker_id"] != owner, "the recovery attempt ran on the killed worker")
        status, _ = operator.post(f"/api/runs/{run_id}/signals/go", {"note": "e2e"})
        expect(status == 202, f"sending go returned HTTP {status}")
        wait_for_status(operator, run_id, "succeeded")
    finally:
        run_docker(["start", container])
    report.ok(
        "worker killed mid-step: lease expired and another worker finished the run", "SIGKILL"
    )


def scenario_dashboard(viewer: Session, report: Report) -> None:
    status, dashboard = viewer.get("/api/dashboard/pipeline")
    expect(status == 200, f"dashboard returned HTTP {status}")
    total = dashboard["total"]
    expect(total >= 3, f"dashboard total is {total}")
    for name in ("by_university", "by_role"):
        expect(
            sum(group["total"] for group in dashboard[name]) == total,
            f"{name} does not add up to {total}",
        )
    expect(
        sum(row["total"] for row in dashboard["by_stage"]) == total,
        f"by_stage does not add up to {total}",
    )
    report.ok("dashboard counts add up by university, role and stage", f"total {total}")


def scenario_tick(base: str, env: dict[str, str], report: Report) -> None:
    secret = env.get("TICK_SECRET", "")
    expect(secret != "", "TICK_SECRET is not set in .env")
    anon = Session(base)
    status, _ = anon.post("/api/tick", {}, {"Authorization": "Bearer not-the-secret"})
    expect(status == 401, f"tick with a wrong token returned HTTP {status}, expected 401")
    status, body = anon.post("/api/tick", {}, {"Authorization": f"Bearer {secret}"})
    expect(status == 200, f"tick with the right token returned HTTP {status}: {body}")
    report.ok("tick endpoint: wrong token refused, right token accepted")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", default="http://127.0.0.1:8080", help="web proxy or API base URL")
    parser.add_argument(
        "--env", default=str(ROOT / ".env"), help="file with OPERATOR_PASSWORD and TICK_SECRET"
    )
    parser.add_argument("--skip-kill", action="store_true", help="skip the docker kill scenario")
    parser.add_argument(
        "--serverless",
        action="store_true",
        help="no long-running worker: cancel a waiting run and skip the docker kill scenario",
    )
    args = parser.parse_args()

    env = read_env(Path(args.env))
    report = Report()
    started = time.monotonic()
    try:
        viewer, operator = scenario_access(args.base, env, report)
        scenario_pipeline(operator, viewer, report)
        scenario_transient(operator, report)
        scenario_dead_letter_and_replay(operator, report)
        scenario_permanent(operator, report)
        if args.serverless:
            scenario_cancel_waiting(operator, report)
        else:
            scenario_cancel(operator, report)
        if not (args.skip_kill or args.serverless):
            scenario_worker_killed(operator, report)
        scenario_dashboard(viewer, report)
        scenario_tick(args.base, env, report)
    except (
        E2EError,
        urllib.error.URLError,
        subprocess.SubprocessError,
        OSError,
        KeyError,
    ) as error:
        print(f"FAIL  {error}", flush=True)
        print(f"{report.passed} checks passed before the failure", flush=True)
        return 1
    print(f"{report.passed} checks passed in {time.monotonic() - started:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
