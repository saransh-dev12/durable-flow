#!/usr/bin/env python3
"""Create .env from .env.example with freshly generated secrets. Never overwrites an existing .env.

It reports which keys it generated and never prints the values. Read them from the file when needed.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GENERATORS = {
    "DJANGO_SECRET_KEY": lambda: secrets.token_urlsafe(48),
    "OPERATOR_PASSWORD": lambda: secrets.token_urlsafe(18),
    "TICK_SECRET": lambda: secrets.token_urlsafe(32),
}


def main() -> int:
    target = ROOT / ".env"
    if target.exists():
        print(".env already exists; left unchanged.")
        return 0
    lines = []
    for line in (ROOT / ".env.example").read_text().splitlines():
        key, separator, _ = line.partition("=")
        if separator and key in GENERATORS:
            line = f"{key}={GENERATORS[key]()}"
        lines.append(line)
    # O_EXCL refuses to overwrite, and the file is created readable by its owner only.
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"Created .env. Generated: {', '.join(GENERATORS)}. Values are not printed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
