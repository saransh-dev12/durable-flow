"""Accounts, demo data and the two management commands that run the engine."""

import json
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from engine.models import Run, RunStatus
from engine.runtime import create_run
from workflows.demo import build_submission


@pytest.mark.django_db
def test_seed_creates_roles_and_is_safe_to_rerun():
    call_command("seed", verbosity=0)
    call_command("seed", verbosity=0)
    users = get_user_model().objects.all()
    assert sorted(users.values_list("username", flat=True)) == ["demo-viewer", "operator"]
    operator = users.get(username="operator")
    assert operator.groups.filter(name="operator").exists()
    assert not operator.groups.filter(name="viewer").exists()


@pytest.mark.django_db
def test_seed_refuses_a_short_operator_password(monkeypatch):
    monkeypatch.setenv("OPERATOR_PASSWORD", "short")
    with pytest.raises(CommandError, match="at least 12"):
        call_command("seed", verbosity=0)


@pytest.mark.django_db
def test_bootstrap_loads_demo_applications_once_however_often_it_runs():
    call_command("bootstrap", demo_applications=12, verbosity=0)
    call_command("bootstrap", demo_applications=12, verbosity=0)
    assert Run.objects.filter(workflow="application_pipeline").count() == 12


def test_demo_submissions_are_deterministic_and_every_ninth_is_invalid():
    assert build_submission(3) == build_submission(3)
    years = [build_submission(index)["graduation_year"] for index in range(1, 19)]
    assert years.count(2027) == 16
    assert years[8] == 2024 and years[17] == 2024


@pytest.mark.django_db
def test_worker_command_drains_until_idle_and_prints_stats():
    create_run("bench_chain", {})
    out = StringIO()
    call_command("worker", "--until-idle", "0.2", "--worker-id", "cmd-test", stdout=out)
    stats = json.loads(out.getvalue().strip().splitlines()[-1])
    assert stats["claimed"] == 3
    assert stats["outcomes"] == {"advanced": 2, "completed": 1}
    assert Run.objects.get().status == RunStatus.SUCCEEDED


@pytest.mark.django_db
def test_tick_command_runs_bounded_work_and_prints_stats():
    from engine.runtime import create_run

    create_run("bench_chain", {})
    out = StringIO()
    call_command("tick", "--budget", "5", "--max-tasks", "2", stdout=out)
    stats = json.loads(out.getvalue().strip().splitlines()[-1])
    assert stats["claimed"] == 2  # the task limit stops the tick before the run finishes
    assert Run.objects.get().status == RunStatus.QUEUED
