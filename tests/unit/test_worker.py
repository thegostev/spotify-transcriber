"""Tests for draining the queue through the add pipeline."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from podscribe.analyzer import AnalyzerResult
from podscribe.models import EpisodeRef, Segment, Transcript

URL = "https://open.spotify.com/episode/abc123"
FIXED_NOW = datetime(2026, 11, 20, 12, 0, 0)

SPOTIFY_HTML = """
<html><head>
  <meta property="og:title" content="MCP, CLIs and agents">
  <meta property="og:description" content="Talk Python To Me · Episode">
  <meta property="og:url" content="https://open.spotify.com/episode/abc123">
  <meta name="music:release_date" content="2026-10-15T00:00:00Z">
</head></html>
"""

ITUNES_JSON = {
    "results": [
        {
            "collectionName": "Talk Python To Me",
            "trackName": "Talk Python To Me",
            "feedUrl": "https://feeds.example/talkpython",
        }
    ]
}

FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>Talk Python To Me</title>
    <item>
      <title>MCP, CLIs and agents</title>
      <pubDate>Thu, 15 Oct 2026 00:00:00 GMT</pubDate>
      <itunes:duration>00:10:00</itunes:duration>
      <enclosure url="https://cdn.example/tp569.mp3" type="audio/mpeg" length="1"/>
    </item>
  </channel>
</rss>
"""


class FakeClient:
    """Serve the three intake responses and write a stand-in audio file."""

    def get_text(self, url: str) -> str:
        if url == URL:
            return SPOTIFY_HTML
        if url == "https://feeds.example/talkpython":
            return FEED_XML
        raise AssertionError(f"unexpected URL {url}")

    def get_json(self, url: str):
        return ITUNES_JSON

    def download(self, url: str, destination: Path) -> Path:
        destination.write_bytes(b"ID3 fake audio")
        return destination


class FakeAnalyzer:
    """Return one fixed transcript and analysis."""

    def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
        transcript = Transcript(
            segments=(Segment(start_seconds=0.0, text="Hello and welcome."),),
            language="en",
            model="Podcast",
            transcribed_at=FIXED_NOW,
        )
        return AnalyzerResult(transcript=transcript, analysis=None, analyzer="command")


def store_for(config):
    from podscribe.queue import open_store

    return open_store(config.paths["data_dir"])


def test_append_log_writes_a_timestamped_line(tmp_path):
    from podscribe.worker import append_log

    path = tmp_path / "logs" / "podscribe.log"
    append_log(path, "hello", now=datetime(2026, 11, 20, 12, 1, 2))

    assert path.read_text(encoding="utf-8") == "[2026-11-20 12:01:02] hello\n"


def test_run_jobs_writes_a_note_and_marks_the_job_done(config_factory):
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)
    lines: list[str] = []

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lines.append,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "done"
    assert job.note_path is not None and Path(job.note_path).exists()
    assert lines[0] == f"start {URL}"
    assert lines[-1] == f"done {URL} -> {job.note_path}"


def test_run_jobs_marks_an_existing_note_done(config_factory):
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    config = config_factory()
    existing = Path(config.paths["output_dir"]) / "26-10-15 MCP, CLIs and agents.md"
    existing.write_text(f'---\nspotify_url: "{URL}"\n---\n\nbody\n', encoding="utf-8")
    store = store_for(config)
    enqueue(store, URL)

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "done"
    assert job.note_path == str(existing)


def run_once(config, store, *, client):
    from podscribe.worker import run_jobs

    lines: list[str] = []
    run_jobs(
        config,
        store=store,
        client=client,
        analyzer=FakeAnalyzer(),
        log=lines.append,
        once=True,
        now=lambda: FIXED_NOW,
    )
    return lines


def test_run_jobs_marks_an_unmatched_episode(config_factory):
    from podscribe.queue import enqueue, list_jobs

    class WrongTitleClient(FakeClient):
        def get_text(self, url: str) -> str:
            text = super().get_text(url)
            if url == URL:
                return text.replace('content="MCP, CLIs and agents"', 'content="Another episode"')
            return text

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)

    lines = run_once(config, store, client=WrongTitleClient())

    job = list_jobs(store)[0]
    assert job.state == "unmatched"
    assert job.reason == "unmatched episode: Another episode"
    assert lines[-1] == f"unmatched {URL}: Another episode"


def test_run_jobs_marks_a_show_without_a_feed_failed(config_factory):
    from podscribe.queue import enqueue, list_jobs

    class NoFeedClient(FakeClient):
        def get_json(self, url: str):
            return {"results": []}

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)

    run_once(config, store, client=NoFeedClient())

    job = list_jobs(store)[0]
    assert job.state == "failed"
    assert job.reason == "no public feed for show: Talk Python To Me"


def test_run_jobs_records_an_analyzer_error_from_the_pipeline(config_factory):
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    class ExplodingAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            raise RuntimeError("analyzer boom")

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)
    lines: list[str] = []

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=ExplodingAnalyzer(),
        log=lines.append,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "failed"
    assert job.reason == "analyzer boom"
    assert lines[0] == f"start {URL}"
    assert f"failed {URL}: analyzer boom" in lines


def test_run_jobs_marks_the_owner_around_the_analyzer(config_factory):
    from podscribe.owner import owner_job, owner_path
    from podscribe.queue import enqueue
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)
    marker = owner_path(config.paths["data_dir"])
    seen: list[int | None] = []

    class OwnerCheckingAnalyzer(FakeAnalyzer):
        def analyze(self, audio, ref):
            seen.append(owner_job(marker))
            return super().analyze(audio, ref)

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=OwnerCheckingAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    assert seen == [1]
    assert not marker.exists()


def test_run_jobs_requeues_a_stale_running_job_before_it_polls(config_factory):
    from podscribe.queue import claim_next, enqueue, list_jobs
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)
    claim_next(store, now=FIXED_NOW - timedelta(hours=7))
    lines: list[str] = []

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lines.append,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "done"
    assert lines[0] == f"requeued {URL} after a stale run"
    assert lines[1] == f"start {URL}"


def test_run_jobs_records_the_audio_path_of_a_done_job(config_factory):
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "done"
    assert job.audio_path is not None and Path(job.audio_path).exists()
    assert Path(job.audio_path).parent == Path(config.paths["data_dir"]) / "audio"


def test_run_jobs_records_the_audio_path_of_an_analyzer_failure(config_factory):
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    class ExplodingAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            raise RuntimeError("analyzer boom")

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=ExplodingAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "failed"
    assert job.audio_path is not None and Path(job.audio_path).exists()


def test_run_jobs_records_no_audio_path_for_an_unmatched_job(config_factory):
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    class WrongTitleClient(FakeClient):
        def get_text(self, url: str) -> str:
            text = super().get_text(url)
            if url == URL:
                return text.replace('content="MCP, CLIs and agents"', 'content="Another episode"')
            return text

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)

    run_jobs(
        config,
        store=store,
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert job.state == "unmatched"
    assert job.audio_path is None


def _old_audio_job(config, store, name: str, *, age: timedelta) -> Path:
    from podscribe.queue import claim_next, enqueue, finish

    audio = Path(config.paths["data_dir"]) / "audio" / name
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"old audio")
    enqueue(store, f"{URL}-{name}")
    finish(store, claim_next(store), "done", audio_path=audio, now=FIXED_NOW - age)
    return audio


def test_run_jobs_prunes_old_audio_before_claiming_jobs(config_factory):
    from podscribe.queue import enqueue
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    old_audio = _old_audio_job(config, store, "old.mp3", age=timedelta(days=8))
    enqueue(store, URL)
    lines: list[str] = []

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lines.append,
        once=True,
        now=lambda: FIXED_NOW,
    )

    assert not old_audio.exists()
    deleted = [line for line in lines if "deleted audio" in line and str(old_audio) in line]
    assert len(deleted) == 1
    assert lines.index(deleted[0]) < lines.index(f"start {URL}")


def test_run_jobs_prunes_old_audio_after_each_processed_job(config_factory):
    from podscribe.queue import enqueue
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    clock = [FIXED_NOW]

    class AdvancingAnalyzer(FakeAnalyzer):
        def analyze(self, audio, ref):
            clock[0] = FIXED_NOW + timedelta(days=2)
            return super().analyze(audio, ref)

    recent_audio = _old_audio_job(config, store, "recent.mp3", age=timedelta(days=6))
    enqueue(store, URL)
    lines: list[str] = []

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=AdvancingAnalyzer(),
        log=lines.append,
        once=True,
        now=lambda: clock[0],
    )

    assert not recent_audio.exists()
    deleted = [line for line in lines if "deleted audio" in line and str(recent_audio) in line]
    assert len(deleted) == 1
    assert lines[-1] == deleted[0]
    assert lines.index(deleted[0]) > next(
        index for index, line in enumerate(lines) if line.startswith(f"done {URL} -> ")
    )


def test_run_jobs_uses_the_configured_audio_keep_days(config_factory):
    from dataclasses import replace

    from podscribe.queue import enqueue
    from podscribe.worker import run_jobs

    base = config_factory()
    config = replace(base, paths={**base.paths, "audio_keep_days": 2})
    store = store_for(config)
    old_audio = _old_audio_job(config, store, "three-days.mp3", age=timedelta(days=3))
    enqueue(store, URL)

    run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    assert not old_audio.exists()


@pytest.mark.xfail(strict=True, reason="LAG-1424")
def test_run_jobs_writes_a_heartbeat_on_each_poll(config_factory):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat
    from podscribe.worker import run_jobs

    config = config_factory()
    run_jobs(
        config,
        store=store_for(config),
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    beat = read_heartbeat(heartbeat_path(config.paths["data_dir"]))
    assert beat is not None
    assert beat.timestamp == FIXED_NOW
    assert beat.last_poll == FIXED_NOW
    assert beat.pid == os.getpid()
    assert beat.current_job_id is None
    assert beat.analyzer_deadline is None


@pytest.mark.xfail(strict=True, reason="LAG-1424")
def test_run_jobs_marks_the_claimed_job_on_the_heartbeat(config_factory):
    from podscribe.heartbeat import heartbeat_path, read_heartbeat
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)
    path = heartbeat_path(config.paths["data_dir"])
    seen: list = []

    class ReadingClient(FakeClient):
        def get_text(self, url: str) -> str:
            if url == URL:
                seen.append(read_heartbeat(path))
            return super().get_text(url)

    run_jobs(
        config,
        store=store,
        client=ReadingClient(),
        analyzer=FakeAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: FIXED_NOW,
    )

    job = list_jobs(store)[0]
    assert seen
    assert seen[0] is not None
    assert seen[0].current_job_id == job.id
    assert seen[0].analyzer_deadline is None
    assert seen[0].last_poll == FIXED_NOW


@pytest.mark.xfail(strict=True, reason="LAG-1424")
def test_analyzer_wrapper_records_the_job_and_deadline_when_analyze_starts(config_factory):
    from dataclasses import replace

    from podscribe.heartbeat import heartbeat_path, is_stale, read_heartbeat
    from podscribe.queue import enqueue, list_jobs
    from podscribe.worker import run_jobs

    base = config_factory()
    config = replace(
        base,
        analyzer={"backend": "command", "command": {"argv": ["fake", "{audio}"], "timeout_seconds": 7200}},
    )
    store = store_for(config)
    enqueue(store, URL)
    path = heartbeat_path(config.paths["data_dir"])
    clock = [FIXED_NOW]
    seen: list = []

    class SlowDownloadClient(FakeClient):
        def download(self, url: str, destination: Path) -> Path:
            clock[0] = FIXED_NOW + timedelta(minutes=10)
            return super().download(url, destination)

    class ReadingAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            seen.append(read_heartbeat(path))
            return super().analyze(audio, ref)

    run_jobs(
        config,
        store=store,
        client=SlowDownloadClient(),
        analyzer=ReadingAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: clock[0],
    )

    job = list_jobs(store)[0]
    started = FIXED_NOW + timedelta(minutes=10)
    beat = seen[0]
    assert beat is not None
    assert beat.current_job_id == job.id
    assert beat.timestamp == started
    assert beat.analyzer_deadline == started + timedelta(seconds=7200)
    assert is_stale(beat, now=started + timedelta(minutes=30)) is False
    after = read_heartbeat(path)
    assert after is not None
    assert after.current_job_id is None
    assert after.analyzer_deadline is None


@pytest.mark.xfail(strict=True, reason="LAG-1424")
def test_run_jobs_writes_an_idle_heartbeat_after_each_job(config_factory, monkeypatch):
    import podscribe.worker as worker
    from podscribe.heartbeat import heartbeat_path, read_heartbeat
    from podscribe.queue import enqueue

    config = config_factory()
    store = store_for(config)
    enqueue(store, URL)
    path = heartbeat_path(config.paths["data_dir"])
    clock = [FIXED_NOW]
    pruned: list = []

    class AdvancingAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            clock[0] = FIXED_NOW + timedelta(minutes=5)
            return super().analyze(audio, ref)

    real_prune = worker._prune_audio

    def reading_prune(config, *, store, log, now):
        pruned.append(read_heartbeat(path))
        return real_prune(config, store=store, log=log, now=now)

    monkeypatch.setattr(worker, "_prune_audio", reading_prune)

    worker.run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=AdvancingAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: clock[0],
    )

    beat = pruned[-1]
    assert beat is not None
    assert beat.current_job_id is None
    assert beat.analyzer_deadline is None
    assert beat.timestamp == FIXED_NOW + timedelta(minutes=5)


@pytest.mark.xfail(strict=True, reason="LAG-1424")
def test_a_held_superwhisper_lock_refreshes_the_heartbeat_until_analyze_starts(config_factory, monkeypatch):
    from dataclasses import replace

    import podscribe.worker as worker
    from podscribe.heartbeat import heartbeat_path, is_stale, read_heartbeat
    from podscribe.queue import enqueue, list_jobs

    base = config_factory()
    config = replace(
        base,
        analyzer={
            "backend": "superwhisper",
            "superwhisper": {"wf_path": str(base.source.parent), "mode_key": "podcast", "timeout_seconds": 600},
        },
    )
    store = store_for(config)
    enqueue(store, URL)
    path = heartbeat_path(config.paths["data_dir"])
    clock = [FIXED_NOW]
    lock_calls = [0]
    waits: list = []
    analyzed: list = []

    def locked() -> bool:
        lock_calls[0] += 1
        return lock_calls[0] <= 2

    def fake_sleep(seconds: float) -> None:
        waits.append((seconds, read_heartbeat(path)))
        clock[0] += timedelta(seconds=10)

    class ReadingAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            analyzed.append(read_heartbeat(path))
            return super().analyze(audio, ref)

    monkeypatch.setattr(worker, "superwhisper_lock_held", locked, raising=False)
    monkeypatch.setattr(worker.time, "sleep", fake_sleep)

    worker.run_jobs(
        config,
        store=store,
        client=FakeClient(),
        analyzer=ReadingAnalyzer(),
        log=lambda line: None,
        once=True,
        now=lambda: clock[0],
    )

    job = list_jobs(store)[0]
    assert len(waits) == 2
    for seconds, beat in waits:
        assert seconds > 0
        assert beat is not None
        assert beat.current_job_id == job.id
        assert beat.analyzer_deadline is None
        assert is_stale(beat, now=beat.timestamp + timedelta(seconds=seconds)) is False
    started = FIXED_NOW + timedelta(seconds=20)
    seen = analyzed[0]
    assert seen is not None
    assert seen.current_job_id == job.id
    assert seen.timestamp == started
    assert seen.analyzer_deadline == started + timedelta(seconds=600)
