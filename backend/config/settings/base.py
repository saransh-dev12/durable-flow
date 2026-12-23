"""Settings shared by every environment.

Secrets and deployment switches come only from environment variables. Nothing secret is
hardcoded here, and the process refuses to start without the variables it needs.
"""

from __future__ import annotations

import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BACKEND_DIR = Path(__file__).resolve().parents[2]


def env_str(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise ImproperlyConfigured(f"{name} must be set in the environment")
    return value


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", default=False)
SECRET_KEY = env_str("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "accounts",
    "engine",
    "workflows",
    "api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Above the session and CSRF middleware, so that it sees the cookies they set.
    "api.middleware.PartitionedCookieMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Postgres is the only supported database. Engine tests run against a real server.
DATABASES = {
    "default": dj_database_url.parse(
        env_str("DATABASE_URL"),
        conn_max_age=env_int("DB_CONN_MAX_AGE", 60),
        conn_health_checks=True,
    )
}
if env_bool("DB_DISABLE_PREPARED_STATEMENTS", default=False):
    # Transaction-mode connection poolers (for example Neon's pooled endpoint) cannot keep
    # server-side prepared statements across transactions.
    DATABASES["default"].setdefault("OPTIONS", {})["prepare_threshold"] = None

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["api.authentication.SessionAuthenticationWithChallenge"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "api.errors.exception_handler",
    "UNAUTHENTICATED_USER": None,
}

SESSION_COOKIE_SECURE = env_bool("SECURE_COOKIES", default=not DEBUG)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 8 * 60 * 60

# The portfolio site shows the console in an iframe. vercel.app is on the Public Suffix List, so the
# frame is cross-site, and only SameSite=None; Secure; Partitioned cookies work inside it. The CSRF
# token and Origin checks stay as they are. The cookies get their own __Host- names, so a plain
# "csrftoken" left over from an earlier visit cannot shadow the partitioned one.
# Who may frame the page is set by frame-ancestors in vercel.json and web/nginx.conf.
EMBEDDED_COOKIES = env_bool("EMBEDDED_COOKIES", default=False)
if EMBEDDED_COOKIES:
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "None"
    SESSION_COOKIE_NAME = "__Host-sessionid"
    CSRF_COOKIE_NAME = "__Host-csrftoken"

# Applies to the API's own responses, which nothing needs to frame.
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024

# Behind a proxy (Vercel, nginx) the client address and scheme come from forwarding headers.
# Only enable this when the proxy overwrites those headers.
TRUST_PROXY_HEADERS = env_bool("TRUST_PROXY_HEADERS", default=False)
if TRUST_PROXY_HEADERS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

DURABLE = {
    "LEASE_SECONDS": env_float("DURABLE_LEASE_SECONDS", 30.0),
    "HEARTBEAT_SECONDS": env_float("DURABLE_HEARTBEAT_SECONDS", 10.0),
    "BACKOFF_SCALE": env_float("DURABLE_BACKOFF_SCALE", 1.0),
    "POLL_SECONDS": env_float("DURABLE_POLL_SECONDS", 0.5),
    "TICK_BUDGET_SECONDS": env_float("TICK_BUDGET_SECONDS", 5.0),
    "TICK_MAX_TASKS": env_int("TICK_MAX_TASKS", 25),
    # Serverless deployments have no always-on worker, so writes run a short tick themselves.
    "INLINE_TICK_AFTER_WRITE": env_bool("INLINE_TICK_AFTER_WRITE", default=False),
    # Caps the fault demo\'s "hang" mode. Keep it low where steps run inside a web request.
    "MAX_HOLD_SECONDS": env_float("MAX_HOLD_SECONDS", 600),
}

TICK_SECRET = os.environ.get("TICK_SECRET", "")

RATE_LIMITS_PER_MINUTE = {
    "login": env_int("RATE_LOGIN_PER_MINUTE", 10),
    "anon": env_int("RATE_ANON_PER_MINUTE", 60),
    "tick": env_int("RATE_TICK_PER_MINUTE", 30),
    "write": env_int("RATE_WRITE_PER_MINUTE", 120),
    "read": env_int("RATE_READ_PER_MINUTE", 600),
}

# The demo viewer is a public, read-only account. Its password is shown on the login page on
# purpose, so it is configurable but not secret. The operator password is never stored here.
DEMO_VIEWER_ENABLED = env_bool("DEMO_VIEWER_ENABLED", default=True)
DEMO_VIEWER_USERNAME = "demo-viewer"
DEMO_VIEWER_PASSWORD = os.environ.get("DEMO_VIEWER_PASSWORD", "demo-viewer")
OPERATOR_USERNAME = "operator"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
