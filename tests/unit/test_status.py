"""Tests for the status listing and the shared Superwhisper lock probe."""

from __future__ import annotations

import dataclasses
import fcntl
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from podscribe.queue import Job

URL = "https://open.spotify.com/episode/abc123"
REPO_ROOT = Path(__file__).resolve().parents[2]
HEARTBEAT_NOW = datetime(2026, 12, 24, 12, 0, 0)


class FrozenDatetime(datetime):
    """datetime with a fixed now, so a status line's age is deterministic."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 20, 12, 15, 0)


def test_format_status_shows_the_age_of_a_running_job():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T12:05:00")]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 17, 17, 0)) == [
        f"running  {URL}  (5h 12m, started 12:05)"
    ]


def test_format_status_shows_minutes_alone_for_a_young_run():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T12:05:30")]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 17, 30)) == [
        f"running  {URL}  (12m, started 12:05)"
    ]


def test_format_status_flags_a_run_past_the_lease_as_stale():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-19T09:04:00")]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 10, 0)) == [
        f"running  {URL}  (stale, 27h 6m, started 09:04)"
    ]


@pytest.mark.parametrize(
    ("now", "age"),
    [
        (datetime(2026, 11, 20, 14, 59, 59), "5h 59m"),
        (datetime(2026, 11, 20, 15, 0, 0), "6h"),
    ],
)
def test_format_status_does_not_flag_a_run_inside_the_lease(now, age):
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T09:00:00")]

    assert format_status(jobs, lock_held=lambda: False, now=now) == [
        f"running  {URL}  ({age}, started 09:00)"
    ]


def test_format_status_keeps_the_question_mark_for_an_unreadable_start():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="not-a-time")]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 10, 0)) == [
        f"running  {URL}  (started ?)"
    ]


def test_format_status_measures_a_run_from_the_air_clock_as_zero():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T12:30:00")]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 10, 0)) == [
        f"running  {URL}  (0m, started 12:30)"
    ]


def test_format_status_lists_every_state(tmp_path):
    from podscribe.cli import format_status

    note = tmp_path / "episode.md"
    note.write_text("", encoding="utf-8")
    jobs = [
        Job(id=5, episode_url="done-url", state="done", note_path=str(note)),
        Job(id=4, episode_url="failed-url", state="failed", reason="analyzer boom"),
        Job(id=3, episode_url="unmatched-url", state="unmatched", reason="unmatched episode: Another"),
        Job(id=2, episode_url="queued-url", state="queued", created_at="2026-11-20T12:01:00"),
    ]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 15, 0)) == [
        f"done  {note}",
        "failed  failed-url  (analyzer boom)",
        "unmatched  unmatched-url  (unmatched episode: Another)",
        "queued  queued-url  (added 12:01)",
    ]


def test_format_status_flags_a_done_job_whose_note_is_missing(tmp_path):
    from podscribe.cli import format_status

    missing = tmp_path / "gone.md"
    jobs = [Job(id=1, episode_url=URL, state="done", note_path=str(missing))]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 15, 0)) == [
        f"done  {missing}  (note missing)"
    ]


def test_format_status_skips_the_missing_note_check_for_other_states(tmp_path):
    from podscribe.cli import format_status

    missing = tmp_path / "gone.md"
    jobs = [
        Job(id=1, episode_url="failed-url", state="failed", note_path=str(missing), reason="boom"),
        Job(id=2, episode_url="done-url", state="done"),
    ]

    assert format_status(jobs, lock_held=lambda: False, now=datetime(2026, 11, 20, 12, 15, 0)) == [
        "failed  failed-url  (boom)",
        "done  done-url",
    ]


def test_format_status_flags_a_running_job_while_superwhisper_is_locked():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T12:05:00")]

    now = datetime(2026, 11, 20, 12, 15, 0)
    assert format_status(jobs, lock_held=lambda: True, now=now) == [
        f"running  {URL}  (10m, started 12:05)  waiting for Superwhisper"
    ]
    assert format_status(jobs, lock_held=lambda: False, now=now) == [
        f"running  {URL}  (10m, started 12:05)"
    ]


def test_superwhisper_lock_probe_sees_a_held_lock(tmp_path):
    from podscribe.cli import superwhisper_lock_held

    path = tmp_path / "superwhisper.lock"
    path.write_text("", encoding="utf-8")
    assert superwhisper_lock_held(path) is False

    with path.open("r") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert superwhisper_lock_held(path) is True
        finally:
            handle.close()

    assert superwhisper_lock_held(path) is False


def test_superwhisper_lock_probe_treats_a_missing_file_as_free(tmp_path):
    from podscribe.cli import superwhisper_lock_held

    assert superwhisper_lock_held(tmp_path / "missing.lock") is False


def test_main_status_prints_the_queue_without_building_the_analyzer(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.queue import enqueue, open_store

    config = config_factory()
    enqueue(open_store(config.paths["data_dir"]), URL, now=datetime(2026, 11, 20, 12, 1, 0))

    def explode(*args, **kwargs):
        raise AssertionError("analyzer built for status")

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "build_analyzer", explode)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == f"queued  {URL}  (added 12:01)\n"


def test_format_status_says_analyzing_when_podscribe_holds_the_lock():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T12:05:00")]

    now = datetime(2026, 11, 20, 12, 15, 0)
    assert format_status(jobs, lock_held=lambda: True, now=now, analyzing_job=1) == [
        f"running  {URL}  (10m, started 12:05)  analyzing"
    ]


def test_main_status_names_the_running_job_that_holds_the_lock(config_factory, capsys, monkeypatch):
    import os

    import podscribe.cli as cli
    from podscribe.owner import owner_path, write_owner
    from podscribe.queue import claim_next, enqueue, open_store

    config = config_factory()
    store = open_store(config.paths["data_dir"])
    enqueue(store, URL, now=datetime(2026, 11, 20, 12, 1, 0))
    job = claim_next(store, now=datetime(2026, 11, 20, 12, 5, 0))
    write_owner(owner_path(config.paths["data_dir"]), job.id, pid=os.getpid())

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: True)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == f"running  {URL}  (10m, started 12:05)  analyzing\n"


def test_main_status_still_waits_when_the_owner_file_is_stale(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.owner import owner_path, write_owner
    from podscribe.queue import claim_next, enqueue, open_store

    config = config_factory()
    store = open_store(config.paths["data_dir"])
    enqueue(store, URL, now=datetime(2026, 11, 20, 12, 1, 0))
    job = claim_next(store, now=datetime(2026, 11, 20, 12, 5, 0))
    write_owner(owner_path(config.paths["data_dir"]), job.id, pid=999_999)

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: True)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == f"running  {URL}  (10m, started 12:05)  waiting for Superwhisper\n"


def _heartbeat(**overrides):
    from podscribe.heartbeat import Heartbeat

    fields = {
        "timestamp": HEARTBEAT_NOW,
        "pid": 4321,
        "last_poll": HEARTBEAT_NOW,
        "current_job_id": 7,
        "analyzer_deadline": None,
    }
    fields.update(overrides)
    return Heartbeat(**fields)


def _frozen_datetime(moment):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    return Frozen


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_format_heartbeat_renders_age_pid_and_job():
    from podscribe.cli import format_heartbeat

    beat = _heartbeat(timestamp=HEARTBEAT_NOW - timedelta(minutes=1))

    assert format_heartbeat(beat, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=180)) == (
        "worker  pid 4321, job 7, 1m ago"
    )


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_format_heartbeat_says_idle_when_no_job_is_running():
    from podscribe.cli import format_heartbeat

    beat = _heartbeat(timestamp=HEARTBEAT_NOW - timedelta(minutes=1), current_job_id=None)

    assert format_heartbeat(beat, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=180)) == (
        "worker  pid 4321, idle, 1m ago"
    )


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_format_heartbeat_marks_a_stale_worker():
    from podscribe.cli import format_heartbeat

    beat = _heartbeat(timestamp=HEARTBEAT_NOW - timedelta(minutes=10))

    assert format_heartbeat(beat, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=180)) == (
        "worker  STALE: pid 4321, job 7, 10m ago"
    )


@pytest.mark.xfail(strict=True, reason="LAG-1425")
@pytest.mark.parametrize(
    ("age_seconds", "stale_after_seconds", "stale"),
    [
        (60, 60, False),
        (61, 60, True),
        (90, 180, False),
        (181, 180, True),
    ],
)
def test_format_heartbeat_honours_the_stale_threshold(age_seconds, stale_after_seconds, stale):
    from podscribe.cli import format_heartbeat

    beat = _heartbeat(timestamp=HEARTBEAT_NOW - timedelta(seconds=age_seconds))

    line = format_heartbeat(beat, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=stale_after_seconds))

    assert line.startswith("worker  STALE:") is stale


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_format_heartbeat_keeps_a_long_analyzer_call_fresh():
    from podscribe.cli import format_heartbeat

    beat = _heartbeat(
        timestamp=HEARTBEAT_NOW - timedelta(hours=1),
        analyzer_deadline=HEARTBEAT_NOW + timedelta(hours=1),
    )

    assert format_heartbeat(beat, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=180)) == (
        "worker  pid 4321, job 7, 1h ago"
    )


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_format_heartbeat_measures_a_future_timestamp_as_zero():
    from podscribe.cli import format_heartbeat

    beat = _heartbeat(timestamp=HEARTBEAT_NOW + timedelta(minutes=5))

    assert format_heartbeat(beat, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=180)) == (
        "worker  pid 4321, job 7, 0m ago"
    )


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_format_heartbeat_returns_none_without_a_heartbeat():
    from podscribe.cli import format_heartbeat

    assert format_heartbeat(None, now=HEARTBEAT_NOW, stale_after=timedelta(seconds=180)) is None


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_main_status_prints_the_worker_line(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.heartbeat import heartbeat_path, write_heartbeat

    config = config_factory()
    write_heartbeat(heartbeat_path(config.paths["data_dir"]), _heartbeat(timestamp=datetime(2026, 11, 20, 12, 10, 0)))

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == "worker  pid 4321, job 7, 5m ago\n"


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_main_status_notifies_once_when_the_heartbeat_is_stale(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli

    config = dataclasses.replace(config_factory(), notifications={"macos": True})
    beat = _heartbeat(timestamp=datetime(2026, 11, 20, 12, 10, 0))
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)
    monkeypatch.setattr(cli, "notify_macos", lambda title, message: calls.append((title, message)))

    assert cli.main(["status"]) == 0

    assert capsys.readouterr().out == "worker  STALE: pid 4321, job 7, 5m ago\n"
    assert len(calls) == 1
    assert "stale" in calls[0][1].lower()


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_main_status_does_not_notify_for_a_fresh_worker(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli

    config = dataclasses.replace(config_factory(), notifications={"macos": True})
    beat = _heartbeat(timestamp=datetime(2026, 11, 20, 12, 14, 30))
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)
    monkeypatch.setattr(cli, "notify_macos", lambda title, message: calls.append((title, message)))

    assert cli.main(["status"]) == 0

    assert capsys.readouterr().out == "worker  pid 4321, job 7, 0m ago\n"
    assert calls == []


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_main_status_does_not_notify_when_macos_notifications_are_off(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli

    config = config_factory()
    beat = _heartbeat(timestamp=datetime(2026, 11, 20, 12, 10, 0))
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)
    monkeypatch.setattr(cli, "notify_macos", lambda title, message: calls.append((title, message)))

    assert cli.main(["status"]) == 0

    assert capsys.readouterr().out == "worker  STALE: pid 4321, job 7, 5m ago\n"
    assert calls == []


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_main_status_uses_the_configured_heartbeat_stale_seconds(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli

    config = dataclasses.replace(config_factory(), notifications={"macos": False, "heartbeat_stale_seconds": 60})
    beat = _heartbeat(timestamp=datetime(2026, 11, 20, 12, 13, 0))

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDatetime)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == "worker  STALE: pid 4321, job 7, 2m ago\n"


@pytest.mark.xfail(strict=True, reason="LAG-1425")
def test_config_example_documents_heartbeat_stale_seconds():
    example = yaml.safe_load((REPO_ROOT / "config.example.yaml").read_text(encoding="utf-8"))

    value = example["notifications"]["heartbeat_stale_seconds"]
    assert not isinstance(value, bool)
    assert isinstance(value, (int, float)) and value > 0
