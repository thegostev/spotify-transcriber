"""Tests for the SQLite queue of episode links."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

URL = "https://open.spotify.com/episode/abc123"
TRACKED_URLS = (
    "https://open.spotify.com/episode/abc123?si=e72ca56168534d0c",
    "https://open.spotify.com/episode/abc123?si=6fa542732dbd4e83",
    "https://open.spotify.com/episode/abc123?utm_source=copy-link",
    "https://open.spotify.com/episode/abc123#t=0",
    "https://open.spotify.com/episode/abc123/",
    "https://Open.Spotify.com/episode/abc123",
)


def test_open_store_places_the_database_in_the_data_dir(tmp_path, config_factory):
    from podscribe.queue import open_store

    store = open_store(config_factory().paths["data_dir"])

    assert store.path == tmp_path / "data" / "queue.db"
    assert store.path.parent.is_dir()


def test_enqueue_adds_a_queued_job(config_factory):
    from podscribe.queue import enqueue, open_store

    store = open_store(config_factory().paths["data_dir"])
    result = enqueue(store, URL, now=datetime(2026, 11, 20, 12, 1, 0))

    assert result.status == "new"
    assert result.job.episode_url == URL
    assert result.job.state == "queued"
    assert result.job.note_path is None
    assert result.job.created_at == "2026-11-20T12:01:00"


def test_list_jobs_returns_the_newest_first(config_factory):
    from podscribe.queue import enqueue, list_jobs, open_store

    store = open_store(config_factory().paths["data_dir"])
    first = enqueue(store, URL).job
    second = enqueue(store, URL + "-two").job

    jobs = list_jobs(store)

    assert [job.id for job in jobs] == [second.id, first.id]
    assert [job.episode_url for job in jobs] == [URL + "-two", URL]


def test_enqueue_skips_a_link_that_is_already_done(config_factory):
    from podscribe.queue import claim_next, enqueue, finish, open_store

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    job = claim_next(store)
    finish(store, job, "done", note_path=Path("/notes/episode.md"))

    result = enqueue(store, URL)

    assert result.status == "already_done"
    assert result.job.note_path == "/notes/episode.md"


def test_enqueue_reports_a_queued_or_running_link(config_factory):
    from podscribe.queue import claim_next, enqueue, open_store

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)

    assert enqueue(store, URL).status == "already_queued"
    claim_next(store)
    assert enqueue(store, URL).status == "already_running"


def test_enqueue_retries_a_failed_link(config_factory):
    from podscribe.queue import claim_next, enqueue, finish, open_store

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    finish(store, claim_next(store), "failed", reason="boom")

    result = enqueue(store, URL)

    assert result.status == "retry"
    assert result.job.state == "queued"
    assert result.job.reason is None
    assert result.job.started_at is None
    assert result.job.finished_at is None


def test_enqueue_collapses_a_tracked_episode_link_to_one_job(config_factory):
    from podscribe.queue import enqueue, list_jobs, open_store

    store = open_store(config_factory().paths["data_dir"])
    first = enqueue(store, TRACKED_URLS[0])

    statuses = [enqueue(store, url).status for url in TRACKED_URLS[1:]]

    assert first.status == "new"
    assert statuses == ["already_queued"] * (len(TRACKED_URLS) - 1)
    assert [job.episode_url for job in list_jobs(store)] == [URL]


def test_enqueue_keeps_a_different_episode_as_a_second_job(config_factory):
    from podscribe.queue import enqueue, list_jobs, open_store

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, TRACKED_URLS[0])

    other = enqueue(store, "https://open.spotify.com/episode/def456?si=abc")

    assert other.status == "new"
    assert [job.episode_url for job in list_jobs(store)] == [
        "https://open.spotify.com/episode/def456",
        URL,
    ]


def test_enqueue_recognises_a_stored_link_with_a_tracking_parameter(config_factory):
    import sqlite3

    from podscribe.queue import enqueue, list_jobs, open_store

    store = open_store(config_factory().paths["data_dir"])
    list_jobs(store)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "INSERT INTO jobs (episode_url, state, created_at) VALUES (?, ?, ?)",
            ("https://open.spotify.com/episode/abc123?si=e72ca56168534d0c", "done", "2026-11-21T08:08:00"),
        )

    result = enqueue(store, URL)

    assert result.status == "already_done"
    assert result.job.episode_url == URL


def test_claim_next_marks_the_oldest_job_running(config_factory):
    from podscribe.queue import claim_next, enqueue, open_store

    store = open_store(config_factory().paths["data_dir"])
    first = enqueue(store, URL).job
    second = enqueue(store, URL + "-two").job

    claimed = claim_next(store, now=datetime(2026, 11, 20, 12, 5, 0))

    assert claimed.id == first.id
    assert claimed.state == "running"
    assert claimed.started_at == "2026-11-20T12:05:00"
    assert claim_next(store).id == second.id
    assert claim_next(store) is None


def test_finish_records_the_final_state_and_time(config_factory):
    from podscribe.queue import claim_next, enqueue, finish, list_jobs, open_store

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    job = claim_next(store)

    finished = finish(
        store, job, "unmatched", reason="unmatched episode: Another", now=datetime(2026, 11, 20, 12, 9, 0)
    )

    assert finished.state == "unmatched"
    assert finished.reason == "unmatched episode: Another"
    assert finished.finished_at == "2026-11-20T12:09:00"
    assert list_jobs(store)[0] == finished


def test_finish_records_the_audio_path(config_factory):
    from podscribe.queue import claim_next, enqueue, finish, list_jobs, open_store

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    job = claim_next(store)

    finished = finish(
        store,
        job,
        "done",
        note_path=Path("/notes/episode.md"),
        audio_path=Path("/audio/episode.mp3"),
    )

    assert finished.audio_path == "/audio/episode.mp3"
    assert list_jobs(store)[0].audio_path == "/audio/episode.mp3"


def test_open_store_adds_the_audio_path_column_to_an_existing_database(config_factory):
    import sqlite3

    from podscribe.queue import list_jobs, open_store

    data_dir = config_factory().paths["data_dir"]
    path = Path(data_dir) / "queue.db"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE jobs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, episode_url TEXT NOT NULL UNIQUE,"
            " state TEXT NOT NULL, note_path TEXT, reason TEXT, created_at TEXT NOT NULL,"
            " started_at TEXT, finished_at TEXT)"
        )
        connection.execute(
            "INSERT INTO jobs (episode_url, state, created_at) VALUES (?, ?, ?)",
            (URL, "done", "2026-11-20T12:00:00"),
        )

    store = open_store(data_dir)

    assert [job.audio_path for job in list_jobs(store)] == [None]


def test_requeue_stale_returns_an_old_running_job_to_the_queue(config_factory):
    from podscribe.queue import claim_next, enqueue, open_store, requeue_stale

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    claim_next(store, now=datetime(2026, 11, 20, 5, 0, 0))

    requeued = requeue_stale(store, now=datetime(2026, 11, 20, 12, 0, 0))

    assert [job.id for job in requeued] == [1]
    assert requeued[0].state == "queued"
    assert requeued[0].started_at is None
    assert requeued[0].reason == "requeued after a stale run"
    assert claim_next(store, now=datetime(2026, 11, 20, 12, 1, 0)) is not None


def test_requeue_stale_leaves_a_fresh_running_job_alone(config_factory):
    from podscribe.queue import claim_next, enqueue, list_jobs, open_store, requeue_stale

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    claim_next(store, now=datetime(2026, 11, 20, 11, 0, 0))

    assert requeue_stale(store, now=datetime(2026, 11, 20, 12, 0, 0)) == []
    assert list_jobs(store)[0].state == "running"


@pytest.mark.parametrize("state", ["done", "failed", "unmatched"])
def test_requeue_returns_a_finished_job_to_the_queue(config_factory, state):
    from podscribe.queue import claim_next, enqueue, finish, open_store, requeue

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    job = finish(store, claim_next(store), state, reason="stopped", now=datetime(2026, 11, 20, 12, 9, 0))

    result = requeue(store, URL)

    assert result.status == "requeued"
    assert result.job.id == job.id
    assert result.job.state == "queued"
    assert result.job.reason is None
    assert result.job.started_at is None
    assert result.job.finished_at is None


def test_requeue_finds_a_done_job_by_its_canonical_url(config_factory):
    import sqlite3

    from podscribe.queue import list_jobs, open_store, requeue

    store = open_store(config_factory().paths["data_dir"])
    list_jobs(store)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "INSERT INTO jobs (episode_url, state, created_at) VALUES (?, ?, ?)",
            ("https://open.spotify.com/episode/abc123?si=e72ca56168534d0c", "done", "2026-11-21T08:08:00"),
        )

    result = requeue(store, TRACKED_URLS[1])

    assert result.status == "requeued"
    assert result.job.episode_url == URL


def test_requeue_accepts_a_job_id(config_factory):
    from podscribe.queue import claim_next, enqueue, finish, open_store, requeue

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    job = finish(store, claim_next(store), "failed", reason="boom")

    result = requeue(store, job.id)

    assert result.status == "requeued"
    assert result.job.id == job.id
    assert result.job.state == "queued"


def test_requeue_refuses_a_running_job(config_factory):
    from podscribe.queue import claim_next, enqueue, open_store, requeue

    store = open_store(config_factory().paths["data_dir"])
    enqueue(store, URL)
    claim_next(store)

    result = requeue(store, URL)

    assert result.status == "running"
    assert result.job.state == "running"
    assert result.job.started_at is not None


def test_requeue_leaves_a_queued_job_alone(config_factory):
    from podscribe.queue import enqueue, open_store, requeue

    store = open_store(config_factory().paths["data_dir"])
    job = enqueue(store, URL).job

    result = requeue(store, URL)

    assert result.status == "already_queued"
    assert result.job == job


def test_requeue_reports_an_unknown_target(config_factory):
    from podscribe.queue import open_store, requeue

    store = open_store(config_factory().paths["data_dir"])

    result = requeue(store, URL)

    assert result.status == "not_found"
    assert result.job is None


def test_requeue_stale_treats_a_missing_start_time_as_stale(config_factory):
    import sqlite3

    from podscribe.queue import list_jobs, open_store, requeue_stale

    store = open_store(config_factory().paths["data_dir"])
    list_jobs(store)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "INSERT INTO jobs (episode_url, state, created_at) VALUES (?, ?, ?)",
            (URL, "running", "2026-11-20T12:00:00"),
        )

    requeued = requeue_stale(store, now=datetime(2026, 11, 20, 12, 1, 0))

    assert [job.state for job in requeued] == ["queued"]
