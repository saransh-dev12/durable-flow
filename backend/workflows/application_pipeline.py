"""Candidate application pipeline for a campus hiring drive.

    validate --valid----> score --> review (signal) --> decide --\
        |                                                        +--> notify --> end
        +--invalid--> record_invalid ----------------------------/

Every decision is a pure function of the submission, so retries and replays give the same result.
Notifications are written to the outbox table. Nothing is sent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.context import StepContext
from engine.definitions import Branch, RetryPolicy, Workflow, step, wait_for_signal
from engine.errors import PermanentError
from engine.registry import register

UNIVERSITIES = (
    "Northfield University",
    "Riverbend Institute",
    "Lakeside College",
    "Hillcrest Tech",
)

SKILLS_BY_ROLE: dict[str, tuple[str, ...]] = {
    "backend": ("python", "sql", "postgresql", "django", "api design"),
    "data": ("python", "sql", "statistics", "pandas", "experimentation"),
    "frontend": ("typescript", "react", "css", "accessibility", "testing"),
    "platform": ("linux", "docker", "ci/cd", "observability", "networking"),
}

DRIVE_GRADUATION_YEAR = 2027
MAX_RESUME_BYTES = 5 * 1024 * 1024
CANDIDATE_REF_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{2,31}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
DECISION_TOPIC = "candidate.decision"

# Transparent scoring. Each rule has a fixed maximum. The maxima sum to 100.
SCORING_RULES = (
    "cgpa: 30 if >= 8.5, 20 if >= 7.5, 10 if >= 6.5, else 0 (max 30)",
    "role_skills: 35 * (matched role skills / role skill count) (max 35)",
    "resume_length: 15 if 1-2 pages, 8 if 3 pages, else 0 (max 15)",
    "skill_breadth: 10 if >= 6 distinct skills, 6 if >= 4, 3 if >= 2, else 0 (max 10)",
    "resume_size: 10 if <= 1 MiB, 5 if <= 5 MiB, else 0 (max 10)",
)


@dataclass(frozen=True)
class ResumeMeta:
    filename: str
    size_bytes: int
    pages: int
    sha256: str


@dataclass(frozen=True)
class ApplicationSubmission:
    candidate_ref: str
    university: str
    role: str
    graduation_year: int
    cgpa: float
    skills: list[str]
    resume: ResumeMeta

    def __post_init__(self) -> None:
        if len(self.skills) > 30:
            raise ValueError("at most 30 skills may be listed")
        if len(self.university) > 120 or len(self.role) > 60:
            raise ValueError("university and role must be at most 120 and 60 characters")


@dataclass(frozen=True)
class Validation:
    valid: bool
    problems: list[str]


@dataclass(frozen=True)
class RuleResult:
    rule: str
    points: int
    max_points: int
    detail: str


@dataclass(frozen=True)
class Score:
    total: int
    max_total: int
    rules: list[RuleResult]


@dataclass(frozen=True)
class ReviewDecision:
    decision: str
    note: str = ""

    def __post_init__(self) -> None:
        if self.decision not in ("approve", "reject"):
            raise ValueError("decision must be 'approve' or 'reject'")
        if len(self.note) > 500:
            raise ValueError("note must be at most 500 characters")


@dataclass(frozen=True)
class Verdict:
    outcome: str
    reason: str


@dataclass(frozen=True)
class Notification:
    candidate_ref: str
    outcome: str
    topic: str


def validate(ctx: StepContext, submission: ApplicationSubmission) -> Validation:
    problems: list[str] = []
    if not CANDIDATE_REF_PATTERN.match(submission.candidate_ref):
        problems.append("candidate_ref must be 3-32 lowercase letters, digits or hyphens")
    if submission.university not in UNIVERSITIES:
        problems.append("university is not in the drive's list")
    if submission.role not in SKILLS_BY_ROLE:
        problems.append("role is not open in this drive")
    if submission.graduation_year != DRIVE_GRADUATION_YEAR:
        problems.append(f"graduation_year must be {DRIVE_GRADUATION_YEAR}")
    if not 0 <= submission.cgpa <= 10:
        problems.append("cgpa must be between 0 and 10")
    cleaned = [skill.strip() for skill in submission.skills]
    if not cleaned:
        problems.append("at least one skill is required")
    if any(not skill or len(skill) > 40 for skill in cleaned):
        problems.append("each skill must be non-empty and at most 40 characters")
    resume = submission.resume
    if not resume.filename.lower().endswith(".pdf"):
        problems.append("resume must be a PDF")
    if not 0 < resume.size_bytes <= MAX_RESUME_BYTES:
        problems.append("resume must be between 1 byte and 5 MiB")
    if not 1 <= resume.pages <= 10:
        problems.append("resume must have between 1 and 10 pages")
    if not SHA256_PATTERN.match(resume.sha256):
        problems.append("resume sha256 must be 64 lowercase hex characters")
    return Validation(valid=not problems, problems=problems)


def score(ctx: StepContext, validation: Validation) -> Score:
    if not validation.valid:
        raise PermanentError("score requires a valid submission")
    submission = ctx.input
    skills = {skill.strip().lower() for skill in submission.skills}
    required = SKILLS_BY_ROLE[submission.role]
    matched = sorted(skills & set(required))

    rules: list[RuleResult] = []
    cgpa = submission.cgpa
    cgpa_points = 30 if cgpa >= 8.5 else 20 if cgpa >= 7.5 else 10 if cgpa >= 6.5 else 0
    rules.append(RuleResult("cgpa", cgpa_points, 30, f"cgpa {cgpa:.2f}"))

    skill_points = round(35 * len(matched) / len(required))
    rules.append(
        RuleResult(
            "role_skills",
            skill_points,
            35,
            f"{len(matched)} of {len(required)} role skills: {', '.join(matched) or 'none'}",
        )
    )

    pages = submission.resume.pages
    page_points = 15 if pages <= 2 else 8 if pages == 3 else 0
    rules.append(RuleResult("resume_length", page_points, 15, f"{pages} page(s)"))

    breadth = len(skills)
    breadth_points = 10 if breadth >= 6 else 6 if breadth >= 4 else 3 if breadth >= 2 else 0
    rules.append(RuleResult("skill_breadth", breadth_points, 10, f"{breadth} distinct skills"))

    size = submission.resume.size_bytes
    size_points = 10 if size <= 1024 * 1024 else 5 if size <= MAX_RESUME_BYTES else 0
    rules.append(RuleResult("resume_size", size_points, 10, f"{size} bytes"))

    return Score(
        total=sum(rule.points for rule in rules),
        max_total=sum(rule.max_points for rule in rules),
        rules=rules,
    )


def record_invalid(ctx: StepContext, validation: Validation) -> Verdict:
    return Verdict(outcome="invalid", reason="; ".join(validation.problems)[:500])


def decide(ctx: StepContext, review: ReviewDecision) -> Verdict:
    outcome = "approved" if review.decision == "approve" else "rejected"
    return Verdict(outcome=outcome, reason=review.note)


def notify(ctx: StepContext, verdict: Verdict) -> Notification:
    candidate_ref = ctx.input.candidate_ref
    ctx.emit(
        DECISION_TOPIC,
        {"candidate_ref": candidate_ref, "outcome": verdict.outcome, "reason": verdict.reason},
    )
    return Notification(candidate_ref=candidate_ref, outcome=verdict.outcome, topic=DECISION_TOPIC)


def _route_on_validity(validation: Validation) -> str:
    return "valid" if validation.valid else "invalid"


APPLICATION_PIPELINE = register(
    Workflow(
        name="application_pipeline",
        version=1,
        description="Candidate application for the campus hiring drive.",
        input_type=ApplicationSubmission,
        start="validate",
        steps=(
            step(
                "validate",
                validate,
                next=Branch(
                    choose=_route_on_validity,
                    cases={"valid": "score", "invalid": "record_invalid"},
                ),
                retry=RetryPolicy(max_attempts=3),
            ),
            step("score", score, next="review"),
            wait_for_signal("review", "review", next="decide"),
            step("decide", decide, next="notify"),
            step("record_invalid", record_invalid, next="notify"),
            step("notify", notify, next=None, retry=RetryPolicy(max_attempts=5)),
        ),
        signals={"review": ReviewDecision},
        labels=lambda submission: {
            "university": submission.university,
            "role": submission.role,
            "candidate_ref": submission.candidate_ref,
        },
    )
)
