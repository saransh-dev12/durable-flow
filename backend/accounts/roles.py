"""Two roles, stored as Django groups. A viewer reads. An operator also acts."""

from __future__ import annotations

from typing import Any

VIEWER = "viewer"
OPERATOR = "operator"
ROLES = (VIEWER, OPERATOR)


def role_for(user: Any) -> str | None:
    """Return the user's role, or None for anonymous, inactive or unassigned users."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return None
    cached = getattr(user, "_durable_role", None)
    if cached is not None:
        return cached or None
    names = set(user.groups.values_list("name", flat=True))
    role = OPERATOR if OPERATOR in names else VIEWER if VIEWER in names else ""
    user._durable_role = role
    return role or None
