"""
audit_log.py

Structured audit log for Provenance Guard, backed by a JSON file.
Every submission and appeal writes an entry here. GET /log reads from it.
"""

import json
import os
from datetime import datetime, timezone
from threading import Lock

LOG_PATH = os.path.join(os.path.dirname(__file__), "audit_log.json")
_lock = Lock()


def _read_entries() -> list[dict]:
    if not os.path.exists(LOG_PATH):
        return []
    with open(LOG_PATH, "r") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return []


def _write_entries(entries: list[dict]) -> None:
    with open(LOG_PATH, "w") as f:
        json.dump(entries, f, indent=2)


def log_entry(entry: dict) -> dict:
    """
    Append a structured entry to the audit log. Adds a timestamp
    automatically if not already present. Thread-safe via a lock,
    since Flask's dev server can handle concurrent requests.
    """
    entry = dict(entry)  # don't mutate caller's dict
    entry.setdefault("timestamp", datetime.now(timezone.utc).isoformat())

    with _lock:
        entries = _read_entries()
        entries.append(entry)
        _write_entries(entries)

    return entry


def get_log(limit: int | None = None) -> list[dict]:
    """
    Return audit log entries, most recent first.
    If limit is provided, return only the most recent `limit` entries.
    """
    with _lock:
        entries = _read_entries()

    entries = list(reversed(entries))
    if limit is not None:
        entries = entries[:limit]
    return entries


def find_by_content_id(content_id: str) -> list[dict]:
    """Return all log entries associated with a given content_id, in order."""
    with _lock:
        entries = _read_entries()
    return [e for e in entries if e.get("content_id") == content_id]