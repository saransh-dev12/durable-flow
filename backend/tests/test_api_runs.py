"""Run endpoints: create, inspect, page history, signal, cancel, replay, filter and dashboard."""

import uuid

import pytest
from engine.runtime import create_run, deliver_signal
from rest_framework.test import APIClient  # noqa: F401 - type context for fixtures

from tests.support import application, work_until_idle


def create_application(**overrides):
    run, _ = create_run("application_pipeline", application(**overrides), actor="setup")
    return run


@pytest.mark.django_db
def test_operator_creates_runs_and_retries_are_idempotent(operator):
    body = {"workflow": "bench_chain", "input": {"tag": "api"}}
    first = operator.post("/api/runs", body, format="json", HTTP_IDEMPOTENCY_KEY="api-1")
    assert first.status_code == 201
    assert first.json()["replayed"] is False
    assert first.json()["status"] == "queued"

    second = operator.post("/api/runs", body, format="json", HTTP_IDEMPOTENCY_KEY="api-1")
    assert second.status_code == 200
    assert second.json()["replayed"] is True
    assert second.json()["id"] == first.json()["id"]

    other = {"workflow": "bench_chain", "input": {"tag": "other"}}
    conflict = operator.post("/api/runs", other, format="json", HTTP_IDEMPOTENCY_KEY="api-1")
    assert conflict.status_code == 409
    assert "different request body" in conflict.json()["detail"]


@pytest.mark.django_db
def test_bad_create_requests_are_400_with_a_reason(operator):
    response = operator.post("/api/runs", {"input": {}}, format="json")
    assert response.status_code == 400
    response = operator.post("/api/runs", {"workflow": "nope"}, format="json")
    assert response.status_code == 400
    assert "nope" in response.json()["detail"]
    response = operator.post(
        "/api/runs", {"workflow": "bench_chain", "input": {"tag": 3}}, format="json"
    )
    assert response.status_code == 400
    too_long = "k" * 201
    response = operator.post(
        "/api/runs",
        {"workflow": "bench_chain", "input": {}},
        format="json",
        HTTP_IDEMPOTENCY_KEY=too_long,
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_run_detail_exposes_tasks_attempts_and_state(viewer):
    run, _ = create_run("bench_chain", {})
    work_until_idle()
    body = viewer.get(f"/api/runs/{run.id}").json()
    assert body["status"] == "succeeded"
    assert body["state"]["three"] == {"index": 3}
    assert [task["step"] for task in body["tasks"]] == ["one", "two", "three"]
    assert [attempt["outcome"] for attempt in body["attempts"]] == ["succeeded"] * 3
    assert body["event_seq"] == 11


@pytest.mark.django_db
def test_events_endpoint_pages_by_sequence_number(viewer):
    run, _ = create_run("bench_chain", {})
    work_until_idle()
    first = viewer.get(f"/api/runs/{run.id}/events", {"after": 0, "limit": 4}).json()
    assert [event["seq"] for event in first["events"]] == [1, 2, 3, 4]
    assert first["next_after"] == 4

    second = viewer.get(f"/api/runs/{run.id}/events", {"after": first["next_after"]}).json()
    assert [event["seq"] for event in second["events"]] == list(range(5, 12))
    assert second["next_after"] == 11

    empty = viewer.get(f"/api/runs/{run.id}/events", {"after": 11}).json()
    assert empty == {"events": [], "next_after": 11}


@pytest.mark.django_db
def test_operator_approves_over_http_and_viewers_cannot(operator, viewer):
    run = create_application()
    work_until_idle()
    body = {"decision": "approve", "note": "strong"}
    assert viewer.post(f"/api/runs/{run.id}/signals/review", body, format="json").status_code == 403

    response = operator.post(f"/api/runs/{run.id}/signals/review", body, format="json")
    assert response.status_code == 202
    assert response.json() == {"status": "accepted", "signal": "review"}
    work_until_idle()
    assert operator.get(f"/api/runs/{run.id}").json()["outcome"] == "approved"


@pytest.mark.django_db
def test_signal_errors_map_to_http_statuses(operator):
    run = create_application()
    work_until_idle()
    unknown = operator.post(f"/api/runs/{run.id}/signals/nope", {}, format="json")
    assert unknown.status_code == 400
    bad = operator.post(f"/api/runs/{run.id}/signals/review", {"decision": "maybe"}, format="json")
    assert bad.status_code == 400
    deliver_signal(run.id, "review", {"decision": "approve"}, actor="setup")
    late = operator.post(
        f"/api/runs/{run.id}/signals/review", {"decision": "reject"}, format="json"
    )
    assert late.status_code == 409


@pytest.mark.django_db
def test_operator_cancels_a_run_and_viewers_cannot(operator, viewer):
    run = create_application()
    work_until_idle()
    assert viewer.post(f"/api/runs/{run.id}/cancel", {}, format="json").status_code == 403
    response = operator.post(f"/api/runs/{run.id}/cancel", {}, format="json")
    assert response.status_code == 200
    assert response.json() == {"status": "cancelled"}
    assert operator.get(f"/api/runs/{run.id}").json()["status"] == "cancelled"


@pytest.mark.django_db
def test_replay_is_accepted_only_for_dead_lettered_runs(operator):
    dead, _ = create_run("test_retry_probe", {"permanent": True})
    work_until_idle()
    response = operator.post(f"/api/runs/{dead.id}/replay", {}, format="json")
    assert response.status_code == 202
    assert response.json() == {"status": "queued"}

    done, _ = create_run("bench_chain", {})
    work_until_idle()
    assert operator.post(f"/api/runs/{done.id}/replay", {}, format="json").status_code == 409


@pytest.mark.django_db
def test_unknown_runs_are_404(operator, viewer):
    missing = uuid.uuid4()
    assert viewer.get(f"/api/runs/{missing}").status_code == 404
    assert viewer.get(f"/api/runs/{missing}/events").status_code == 404
    assert operator.post(f"/api/runs/{missing}/cancel", {}, format="json").status_code == 404


@pytest.mark.django_db
def test_run_list_filters_and_paging(viewer):
    create_application(candidate_ref="cand-alpha", university="Northfield University")
    create_application(candidate_ref="cand-beta", university="Lakeside College", role="data")
    create_application(candidate_ref="cand-gamma", university="Lakeside College")
    work_until_idle()

    def ids(params):
        body = viewer.get("/api/runs", params).json()
        return body["count"], sorted(r["labels"]["candidate_ref"] for r in body["results"])

    assert ids({"university": "Lakeside College"}) == (2, ["cand-beta", "cand-gamma"])
    assert ids({"role": "data"}) == (1, ["cand-beta"])
    assert ids({"q": "ALPHA"}) == (1, ["cand-alpha"])
    assert ids({"stage": "review"}) == (3, ["cand-alpha", "cand-beta", "cand-gamma"])
    assert ids({"status": "succeeded"}) == (0, [])
    assert ids({"status": "waiting,queued"})[0] == 3

    page = viewer.get("/api/runs", {"limit": 2, "offset": 1}).json()
    assert page["count"] == 3 and page["limit"] == 2 and len(page["results"]) == 2
    for params in ({"limit": 0}, {"limit": "many"}, {"offset": -1}):
        assert viewer.get("/api/runs", params).status_code == 400


@pytest.mark.django_db
def test_pipeline_dashboard_counts_by_university_role_and_stage(viewer):
    approved = create_application(candidate_ref="cand-1", university="Northfield University")
    create_application(candidate_ref="cand-2", university="Northfield University", role="data")
    invalid = create_application(
        candidate_ref="cand-3", university="Lakeside College", graduation_year=2020
    )
    rejected = create_application(
        candidate_ref="cand-4", university="Hillcrest Tech", role="frontend"
    )
    work_until_idle()
    deliver_signal(approved.id, "review", {"decision": "approve"}, actor="setup")
    deliver_signal(rejected.id, "review", {"decision": "reject"}, actor="setup")
    work_until_idle()
    assert invalid.id is not None

    body = viewer.get("/api/dashboard/pipeline").json()
    assert body["total"] == 4
    assert body["by_university"] == [
        {
            "key": "Hillcrest Tech",
            "total": 1,
            "stages": {"rejected": 1},
        },
        {
            "key": "Lakeside College",
            "total": 1,
            "stages": {"invalid": 1},
        },
        {
            "key": "Northfield University",
            "total": 2,
            "stages": {"approved": 1, "review": 1},
        },
    ]
    assert [row["key"] for row in body["by_role"]] == ["backend", "data", "frontend"]
    assert {row["stage"]: row["total"] for row in body["by_stage"]} == {
        "approved": 1,
        "review": 1,
        "invalid": 1,
        "rejected": 1,
    }
    assert "review" in body["stages"] and "dead_lettered" in body["stages"]


@pytest.mark.django_db
def test_workflows_are_listed_with_their_graph(viewer):
    names = {w["name"]: w for w in viewer.get("/api/workflows").json()["workflows"]}
    assert {"application_pipeline", "bench_chain", "fault_demo"} <= set(names)
    steps = [step["name"] for step in names["application_pipeline"]["steps"]]
    assert steps == ["validate", "score", "review", "decide", "record_invalid", "notify"]
    assert names["application_pipeline"]["signals"] == {"review": "ReviewDecision"}
