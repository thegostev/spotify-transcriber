"""Tests for the worker heartbeat file: schema, atomic write, read and staleness."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

NOW = datetime(2026, 12, 24, 12, 0, 0)


def _heartbeat(**overrides):
    from podscribe.heartbeat import Heartbeat

    fields = {
        "timestamp": NOW,
        "pid": 4321,
        "last_poll": NOW - timedelta(seconds=5),
        "current_job_id": 7,
        "analyzer_deadline": None,
    }
    fields.update(overrides)
    return Heartbeat(**fields)


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_heartbeat_path_uses_the_worker_heartbeat_filename(tmp_path):
    from podscribe.heartbeat import heartbeat_path

    assert heartbeat_path(tmp_path) == tmp_path / "worker-heartbeat.json"


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_write_heartbeat_writes_the_full_schema(tmp_path):
    from podscribe.heartbeat import heartbeat_path, write_heartbeat

    path = heartbeat_path(tmp_path)
    heartbeat = _heartbeat(analyzer_deadline=NOW + timedelta(hours=1))

    write_heartbeat(path, heartbeat)

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "timestamp": "2026-12-24T12:00:00",
        "pid": 4321,
        "last_poll": "2026-12-24T11:59:55",
        "current_job_id": 7,
        "analyzer_deadline": "2026-12-24T13:00:00",
    }


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_write_heartbeat_writes_null_for_an_idle_worker(tmp_path):
    from podscribe.heartbeat import heartbeat_path, write_heartbeat

    path = heartbeat_path(tmp_path)
    write_heartbeat(path, _heartbeat(last_poll=None, current_job_id=None))

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["last_poll"] is None
    assert payload["current_job_id"] is None
    assert payload["analyzer_deadline"] is None


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_write_heartbeat_keeps_the_old_file_and_cleans_up_when_replace_fails(tmp_path, monkeypatch):
    from podscribe import heartbeat as module

    path = tmp_path / "worker-heartbeat.json"
    path.write_text("old", encoding="utf-8")

    def fail_replace(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(module.os, "replace", fail_replace)

    with pytest.raises(OSError):
        module.write_heartbeat(path, _heartbeat())

    assert path.read_text(encoding="utf-8") == "old"
    assert [entry.name for entry in tmp_path.iterdir()] == ["worker-heartbeat.json"]


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_read_heartbeat_round_trips_the_schema(tmp_path):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat, write_heartbeat

    path = heartbeat_path(tmp_path)
    heartbeat = _heartbeat(analyzer_deadline=NOW + timedelta(hours=1))
    write_heartbeat(path, heartbeat)

    assert read_heartbeat(path) == heartbeat


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_read_heartbeat_returns_none_when_the_file_is_missing(tmp_path):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat

    assert read_heartbeat(heartbeat_path(tmp_path)) is None


@pytest.mark.xfail(strict=True, reason="LAG-1423")
@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        "{}",
        '{"timestamp": "2026-12-24T12:00:00"}',
        '{"timestamp": "2026-12-24T12:00:00", "pid": "4321"}',
        '{"timestamp": "not-a-time", "pid": 4321}',
        '{"timestamp": "2026-12-24T12:00:00", "pid": 4321, "last_poll": "bad"}',
        '{"timestamp": "2026-12-24T12:00:00", "pid": 4321, "current_job_id": "7"}',
        '{"timestamp": "2026-12-24T12:00:00", "pid": 4321, "analyzer_deadline": 5}',
    ],
)
def test_read_heartbeat_returns_none_on_broken_json_or_schema(tmp_path, content):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat

    path = heartbeat_path(tmp_path)
    path.write_text(content, encoding="utf-8")

    assert read_heartbeat(path) is None


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_heartbeat_age_is_the_time_since_its_timestamp():
    from podscribe.heartbeat import heartbeat_age

    heartbeat = _heartbeat(timestamp=NOW - timedelta(seconds=45))

    assert heartbeat_age(heartbeat, now=NOW) == timedelta(seconds=45)


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_is_stale_flags_a_heartbeat_older_than_the_threshold():
    from podscribe.heartbeat import is_stale

    heartbeat = _heartbeat(timestamp=NOW - timedelta(minutes=10))

    assert is_stale(heartbeat, now=NOW) is True


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_is_stale_keeps_a_fresh_heartbeat():
    from podscribe.heartbeat import is_stale

    heartbeat = _heartbeat(timestamp=NOW - timedelta(seconds=30))

    assert is_stale(heartbeat, now=NOW) is False


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_is_stale_keeps_a_long_analyzer_call_with_a_future_deadline_fresh():
    from podscribe.heartbeat import is_stale

    heartbeat = _heartbeat(
        timestamp=NOW - timedelta(minutes=30),
        analyzer_deadline=NOW + timedelta(minutes=30),
    )

    assert is_stale(heartbeat, now=NOW) is False


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_is_stale_flags_an_analyzer_call_past_its_deadline():
    from podscribe.heartbeat import is_stale

    heartbeat = _heartbeat(
        timestamp=NOW - timedelta(seconds=30),
        analyzer_deadline=NOW - timedelta(seconds=1),
    )

    assert is_stale(heartbeat, now=NOW) is True


@pytest.mark.xfail(strict=True, reason="LAG-1423")
def test_is_stale_honours_an_explicit_stale_after():
    from podscribe.heartbeat import is_stale

    heartbeat = _heartbeat(timestamp=NOW - timedelta(seconds=90))

    assert is_stale(heartbeat, now=NOW, stale_after=timedelta(seconds=60)) is True
    assert is_stale(heartbeat, now=NOW, stale_after=timedelta(seconds=120)) is False
