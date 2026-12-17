"""Tests for the status listing and the shared Superwhisper lock probe."""

from __future__ import annotations

import fcntl
from datetime import datetime

import pytest

from podscribe.queue import Job

URL = "https://open.spotify.com/episode/abc123"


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


@pytest.mark.xfail(strict=True, reason="LAG-1413")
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
