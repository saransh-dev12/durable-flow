"""Session sign-in endpoints. Plain Django views so the CSRF check is explicit."""

from __future__ import annotations

import json
from typing import Any

from accounts.roles import role_for
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from api.throttling import allow, client_ip

MAX_USERNAME = 150
MAX_PASSWORD = 200


def _user_json(user: Any) -> dict[str, Any]:
    return {"username": user.username, "role": role_for(user)}


def _anon_limited(request: HttpRequest) -> bool:
    return not allow(f"anon:ip:{client_ip(request)}", settings.RATE_LIMITS_PER_MINUTE["anon"])


@require_GET
@ensure_csrf_cookie
def csrf_view(request: HttpRequest) -> JsonResponse:
    if _anon_limited(request):
        return JsonResponse({"detail": "too many requests"}, status=429)
    # The cookie's name depends on the deployment, so the web app asks rather than assumes.
    return JsonResponse({"ok": True, "cookie": settings.CSRF_COOKIE_NAME})


@require_GET
def config_view(request: HttpRequest) -> JsonResponse:
    """Public settings the sign-in page needs. The demo viewer's password is public by design."""
    if _anon_limited(request):
        return JsonResponse({"detail": "too many requests"}, status=429)
    demo = None
    if settings.DEMO_VIEWER_ENABLED:
        demo = {
            "username": settings.DEMO_VIEWER_USERNAME,
            "password": settings.DEMO_VIEWER_PASSWORD,
            "role": "viewer",
        }
    return JsonResponse({"demo_viewer": demo})


@require_GET
def me_view(request: HttpRequest) -> JsonResponse:
    if role_for(request.user) is None:
        return JsonResponse({"detail": "not signed in"}, status=401)
    return JsonResponse({"user": _user_json(request.user)})


@csrf_protect
@require_POST
def login_view(request: HttpRequest) -> JsonResponse:
    if not allow(f"login:ip:{client_ip(request)}", settings.RATE_LIMITS_PER_MINUTE["login"]):
        return JsonResponse({"detail": "too many sign-in attempts; wait a minute"}, status=429)
    try:
        body = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"detail": "body must be JSON"}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"detail": "body must be a JSON object"}, status=400)
    username = body.get("username")
    password = body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return JsonResponse({"detail": "username and password are required"}, status=400)
    if len(username) > MAX_USERNAME or len(password) > MAX_PASSWORD:
        return JsonResponse({"detail": "invalid username or password"}, status=401)
    user = authenticate(request, username=username, password=password)
    if user is None or role_for(user) is None:
        return JsonResponse({"detail": "invalid username or password"}, status=401)
    login(request, user)
    return JsonResponse({"user": _user_json(user)})


@csrf_protect
@require_POST
def logout_view(request: HttpRequest) -> JsonResponse:
    logout(request)
    return JsonResponse({"ok": True})
