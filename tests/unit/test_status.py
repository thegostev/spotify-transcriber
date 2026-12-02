"""Tests for the status listing and the shared Superwhisper lock probe."""

from __future__ import annotations

import dataclasses
import fcntl
from datetime import datetime, timedelta
from pathlib import Path

from podscribe.queue import Job

URL = "https://open.spotify.com/episode/abc123"


def test_format_status_lists_every_state():
    from podscribe.cli import format_status

    jobs = [
        Job(id=5, episode_url="done-url", state="done", note_path="/notes/episode.md"),
        Job(id=4, episode_url="failed-url", state="failed", reason="analyzer boom"),
        Job(id=3, episode_url="unmatched-url", state="unmatched", reason="unmatched episode: Another"),
        Job(id=2, episode_url="queued-url", state="queued", created_at="2026-11-20T12:01:00"),
    ]

    assert format_status(jobs, lock_held=lambda: False) == [
        "done  /notes/episode.md",
        "failed  failed-url  (analyzer boom)",
        "unmatched  unmatched-url  (unmatched episode: Another)",
        "queued  queued-url  (added 12:01)",
    ]


def test_format_status_flags_a_running_job_while_superwhisper_is_locked():
    from podscribe.cli import format_status

    jobs = [Job(id=1, episode_url=URL, state="running", started_at="2026-11-20T12:05:00")]

    assert format_status(jobs, lock_held=lambda: True) == [
        f"running  {URL}  (started 12:05)  waiting for Superwhisper"
    ]
    assert format_status(jobs, lock_held=lambda: False) == [f"running  {URL}  (started 12:05)"]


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

    assert format_status(jobs, lock_held=lambda: True, analyzing_job=1) == [
        f"running  {URL}  (started 12:05)  analyzing"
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

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == f"running  {URL}  (started 12:05)  analyzing\n"


def test_format_status_marks_a_done_job_whose_note_is_missing():
    from podscribe.cli import format_status

    jobs = [Job(id=5, episode_url="done-url", state="done", note_path="/notes/gone.md")]

    assert format_status(jobs, lock_held=lambda: False, note_exists=lambda path: False) == [
        "done  /notes/gone.md  (note missing)"
    ]


def test_format_status_leaves_a_done_job_alone_when_the_note_exists():
    from podscribe.cli import format_status

    jobs = [Job(id=5, episode_url="done-url", state="done", note_path="/notes/episode.md")]

    assert format_status(jobs, lock_held=lambda: False, note_exists=lambda path: True) == [
        "done  /notes/episode.md"
    ]


def test_main_status_flags_a_done_job_whose_note_is_missing(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.queue import claim_next, enqueue, finish, open_store

    config = config_factory()
    store = open_store(config.paths["data_dir"])
    enqueue(store, URL, now=datetime(2026, 11, 20, 12, 1, 0))
    missing = Path(config.paths["output_dir"]) / "gone.md"
    finish(store, claim_next(store), "done", note_path=missing)

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == f"done  {missing}  (note missing)\n"


def test_format_heartbeat_renders_a_fresh_worker():
    from podscribe.cli import format_heartbeat
    from podscribe.heartbeat import Heartbeat

    beat = Heartbeat(pid=42, updated_at="2026-12-02T12:00:00", last_poll_at="2026-12-02T12:00:00")

    assert format_heartbeat(beat, now=datetime(2026, 12, 2, 12, 1, 0), stale_after=timedelta(minutes=5)) == (
        "worker  pid 42, last poll 12:00 (1m ago)"
    )


def test_format_heartbeat_flags_a_stale_worker():
    from podscribe.cli import format_heartbeat
    from podscribe.heartbeat import Heartbeat

    beat = Heartbeat(pid=42, updated_at="2026-12-02T11:50:00", last_poll_at="2026-12-02T11:50:00")

    assert format_heartbeat(beat, now=datetime(2026, 12, 2, 12, 0, 0), stale_after=timedelta(minutes=5)) == (
        "worker  STALE: last poll 11:50 (10m ago; queued jobs may not run)"
    )


def test_format_heartbeat_does_not_call_a_long_run_stale():
    from podscribe.cli import format_heartbeat
    from podscribe.heartbeat import Heartbeat

    beat = Heartbeat(
        pid=42,
        updated_at="2026-12-02T11:55:00",
        last_poll_at="2026-12-02T11:55:00",
        job_id=7,
        busy_until="2026-12-02T13:00:00",
    )

    assert format_heartbeat(beat, now=datetime(2026, 12, 2, 12, 0, 0), stale_after=timedelta(minutes=5)) == (
        "worker  pid 42, job 7, busy until 13:00"
    )


def test_format_heartbeat_returns_none_without_a_heartbeat():
    from podscribe.cli import format_heartbeat

    assert format_heartbeat(None, now=datetime(2026, 12, 2, 12, 0, 0), stale_after=timedelta(minutes=5)) is None


def test_main_status_prints_the_worker_line(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.heartbeat import Heartbeat

    config = config_factory()
    beat = Heartbeat(pid=42, updated_at="2026-12-02T12:00:00", last_poll_at="2026-12-02T12:00:00")

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, 12, 1, 0)

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDateTime)

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == "worker  pid 42, last poll 12:00 (1m ago)\n"


def test_main_status_notifies_when_the_heartbeat_is_stale(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.heartbeat import Heartbeat

    config = dataclasses.replace(config_factory(), notifications={"macos": True})
    beat = Heartbeat(pid=42, updated_at="2026-12-02T11:50:00", last_poll_at="2026-12-02T11:50:00")
    calls: list[tuple[str, str]] = []

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, 12, 0, 0)

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDateTime)
    monkeypatch.setattr(cli, "notify_macos", lambda title, message: calls.append((title, message)))

    assert cli.main(["status"]) == 0

    assert len(calls) == 1
    assert "stale" in calls[0][1].lower()


def test_main_status_does_not_notify_for_a_fresh_worker(config_factory, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.heartbeat import Heartbeat

    config = dataclasses.replace(config_factory(), notifications={"macos": True})
    beat = Heartbeat(pid=42, updated_at="2026-12-02T12:00:00", last_poll_at="2026-12-02T12:00:00")
    calls: list[tuple[str, str]] = []

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, 12, 1, 0)

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    monkeypatch.setattr(cli, "superwhisper_lock_held", lambda: False)
    monkeypatch.setattr(cli, "read_heartbeat", lambda path: beat)
    monkeypatch.setattr(cli, "datetime", FrozenDateTime)
    monkeypatch.setattr(cli, "notify_macos", lambda title, message: calls.append((title, message)))

    assert cli.main(["status"]) == 0

    assert calls == []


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

    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == f"running  {URL}  (started 12:05)  waiting for Superwhisper\n"
