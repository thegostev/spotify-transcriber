"""Tests for pruning cached audio of finished jobs."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

URL = "https://open.spotify.com/episode/abc123"
NOW = datetime(2026, 12, 18, 12, 0, 0)
STAMP = "[2026-12-18 12:00:00]"

pytestmark = pytest.mark.xfail(strict=True, reason="LAG-1419")


def _audio(tmp_path: Path, name: str) -> Path:
    path = tmp_path / "data" / "audio" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"audio")
    return path


def _finished_job(store, url: str, state: str, audio: Path | None, finished_at: datetime):
    from podscribe.queue import claim_next, enqueue, finish

    enqueue(store, url)
    return finish(store, claim_next(store), state, audio_path=audio, now=finished_at)


def _store(config_factory):
    from podscribe.queue import open_store

    config = config_factory()
    return config, open_store(config.paths["data_dir"])


def test_prune_audio_deletes_old_finished_audio_and_logs_timestamped_lines(config_factory, tmp_path):
    from podscribe.cache import prune_audio

    config, store = _store(config_factory)
    old = NOW - timedelta(days=8)
    paths = [
        _audio(tmp_path, "done.mp3"),
        _audio(tmp_path, "unmatched.mp3"),
        _audio(tmp_path, "failed.mp3"),
    ]
    for index, (state, path) in enumerate(zip(("done", "unmatched", "failed"), paths, strict=True)):
        _finished_job(store, f"{URL}-{index}", state, path, old)
    lines: list[str] = []

    pruned = prune_audio(store, config.paths["data_dir"], 7, dry_run=False, log=lines.append, now=NOW)

    assert set(pruned) == set(paths)
    assert not any(path.exists() for path in paths)
    assert len(lines) == 3
    for path in paths:
        matching = [line for line in lines if str(path) in line]
        assert matching and matching[0].startswith(STAMP)


def test_prune_audio_keeps_audio_finished_inside_the_keep_window(config_factory, tmp_path):
    from podscribe.cache import prune_audio

    config, store = _store(config_factory)
    recent = _audio(tmp_path, "recent.mp3")
    boundary = _audio(tmp_path, "boundary.mp3")
    _finished_job(store, URL, "done", recent, NOW - timedelta(days=6))
    _finished_job(store, URL + "-two", "failed", boundary, NOW - timedelta(days=7))

    pruned = prune_audio(store, config.paths["data_dir"], 7, dry_run=False, log=lambda _: None, now=NOW)

    assert pruned == []
    assert recent.exists() and boundary.exists()


def test_prune_audio_never_deletes_audio_referenced_by_queued_or_running_jobs(config_factory, tmp_path):
    from podscribe.cache import prune_audio
    from podscribe.queue import enqueue

    config, store = _store(config_factory)
    old = NOW - timedelta(days=30)
    queued_audio = _audio(tmp_path, "queued.mp3")
    running_audio = _audio(tmp_path, "running.mp3")
    _finished_job(store, URL, "done", queued_audio, old)
    _finished_job(store, URL + "-two", "done", running_audio, old)
    enqueue(store, URL + "-queue")
    enqueue(store, URL + "-run")
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE jobs SET audio_path = ?, finished_at = ? WHERE episode_url = ?",
            (str(queued_audio), old.isoformat(timespec="seconds"), URL + "-queue"),
        )
        connection.execute(
            "UPDATE jobs SET state = 'running', audio_path = ?, finished_at = ? WHERE episode_url = ?",
            (str(running_audio), old.isoformat(timespec="seconds"), URL + "-run"),
        )

    pruned = prune_audio(store, config.paths["data_dir"], 7, dry_run=False, log=lambda _: None, now=NOW)

    assert pruned == []
    assert queued_audio.exists() and running_audio.exists()


def test_prune_audio_dry_run_reports_the_same_paths_without_deleting(config_factory, tmp_path):
    from podscribe.cache import prune_audio

    config, store = _store(config_factory)
    path = _audio(tmp_path, "old.mp3")
    _finished_job(store, URL, "done", path, NOW - timedelta(days=8))
    lines: list[str] = []

    pruned = prune_audio(store, config.paths["data_dir"], 7, dry_run=True, log=lines.append, now=NOW)

    assert pruned == [path]
    assert path.exists()
    assert len(lines) == 1
    assert lines[0].startswith(STAMP)
    assert str(path) in lines[0]


def test_prune_audio_skips_missing_files_and_jobs_without_audio(config_factory, tmp_path):
    from podscribe.cache import prune_audio

    config, store = _store(config_factory)
    old = NOW - timedelta(days=8)
    _finished_job(store, URL, "done", tmp_path / "data" / "audio" / "gone.mp3", old)
    _finished_job(store, URL + "-two", "failed", None, old)
    lines: list[str] = []

    pruned = prune_audio(store, config.paths["data_dir"], 7, dry_run=False, log=lines.append, now=NOW)

    assert pruned == []
    assert lines == []


def test_prune_audio_resolves_a_relative_audio_path_against_the_data_dir(config_factory, tmp_path):
    from podscribe.cache import prune_audio

    config, store = _store(config_factory)
    path = _audio(tmp_path, "relative.mp3")
    _finished_job(store, URL, "done", Path("audio/relative.mp3"), NOW - timedelta(days=8))

    pruned = prune_audio(store, config.paths["data_dir"], 7, dry_run=False, log=lambda _: None, now=NOW)

    assert pruned == [path]
    assert not path.exists()
