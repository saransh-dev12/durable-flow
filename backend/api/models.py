from django.db import models


class RateLimitBucket(models.Model):
    """Fixed-window request counter shared by every process. Rows are pruned by the tick."""

    key = models.CharField(max_length=200)
    window_start = models.BigIntegerField()
    hits = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["key", "window_start"], name="ratelimit_key_window_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.key} @ {self.window_start}"
