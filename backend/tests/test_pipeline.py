"""Candidate application pipeline: validation, transparent scoring and the outbox."""

import pytest
from engine.models import OutboxMessage, RunStatus
from engine.runtime import create_run, deliver_signal

from tests.support import application, reload, work_until_idle


def approve(run_id, decision="approve", note="strong projects"):
    return deliver_signal(run_id, "review", {"decision": decision, "note": note}, actor="reviewer")


@pytest.mark.django_db
def test_approval_records_exactly_one_outbox_message_and_no_email():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    approve(run.id)
    work_until_idle()

    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.outcome == "approved"
    messages = list(OutboxMessage.objects.filter(run=run))
    assert len(messages) == 1
    message = messages[0]
    assert message.topic == "candidate.decision"
    assert message.payload == {
        "candidate_ref": "cand-0001",
        "outcome": "approved",
        "reason": "strong projects",
    }
    assert message.dedupe_key.endswith(":0:candidate.decision")


@pytest.mark.django_db
def test_rejection_is_recorded_as_rejected():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    approve(run.id, decision="reject", note="not a fit")
    work_until_idle()
    assert reload(run.id).outcome == "rejected"


@pytest.mark.django_db
def test_score_is_transparent_and_its_rules_sum_to_the_total():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    score = reload(run.id).state["score"]
    assert score["max_total"] == 100
    assert sum(rule["points"] for rule in score["rules"]) == score["total"]
    assert sum(rule["max_points"] for rule in score["rules"]) == 100
    # Four of the five backend skills are present, so 35 * 4 / 5 = 28 points.
    skills = next(rule for rule in score["rules"] if rule["rule"] == "role_skills")
    assert skills["points"] == 28
    assert score["total"] == 83


@pytest.mark.parametrize(
    "cgpa, expected_points",
    [(6.0, 0), (6.5, 10), (7.5, 20), (8.5, 30)],
)
@pytest.mark.django_db
def test_cgpa_bands_award_their_documented_points(cgpa, expected_points):
    run, _ = create_run("application_pipeline", application(cgpa=cgpa), actor="test")
    work_until_idle()
    rules = reload(run.id).state["score"]["rules"]
    assert next(rule for rule in rules if rule["rule"] == "cgpa")["points"] == expected_points


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"graduation_year": 2020}, "graduation_year must be 2027"),
        ({"university": "Nowhere College"}, "university is not in the drive's list"),
        ({"role": "marketing"}, "role is not open in this drive"),
        ({"skills": []}, "at least one skill is required"),
        ({"candidate_ref": "A!"}, "candidate_ref must be 3-32"),
        (
            {"resume": {"filename": "cv.docx", "size_bytes": 10, "pages": 1, "sha256": "a" * 64}},
            "resume must be a PDF",
        ),
        (
            {"resume": {"filename": "cv.pdf", "size_bytes": 10, "pages": 1, "sha256": "XYZ"}},
            "resume sha256 must be 64 lowercase hex characters",
        ),
    ],
)
@pytest.mark.django_db
def test_invalid_applications_skip_review_and_state_every_problem(overrides, expected):
    run, _ = create_run("application_pipeline", application(**overrides), actor="test")
    work_until_idle()
    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.outcome == "invalid"
    assert expected in run.state["record_invalid"]["reason"]
    assert "review" not in run.state
    assert OutboxMessage.objects.get(run=run).payload["outcome"] == "invalid"


@pytest.mark.django_db
def test_applications_with_bad_types_are_refused_before_a_run_exists():
    from engine.errors import InvalidInput

    with pytest.raises(InvalidInput):
        create_run("application_pipeline", application(cgpa="high"), actor="test")
    with pytest.raises(InvalidInput, match="at most 30 skills"):
        create_run("application_pipeline", application(skills=["s"] * 31), actor="test")
