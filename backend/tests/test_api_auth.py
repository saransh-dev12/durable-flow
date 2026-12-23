"""Sign-in, sessions, CSRF, role enforcement, rate limits and the tick endpoint."""

import os

import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings
from engine.models import Run
from engine.runtime import create_run
from rest_framework.test import APIClient

from tests.support import login


@pytest.mark.django_db
def test_anonymous_requests_to_protected_endpoints_get_401():
    client = APIClient()
    assert client.get("/api/runs").status_code == 401
    assert client.get("/api/dashboard/pipeline").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_health_is_open_and_reports_the_database():
    response = APIClient().get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


@pytest.mark.django_db
def test_viewer_reads_but_cannot_write(viewer):
    run, _ = create_run("bench_chain", {})
    assert viewer.get("/api/runs").status_code == 200
    assert viewer.get(f"/api/runs/{run.id}").status_code == 200
    assert viewer.get("/api/auth/me").json()["user"]["role"] == "viewer"

    create = viewer.post("/api/runs", {"workflow": "bench_chain", "input": {}}, format="json")
    assert create.status_code == 403
    assert viewer.post(f"/api/runs/{run.id}/cancel", {}, format="json").status_code == 403


@pytest.mark.django_db
def test_operator_has_the_operator_role(operator):
    assert operator.get("/api/auth/me").json()["user"] == {
        "username": "operator",
        "role": "operator",
    }


@pytest.mark.django_db
def test_wrong_password_is_401_and_opens_no_session(seeded):
    client = APIClient()
    assert login(client, "operator", "not-the-password").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_sign_in_page_config_publishes_the_demo_viewer_but_never_the_operator_password(seeded):
    response = APIClient().get("/api/auth/config")
    assert response.json()["demo_viewer"] == {
        "username": "demo-viewer",
        "password": os.environ["DEMO_VIEWER_PASSWORD"],
        "role": "viewer",
    }
    assert os.environ["OPERATOR_PASSWORD"] not in response.content.decode()


@pytest.mark.django_db
def test_disabled_demo_viewer_is_hidden_and_cannot_sign_in():
    with override_settings(DEMO_VIEWER_ENABLED=False):
        call_command("seed", verbosity=0)
        assert APIClient().get("/api/auth/config").json()["demo_viewer"] is None
        client = APIClient()
        assert login(client, "demo-viewer", os.environ["DEMO_VIEWER_PASSWORD"]).status_code == 401


@pytest.mark.django_db
def test_writes_from_a_signed_in_session_need_the_csrf_token(seeded):
    client = APIClient(enforce_csrf_checks=True)
    client.get("/api/auth/csrf")
    token = client.cookies["csrftoken"].value
    body = {"username": "operator", "password": os.environ["OPERATOR_PASSWORD"]}

    assert client.post("/api/auth/login", body, format="json").status_code == 403  # no token
    assert (
        client.post("/api/auth/login", body, format="json", HTTP_X_CSRFTOKEN=token).status_code
        == 200
    )

    run_body = {"workflow": "bench_chain", "input": {}}
    assert client.post("/api/runs", run_body, format="json").status_code == 403
    token = client.cookies["csrftoken"].value  # login rotates the token
    response = client.post("/api/runs", run_body, format="json", HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 201


@pytest.mark.django_db
def test_logout_ends_the_session(operator):
    operator.get("/api/auth/csrf")
    assert operator.post("/api/auth/logout", {}, format="json").status_code == 200
    assert operator.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_login_attempts_are_rate_limited_per_address(seeded):
    limits = {**settings.RATE_LIMITS_PER_MINUTE, "login": 2}
    with override_settings(RATE_LIMITS_PER_MINUTE=limits):
        client = APIClient()
        statuses = [login(client, "operator", "wrong").status_code for _ in range(3)]
    assert statuses == [401, 401, 429]


@pytest.mark.django_db
def test_anonymous_endpoints_are_rate_limited_per_address():
    limits = {**settings.RATE_LIMITS_PER_MINUTE, "anon": 2}
    with override_settings(RATE_LIMITS_PER_MINUTE=limits):
        client = APIClient()
        statuses = [client.get("/api/health").status_code for _ in range(3)]
    assert statuses == [200, 200, 429]


@pytest.mark.django_db
def test_writes_are_rate_limited_per_user(operator):
    limits = {**settings.RATE_LIMITS_PER_MINUTE, "write": 2}
    body = {"workflow": "bench_chain", "input": {}}
    with override_settings(RATE_LIMITS_PER_MINUTE=limits):
        statuses = [operator.post("/api/runs", body, format="json").status_code for _ in range(3)]
    assert statuses == [201, 201, 429]


@pytest.mark.django_db
def test_reads_are_rate_limited_per_user(viewer):
    limits = {**settings.RATE_LIMITS_PER_MINUTE, "read": 2}
    with override_settings(RATE_LIMITS_PER_MINUTE=limits):
        statuses = [viewer.get("/api/runs").status_code for _ in range(3)]
    assert statuses == [200, 200, 429]


@pytest.mark.django_db
def test_tick_requires_the_bearer_secret():
    client = APIClient()
    assert client.post("/api/tick").status_code == 401
    assert client.post("/api/tick", HTTP_AUTHORIZATION="Bearer wrong").status_code == 401
    assert client.post("/api/tick", HTTP_AUTHORIZATION="Basic test-tick-secret").status_code == 401


@pytest.mark.django_db
def test_tick_runs_due_work_when_the_secret_matches():
    run, _ = create_run("bench_chain", {})
    response = APIClient().post("/api/tick", HTTP_AUTHORIZATION="Bearer test-tick-secret")
    assert response.status_code == 200
    body = response.json()
    assert body["claimed"] == 3
    assert body["outcomes"] == {"advanced": 2, "completed": 1}
    assert body["errors"] == 0
    assert Run.objects.get(pk=run.id).status == "succeeded"


@pytest.mark.django_db
@override_settings(TICK_SECRET="")
def test_tick_is_not_found_when_no_secret_is_configured():
    response = APIClient().post("/api/tick", HTTP_AUTHORIZATION="Bearer ")
    assert response.status_code == 404


@pytest.mark.django_db
def test_forwarded_addresses_are_used_only_when_proxy_headers_are_trusted():
    from api.throttling import client_ip
    from django.test import RequestFactory

    request = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.1")
    with override_settings(TRUST_PROXY_HEADERS=False):
        assert client_ip(request) == "127.0.0.1"
    with override_settings(TRUST_PROXY_HEADERS=True):
        assert client_ip(request) == "203.0.113.9"
