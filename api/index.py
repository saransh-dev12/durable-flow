"""Vercel entry point: the Django WSGI application as a Python serverless function.

Only the API runs here. The worker core needs no separate process on this platform, because
INLINE_TICK_AFTER_WRITE runs a bounded tick after write requests, and the scheduled workflow in
.github/workflows/tick.yml calls POST /api/tick. See README.md for the trade-offs.
"""

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.base")

from config.wsgi import application as app  # noqa: E402  (needs the path set above)

# Vercel's Python runtime looks for this name. Exporting it keeps the import from being flagged.
__all__ = ["app"]
