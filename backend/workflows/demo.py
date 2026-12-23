"""Synthetic demo applications for the console. Every reference, resume and hash is generated."""

from __future__ import annotations

import hashlib
import random
from typing import Any

from engine.runtime import create_run

from workflows.application_pipeline import DRIVE_GRADUATION_YEAR, SKILLS_BY_ROLE, UNIVERSITIES

ALL_SKILLS = sorted({skill for skills in SKILLS_BY_ROLE.values() for skill in skills})


def build_submission(index: int) -> dict[str, Any]:
    """Deterministic synthetic submission. Every 9th one is invalid, so the invalid path shows."""
    rng = random.Random(index)
    role = rng.choice(sorted(SKILLS_BY_ROLE))
    skills = rng.sample(ALL_SKILLS, k=rng.randint(2, 7))
    pages = rng.randint(1, 4)
    invalid = index % 9 == 0
    return {
        "candidate_ref": f"demo-{index:04d}",
        "university": rng.choice(UNIVERSITIES),
        "role": role,
        "graduation_year": DRIVE_GRADUATION_YEAR if not invalid else DRIVE_GRADUATION_YEAR - 3,
        "cgpa": round(rng.uniform(6.0, 9.8), 2),
        "skills": skills,
        "resume": {
            "filename": f"demo-{index:04d}.pdf",
            "size_bytes": rng.randint(180_000, 2_400_000),
            "pages": pages,
            "sha256": hashlib.sha256(f"demo-resume-{index}".encode()).hexdigest(),
        },
    }


def seed_demo_applications(count: int) -> int:
    """Create up to ``count`` demo applications. Returns how many were new."""
    created = 0
    for index in range(1, count + 1):
        _, replayed = create_run(
            "application_pipeline",
            build_submission(index),
            idempotency_key=f"demo-application-{index:04d}",
            actor="seed",
        )
        if not replayed:
            created += 1
    return created
