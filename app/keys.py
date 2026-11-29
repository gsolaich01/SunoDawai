"""API keys come only from the environment, and placeholder values count as "not set"."""

import os

PLACEHOLDERS = ("your-", "your_", "changeme", "placeholder", "xxx", "<")


def key(name: str) -> str | None:
    """The key, or None when it is missing, blank or still the .env.example placeholder."""
    value = (os.getenv(name) or "").strip()
    return None if not value or value.lower().startswith(PLACEHOLDERS) else value
