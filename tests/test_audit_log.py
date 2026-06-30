"""
tests/test_audit_log.py

Unit tests for audit_log.py. Uses a temporary log file per test (via
monkeypatch on LOG_PATH) so tests never touch the real audit_log.json
and don't interfere with each other.
"""

import json
import os

import pytest

import audit_log


@pytest.fixture(autouse=True)
def isolated_log_path(tmp_path, monkeypatch):
    """Redirect LOG_PATH to a temp file for every test in this module."""
    temp_log = tmp_path / "test_audit_log.json"
    monkeypatch.setattr(audit_log, "LOG_PATH", str(temp_log))
    yield temp_log


class TestLogEntry:

    def test_creates_file_on_first_write(self, isolated_log_path):
        """log_entry() should create the JSON file if it doesn't exist yet."""
        assert not os.path.exists(isolated_log_path)
        audit_log.log_entry({"content_id": "abc", "event": "received"})
        assert os.path.exists(isolated_log_path)

    def test_adds_timestamp_if_missing(self):
        """log_entry() should auto-add a timestamp when none is provided."""
        result = audit_log.log_entry({"content_id": "abc"})
        assert "timestamp" in result
        assert isinstance(result["timestamp"], str) and result["timestamp"]

    def test_preserves_existing_timestamp(self):
        """If a timestamp is already provided, log_entry() should not overwrite it."""
        result = audit_log.log_entry({"content_id": "abc", "timestamp": "fixed-time"})
        assert result["timestamp"] == "fixed-time"

    def test_does_not_mutate_caller_dict(self):
        """log_entry() should not add timestamp to the caller's original dict object."""
        original = {"content_id": "abc"}
        audit_log.log_entry(original)
        assert "timestamp" not in original

    def test_multiple_entries_all_persisted(self):
        """Writing several entries should result in all of them being saved."""
        audit_log.log_entry({"content_id": "a"})
        audit_log.log_entry({"content_id": "b"})
        audit_log.log_entry({"content_id": "c"})
        entries = audit_log.get_log()
        assert len(entries) == 3


class TestGetLog:

    def test_empty_log_returns_empty_list(self):
        """get_log() on a fresh/nonexistent file should return []."""
        assert audit_log.get_log() == []

    def test_returns_most_recent_first(self):
        """get_log() should return entries in reverse insertion order."""
        audit_log.log_entry({"content_id": "first"})
        audit_log.log_entry({"content_id": "second"})
        audit_log.log_entry({"content_id": "third"})

        entries = audit_log.get_log()
        ids_in_order = [e["content_id"] for e in entries]
        assert ids_in_order == ["third", "second", "first"]

    def test_limit_restricts_number_of_entries(self):
        """get_log(limit=N) should return only the N most recent entries."""
        for i in range(5):
            audit_log.log_entry({"content_id": f"item-{i}"})

        entries = audit_log.get_log(limit=2)
        assert len(entries) == 2
        assert entries[0]["content_id"] == "item-4"
        assert entries[1]["content_id"] == "item-3"

    def test_limit_none_returns_all_entries(self):
        """get_log(limit=None) (the default) should return every entry."""
        for i in range(4):
            audit_log.log_entry({"content_id": f"item-{i}"})
        assert len(audit_log.get_log(limit=None)) == 4

    def test_corrupted_file_returns_empty_list_not_exception(self, isolated_log_path):
        """A malformed JSON file should not crash get_log()."""
        with open(isolated_log_path, "w") as f:
            f.write("{not valid json::")

        try:
            entries = audit_log.get_log()
            assert entries == []
        except Exception as e:
            pytest.fail(f"get_log() raised on corrupted file: {e}")


class TestFindByContentId:

    def test_returns_only_matching_entries(self):
        """find_by_content_id() should filter to entries with the matching id."""
        audit_log.log_entry({"content_id": "target", "event": "received"})
        audit_log.log_entry({"content_id": "other", "event": "received"})
        audit_log.log_entry({"content_id": "target", "event": "classified"})

        results = audit_log.find_by_content_id("target")
        assert len(results) == 2
        assert all(r["content_id"] == "target" for r in results)

    def test_no_match_returns_empty_list(self):
        """find_by_content_id() for a nonexistent id should return [], not raise."""
        audit_log.log_entry({"content_id": "exists"})
        assert audit_log.find_by_content_id("does-not-exist") == []

    def test_preserves_insertion_order(self):
        """Entries for a content_id should come back in the order they were logged."""
        audit_log.log_entry({"content_id": "x", "event": "received"})
        audit_log.log_entry({"content_id": "x", "event": "classified"})
        audit_log.log_entry({"content_id": "x", "event": "appeal"})

        results = audit_log.find_by_content_id("x")
        events = [r["event"] for r in results]
        assert events == ["received", "classified", "appeal"]