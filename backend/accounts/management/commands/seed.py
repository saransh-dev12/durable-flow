"""Create or update the two accounts. Safe to run repeatedly."""

from __future__ import annotations

import os
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError

from accounts.roles import OPERATOR, VIEWER

MIN_OPERATOR_PASSWORD = 12


class Command(BaseCommand):
    help = (
        "Create or update the demo viewer and the operator. The operator password is read from "
        "OPERATOR_PASSWORD, and the command refuses to run without it."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        operator_password = os.environ.get("OPERATOR_PASSWORD", "")
        if len(operator_password) < MIN_OPERATOR_PASSWORD:
            raise CommandError(
                f"OPERATOR_PASSWORD must be set to at least {MIN_OPERATOR_PASSWORD} characters"
            )
        viewer_group, _ = Group.objects.get_or_create(name=VIEWER)
        operator_group, _ = Group.objects.get_or_create(name=OPERATOR)
        user_model = get_user_model()

        operator = self._upsert(user_model, settings.OPERATOR_USERNAME, operator_password)
        operator.groups.set([operator_group])

        viewer = self._upsert(
            user_model, settings.DEMO_VIEWER_USERNAME, settings.DEMO_VIEWER_PASSWORD
        )
        viewer.groups.set([viewer_group])
        viewer.is_active = settings.DEMO_VIEWER_ENABLED
        viewer.save(update_fields=["is_active"])

        self.stdout.write(
            f"seeded operator={operator.username} viewer={viewer.username} "
            f"viewer_enabled={viewer.is_active}"
        )

    def _upsert(self, user_model: Any, username: str, password: str) -> Any:
        user, _ = user_model.objects.get_or_create(username=username)
        user.is_active = True
        user.is_staff = False
        user.is_superuser = False
        user.set_password(password)
        user.save()
        return user
