"""Only the portfolio site may frame the console, and sign-in has to work inside that frame."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

ROOT = Path(__file__).resolve().parents[2]
PORTFOLIO = "https://saransh-pandey.vercel.app"

EMBEDDED = {
    "EMBEDDED_COOKIES": True,
    "SESSION_COOKIE_SECURE": True,
    "CSRF_COOKIE_SECURE": True,
    "SESSION_COOKIE_SAMESITE": "None",
    "CSRF_COOKIE_SAMESITE": "None",
    "SESSION_COOKIE_NAME": "__Host-sessionid",
    "CSRF_COOKIE_NAME": "__Host-csrftoken",
}


def cookie_settings(**env: str) -> dict[str, object]:
    """Read the settings module in a fresh interpreter, with only the given switches set."""
    clean = {k: v for k, v in os.environ.items() if k not in ("EMBEDDED_COOKIES", "SECURE_COOKIES")}
    code = (
        "import json, config.settings.base as s; "
        f"print(json.dumps({{k: getattr(s, k, None) for k in {sorted(EMBEDDED)!r}}}))"
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and code
        [sys.executable, "-c", code],
        cwd=ROOT / "backend",
        env=clean | env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_embedded_cookies_switch_sets_cross_site_attributes():
    assert cookie_settings(EMBEDDED_COOKIES="1", SECURE_COOKIES="0") == EMBEDDED


def test_cookies_are_unchanged_for_plain_http_development():
    local = cookie_settings(SECURE_COOKIES="0")
    assert local["SESSION_COOKIE_SAMESITE"] == local["CSRF_COOKIE_SAMESITE"] == "Lax"
    assert local["SESSION_COOKIE_SECURE"] is False
    assert local["CSRF_COOKIE_SECURE"] is False
    # Django's default names, which the settings module does not override here.
    assert local["SESSION_COOKIE_NAME"] is None
    assert local["CSRF_COOKIE_NAME"] is None


@override_settings(**EMBEDDED)
def test_sign_in_cookies_are_partitioned_and_csrf_still_applies(seeded):
    client = APIClient(enforce_csrf_checks=True)
    issued = client.get("/api/auth/csrf", secure=True)
    assert issued.json()["cookie"] == "__Host-csrftoken"
    header = issued.cookies["__Host-csrftoken"].OutputString()
    for attribute in ("SameSite=None", "Secure", "Partitioned", "Path=/"):
        assert attribute in header

    body = {"username": "demo-viewer", "password": "demo-viewer"}
    assert client.post("/api/auth/login", body, format="json", secure=True).status_code == 403

    def post(path, data, origin):
        token = client.cookies["__Host-csrftoken"].value
        headers = {"X-CSRFToken": token, "Origin": origin}
        return client.post(path, data, format="json", secure=True, headers=headers)

    # The framing site may show the console; it may not send writes to it.
    assert post("/api/auth/login", body, PORTFOLIO).status_code == 403

    signed_in = post("/api/auth/login", body, "https://testserver")
    assert signed_in.status_code == 200
    for name in ("__Host-sessionid", "__Host-csrftoken"):
        assert "Partitioned" in signed_in.cookies[name].OutputString()
    assert client.get("/api/auth/me", secure=True).status_code == 200

    signed_out = post("/api/auth/logout", {}, "https://testserver")
    assert signed_out.status_code == 200
    # A browser only removes a partitioned cookie if the expiry is partitioned too.
    cleared = signed_out.cookies["__Host-sessionid"].OutputString()
    assert "Max-Age=0" in cleared and "Partitioned" in cleared and "Secure" in cleared


@pytest.mark.django_db
@override_settings(EMBEDDED_COOKIES=False)
def test_cookies_are_not_partitioned_without_the_switch():
    issued = APIClient().get("/api/auth/csrf")
    assert issued.json()["cookie"] == "csrftoken"
    assert "Partitioned" not in issued.cookies["csrftoken"].OutputString()


@pytest.mark.parametrize("path", ["vercel.json", "web/nginx.conf"])
def test_only_the_portfolio_may_frame_the_console(path):
    text = (ROOT / path).read_text()
    assert f"frame-ancestors {PORTFOLIO};" in text or f'frame-ancestors {PORTFOLIO}"' in text
    assert "frame-ancestors 'none'" not in text
    # X-Frame-Options cannot name an origin, so a DENY on the page would override the policy above.
    assert "add_header X-Frame-Options" not in text and '"X-Frame-Options"' not in text
    for header in ("X-Content-Type-Options", "Referrer-Policy", "Content-Security-Policy"):
        assert header in text
