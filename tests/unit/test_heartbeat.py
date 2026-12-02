"""Tests for the worker's liveness file."""

from __future__ import annotations

import os
from datetime import datetime, timedelta

import pytest

NOW = datetime(2026, 12, 2, 12, 0, 0)


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_write_heartbeat_records_the_worker_and_its_times(tmp_path):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat, write_heartbeat

    path = heartbeat_path(tmp_path)

    written = write_heartbeat(path, now=NOW)

    assert written.pid == os.getpid()
    assert written.updated_at == "2026-12-02T12:00:00"
    assert written.last_poll_at == "2026-12-02T12:00:00"
    assert written.job_id is None
    assert written.busy_until is None
    assert read_heartbeat(path) == written


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_write_heartbeat_records_a_job_and_its_deadline(tmp_path):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat, write_heartbeat

    path = heartbeat_path(tmp_path)

    write_heartbeat(path, job_id=7, busy_until=NOW + timedelta(minutes=30), now=NOW)

    beat = read_heartbeat(path)
    assert beat.job_id == 7
    assert beat.busy_until == "2026-12-02T12:30:00"


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_read_heartbeat_returns_none_when_missing_or_unreadable(tmp_path):
    from podscribe.heartbeat import read_heartbeat

    assert read_heartbeat(tmp_path / "missing.json") is None

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert read_heartbeat(broken) is None


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_heartbeat_state_is_fresh_inside_the_window(tmp_path):
    from podscribe.heartbeat import heartbeat_state, write_heartbeat

    beat = write_heartbeat(tmp_path / "beat.json", now=NOW)

    later = NOW + timedelta(minutes=2)
    assert heartbeat_state(beat, now=later, stale_after=timedelta(minutes=5)) == "fresh"


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_heartbeat_state_is_busy_inside_a_long_call(tmp_path):
    from podscribe.heartbeat import heartbeat_state, write_heartbeat

    beat = write_heartbeat(
        tmp_path / "beat.json", job_id=7, busy_until=NOW + timedelta(hours=1), now=NOW
    )

    later = NOW + timedelta(minutes=20)
    assert heartbeat_state(beat, now=later, stale_after=timedelta(minutes=5)) == "busy"


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_heartbeat_state_is_stale_past_the_call_deadline(tmp_path):
    from podscribe.heartbeat import heartbeat_state, write_heartbeat

    beat = write_heartbeat(
        tmp_path / "beat.json", job_id=7, busy_until=NOW + timedelta(minutes=10), now=NOW
    )

    later = NOW + timedelta(minutes=11)
    assert heartbeat_state(beat, now=later, stale_after=timedelta(minutes=5)) == "stale"


@pytest.mark.xfail(strict=True, reason="LAG-1148")
def test_heartbeat_state_is_stale_when_the_time_is_unreadable():
    from podscribe.heartbeat import Heartbeat, heartbeat_state

    beat = Heartbeat(pid=1, updated_at="not-a-time", last_poll_at="not-a-time")

    assert heartbeat_state(beat, now=NOW, stale_after=timedelta(minutes=5)) == "stale"
