"""Tests for the `podscribe add` pipeline: link -> feed -> audio -> notes."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from podscribe.analyzer import AnalyzerResult
from podscribe.config import Config
from podscribe.models import EpisodeRef, Segment, Transcript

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

    def __init__(self) -> None:
        self.downloads: list[str] = []

    def get_text(self, url: str) -> str:
        if url == "https://open.spotify.com/episode/abc123":
            return SPOTIFY_HTML
        if url == "https://feeds.example/talkpython":
            return FEED_XML
        raise AssertionError(f"unexpected URL {url}")

    def get_json(self, url: str):
        assert url.startswith("https://itunes.example/search")
        return ITUNES_JSON

    def download(self, url: str, destination: Path) -> Path:
        self.downloads.append(url)
        destination.write_bytes(b"ID3 fake audio")
        return destination


class FakeAnalyzer:
    """Return a fixed result and remember the audio path it was given."""

    def __init__(self) -> None:
        self.audio: Path | None = None

    def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
        self.audio = audio
        transcript = Transcript(
            segments=(Segment(start_seconds=0.0, text="Hello and welcome."),),
            language="en",
            model="Podcast",
            transcribed_at=datetime(2026, 11, 20, 22, 0, 0),
        )
        return AnalyzerResult(transcript=transcript, analysis="## TL;DR\n- One idea.", analyzer="command")


def make_config(tmp_path: Path, *, output: Path | None = None, macos: bool = False) -> Config:
    """Build a Config with temp paths, no real filesystem or network."""
    output_dir = output or tmp_path / "out"
    output_dir.mkdir(parents=True, exist_ok=True)
    return Config(
        paths={
            "output_dir": str(output_dir),
            "failure_notes_dir": str(tmp_path / "failures"),
            "data_dir": str(tmp_path / "data"),
            "log_file": str(tmp_path / "data" / "podscribe.log"),
        },
        intake={
            "itunes_search_url": "https://itunes.example/search",
            "match_window_days": 2,
            "user_agent": "podscribe-test",
        },
        analyzer={"backend": "command", "command": {"argv": ["fake", "{audio}"]}},
        speech={},
        llm={},
        notifications={"macos": macos},
        remote={"transport": "rex", "rex_host": "mini", "rex_session": "p", "ssh_target": "h@m"},
        source=tmp_path / "config.yaml",
    )


def test_add_episode_dry_run_resolves_without_download_or_write(tmp_path):
    from podscribe.cli import add_episode

    client = FakeClient()
    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=client,
        analyzer=FakeAnalyzer(),
        dry_run=True,
    )

    assert outcome.status == "planned"
    assert outcome.episode_note is not None
    assert outcome.episode_note.name == "26-10-15 MCP, CLIs and agents.md"
    assert not outcome.episode_note.exists()
    assert outcome.analysis_note is not None
    assert not outcome.analysis_note.exists()
    assert client.downloads == []


def test_add_episode_writes_episode_and_analysis_notes(tmp_path):
    from podscribe.cli import add_episode

    client = FakeClient()
    analyzer = FakeAnalyzer()
    config = make_config(tmp_path)

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123", config, client=client, analyzer=analyzer, dry_run=False
    )

    assert outcome.status == "done"
    assert analyzer.audio is not None and analyzer.audio.exists()
    assert client.downloads == ["https://cdn.example/tp569.mp3"]
    episode = outcome.episode_note.read_text(encoding="utf-8")
    analysis = outcome.analysis_note.read_text(encoding="utf-8")
    assert 'show: "Talk Python To Me"' in episode
    assert "publish_date: 2026-10-15" in episode
    assert 'analyzer: "command"' in episode
    assert "[00:00:00] Hello and welcome." in episode
    assert 'episode_note: "[[26-10-15 MCP, CLIs and agents]]"' in analysis
    assert "## TL;DR" in analysis


def test_add_episode_analysis_write_failure_leaves_no_episode_note(tmp_path, monkeypatch):
    import os

    from podscribe.cli import add_episode

    real_replace = os.replace

    def fail_analysis_write(source, destination):
        if str(destination).endswith(" - Analysis.md"):
            raise OSError("disk full")
        real_replace(source, destination)

    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", fail_analysis_write)
        failed = add_episode(
            "https://open.spotify.com/episode/abc123",
            make_config(tmp_path),
            client=FakeClient(),
            analyzer=FakeAnalyzer(),
        )

    assert failed.status == "failed"
    assert failed.reason == "write"
    assert list((tmp_path / "out").glob("*.md")) == []

    retried = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
    )

    assert retried.status == "done"
    assert retried.episode_note.exists()
    assert retried.analysis_note.exists()


def test_add_episode_without_analysis_writes_one_note(tmp_path):
    from podscribe.cli import add_episode

    class NoAnalysisAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            result = super().analyze(audio, ref)
            return AnalyzerResult(transcript=result.transcript, analysis=None, analyzer="command")

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=FakeClient(),
        analyzer=NoAnalysisAnalyzer(),
        dry_run=False,
    )

    assert outcome.status == "done"
    assert outcome.analysis_note is None
    assert outcome.episode_note.exists()
    assert list(outcome.episode_note.parent.glob("*Analysis*")) == []


def test_add_episode_reports_an_unmatched_episode(tmp_path):
    from podscribe.cli import add_episode

    class WrongTitleClient(FakeClient):
        def get_text(self, url: str) -> str:
            return super().get_text(url).replace("MCP, CLIs and agents</title>", "Another episode</title>")

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        dry_run=False,
    )

    assert outcome.status == "unmatched"
    assert outcome.episode_note is None


def _write_config(tmp_path: Path) -> Path:
    """Write a config.yaml that load_config accepts, with temp paths."""
    import yaml

    config = make_config(tmp_path)
    data = {
        "paths": config.paths,
        "intake": config.intake,
        "analyzer": config.analyzer,
        "notifications": config.notifications,
        "remote": config.remote,
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_main_add_queues_the_link_without_building_the_analyzer(tmp_path, capsys, monkeypatch):
    import podscribe.cli as cli
    from podscribe.queue import list_jobs, open_store

    def explode(*args, **kwargs):
        raise AssertionError("analyzer built for add")

    monkeypatch.setattr(cli, "build_analyzer", explode)
    exit_code = cli.main(
        ["add", "https://open.spotify.com/episode/abc123", "--config", str(_write_config(tmp_path))]
    )

    assert exit_code == 0
    assert capsys.readouterr().out == "queued: https://open.spotify.com/episode/abc123\n"
    assert list_jobs(open_store(str(tmp_path / "data")))[0].state == "queued"


def test_main_add_reports_an_already_done_link(tmp_path, capsys):
    from podscribe.cli import main
    from podscribe.queue import claim_next, enqueue, finish, open_store

    store = open_store(str(tmp_path / "data"))
    enqueue(store, "https://open.spotify.com/episode/abc123")
    finish(store, claim_next(store), "done", note_path=tmp_path / "out" / "episode.md")

    exit_code = main(
        ["add", "https://open.spotify.com/episode/abc123", "--config", str(_write_config(tmp_path))]
    )

    assert exit_code == 0
    assert capsys.readouterr().out == f"already done: {tmp_path / 'out' / 'episode.md'}\n"


def test_main_add_treats_two_shares_of_one_episode_as_one_job(tmp_path, capsys):
    from podscribe.cli import main

    config = str(_write_config(tmp_path))
    first = main(["add", "https://open.spotify.com/episode/abc123?si=first", "--config", config])
    second = main(["add", "https://open.spotify.com/episode/abc123?si=second", "--config", config])

    assert first == 0
    assert second == 0
    assert capsys.readouterr().out == (
        "queued: https://open.spotify.com/episode/abc123\n"
        "already queued: https://open.spotify.com/episode/abc123\n"
    )


def test_main_add_dry_run_writes_nothing(tmp_path, capsys):
    from podscribe.cli import main

    exit_code = main(
        [
            "add",
            "https://open.spotify.com/episode/abc123",
            "--dry-run",
            "--config",
            str(_write_config(tmp_path)),
        ]
    )

    assert exit_code == 0
    assert capsys.readouterr().out == "would queue: https://open.spotify.com/episode/abc123\n"
    assert not (tmp_path / "data" / "queue.db").exists()


def test_main_requeue_returns_a_finished_job_to_the_queue(tmp_path, capsys):
    from podscribe.cli import main
    from podscribe.queue import claim_next, enqueue, finish, list_jobs, open_store

    store = open_store(str(tmp_path / "data"))
    enqueue(store, "https://open.spotify.com/episode/abc123")
    finish(store, claim_next(store), "failed", reason="boom")

    exit_code = main(
        ["requeue", "https://open.spotify.com/episode/abc123", "--config", str(_write_config(tmp_path))]
    )

    assert exit_code == 0
    assert capsys.readouterr().out == "requeued: https://open.spotify.com/episode/abc123\n"
    assert list_jobs(store)[0].state == "queued"


def test_main_requeue_dry_run_prints_the_target_without_writing(tmp_path, capsys):
    from podscribe.cli import main

    exit_code = main(
        [
            "requeue",
            "https://open.spotify.com/episode/abc123",
            "--dry-run",
            "--config",
            str(_write_config(tmp_path)),
        ]
    )

    assert exit_code == 0
    assert capsys.readouterr().out == "would requeue: https://open.spotify.com/episode/abc123\n"
    assert not (tmp_path / "data" / "queue.db").exists()


def test_main_requeue_refuses_a_running_job(tmp_path, capsys):
    from podscribe.cli import main
    from podscribe.queue import claim_next, enqueue, open_store

    store = open_store(str(tmp_path / "data"))
    enqueue(store, "https://open.spotify.com/episode/abc123")
    claim_next(store)

    exit_code = main(
        ["requeue", "https://open.spotify.com/episode/abc123", "--config", str(_write_config(tmp_path))]
    )

    assert exit_code == 1
    assert capsys.readouterr().err == "refusing to requeue a running job: https://open.spotify.com/episode/abc123\n"


def test_add_episode_fills_a_missing_transcribed_at(tmp_path):
    from podscribe.cli import add_episode

    class UntimedAnalyzer(FakeAnalyzer):
        def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
            result = super().analyze(audio, ref)
            transcript = Transcript(segments=result.transcript.segments, language="en", model="Podcast")
            return AnalyzerResult(transcript=transcript, analysis=None, analyzer="command")

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=FakeClient(),
        analyzer=UntimedAnalyzer(),
        dry_run=False,
        now=datetime(2026, 11, 20, 23, 0, 0),
    )

    assert 'transcribed_at: "2026-11-20T23:00:00"' in outcome.episode_note.read_text(encoding="utf-8")


class WrongTitleClient(FakeClient):
    """Serve a feed whose item title does not match the episode."""

    def get_text(self, url: str) -> str:
        return super().get_text(url).replace("MCP, CLIs and agents</title>", "Another episode</title>")


class NoFeedClient(FakeClient):
    """Serve an iTunes search without a result."""

    def get_json(self, url: str):
        return {"results": []}


class FailingDownloadClient(FakeClient):
    """Fail while writing the audio file."""

    def download(self, url: str, destination: Path) -> Path:
        raise OSError("disk full")


class FailingAnalyzer(FakeAnalyzer):
    """Fail while analyzing the audio."""

    def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
        from podscribe.analyzer import AnalyzerError

        self.audio = audio
        raise AnalyzerError("analyzer exploded")


def test_add_episode_unmatched_writes_failure_note_and_no_episode_note(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
    )

    assert outcome.status == "unmatched"
    assert outcome.reason == "unmatched"
    assert outcome.episode_note is None
    assert outcome.failure_note is not None
    assert outcome.failure_note.name == "_Failed - MCP, CLIs and agents.md"
    assert "unmatched" in outcome.failure_note.read_text(encoding="utf-8")
    assert list((tmp_path / "out").glob("*.md")) == []


def test_add_episode_without_a_feed_writes_an_unmatched_failure_note(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=NoFeedClient(),
        analyzer=FakeAnalyzer(),
    )

    assert outcome.status == "no_feed"
    assert outcome.reason == "unmatched"
    assert outcome.failure_note is not None
    assert outcome.failure_note.exists()
    assert outcome.episode_note is None


def test_add_episode_download_error_writes_a_failure_note(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=FailingDownloadClient(),
        analyzer=FakeAnalyzer(),
    )

    assert outcome.status == "failed"
    assert outcome.reason == "download"
    assert outcome.failure_note is not None
    assert "download" in outcome.failure_note.read_text(encoding="utf-8")
    assert list((tmp_path / "out").glob("*.md")) == []


def test_add_episode_analyzer_error_writes_a_failure_note(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=FakeClient(),
        analyzer=FailingAnalyzer(),
    )

    assert outcome.status == "failed"
    assert outcome.reason == "analyzer"
    assert outcome.failure_note is not None
    assert "analyzer" in outcome.failure_note.read_text(encoding="utf-8")


def test_add_episode_write_error_writes_a_failure_note(tmp_path):
    from podscribe.cli import add_episode

    config = make_config(tmp_path)
    output = Path(config.paths["output_dir"])
    output.rmdir()
    output.write_text("not a directory", encoding="utf-8")

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123", config, client=FakeClient(), analyzer=FakeAnalyzer()
    )

    assert outcome.status == "failed"
    assert outcome.reason == "write"
    assert outcome.failure_note is not None
    assert "write" in outcome.failure_note.read_text(encoding="utf-8")


def test_add_episode_failure_note_includes_the_log_tail(tmp_path):
    from podscribe.cli import add_episode

    config = make_config(tmp_path)
    log = Path(config.paths["log_file"])
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("starting\nboom\n", encoding="utf-8")

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123", config, client=WrongTitleClient(), analyzer=FakeAnalyzer()
    )

    assert outcome.failure_note is not None
    assert "boom" in outcome.failure_note.read_text(encoding="utf-8")


def test_add_episode_dry_run_unmatched_writes_nothing(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path, macos=True),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        dry_run=True,
    )

    assert outcome.status == "unmatched"
    assert outcome.failure_note is not None
    assert outcome.failure_note.name == "_Failed - MCP, CLIs and agents.md"
    assert not outcome.failure_note.exists()
    assert not (tmp_path / "failures").exists()


def test_add_episode_failure_note_write_error_degrades_to_stderr(tmp_path, capsys):
    from podscribe.cli import add_episode

    config = make_config(tmp_path)
    Path(config.paths["failure_notes_dir"]).write_text("not a directory", encoding="utf-8")

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123", config, client=WrongTitleClient(), analyzer=FakeAnalyzer()
    )

    assert outcome.status == "unmatched"
    assert outcome.reason == "unmatched"
    assert outcome.failure_note is None
    assert "could not write failure note" in capsys.readouterr().err


def test_add_episode_notifies_once_for_unmatched(tmp_path):
    from podscribe.cli import add_episode

    calls = []
    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path, macos=True),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        notifier=lambda title, message: calls.append((title, message)),
    )

    assert outcome.status == "unmatched"
    assert len(calls) == 1
    assert "unmatched" in calls[0][0]
    assert "MCP, CLIs and agents" in calls[0][1]


def test_add_episode_notifies_when_the_failure_note_cannot_be_written(tmp_path):
    from podscribe.cli import add_episode

    config = make_config(tmp_path, macos=True)
    Path(config.paths["failure_notes_dir"]).write_text("not a directory", encoding="utf-8")
    calls = []

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        config,
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        notifier=lambda title, message: calls.append((title, message)),
    )

    assert outcome.failure_note is None
    assert len(calls) == 1


def test_add_episode_does_not_notify_on_success(tmp_path):
    from podscribe.cli import add_episode

    calls = []
    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path, macos=True),
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        notifier=lambda title, message: calls.append((title, message)),
    )

    assert outcome.status == "done"
    assert calls == []


def test_add_episode_notification_disabled_by_config(tmp_path):
    from podscribe.cli import add_episode

    calls = []
    add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        notifier=lambda title, message: calls.append((title, message)),
    )

    assert calls == []


def test_add_episode_dry_run_does_not_notify(tmp_path):
    from podscribe.cli import add_episode

    calls = []
    add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path, macos=True),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        dry_run=True,
        notifier=lambda title, message: calls.append((title, message)),
    )

    assert calls == []


def test_add_episode_success_removes_the_failure_note(tmp_path):
    from podscribe.cli import add_episode

    config = make_config(tmp_path, macos=True)
    calls = []

    def notifier(title, message):
        calls.append((title, message))

    failed = add_episode(
        "https://open.spotify.com/episode/abc123",
        config,
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
        notifier=notifier,
    )
    assert failed.failure_note is not None
    assert failed.failure_note.exists()

    retried = add_episode(
        "https://open.spotify.com/episode/abc123",
        config,
        client=FakeClient(),
        analyzer=FakeAnalyzer(),
        notifier=notifier,
    )

    assert retried.status == "done"
    assert not failed.failure_note.exists()
    assert len(calls) == 1


def test_add_episode_already_done_removes_the_failure_note(tmp_path):
    from podscribe.cli import add_episode

    config = make_config(tmp_path)
    failed = add_episode(
        "https://open.spotify.com/episode/abc123", config, client=WrongTitleClient(), analyzer=FakeAnalyzer()
    )
    assert failed.failure_note is not None
    note = Path(config.paths["output_dir"]) / "26-10-15 MCP, CLIs and agents.md"
    note.write_text('---\nspotify_url: "https://open.spotify.com/episode/abc123"\n---\n', encoding="utf-8")

    retried = add_episode(
        "https://open.spotify.com/episode/abc123", config, client=FakeClient(), analyzer=FakeAnalyzer()
    )

    assert retried.status == "already_done"
    assert not failed.failure_note.exists()


def test_main_run_reports_the_failure_reason_and_note_path(tmp_path, capsys):
    from podscribe.cli import main

    config_path = str(_write_config(tmp_path))
    assert main(["add", "https://open.spotify.com/episode/abc123", "--config", config_path]) == 0
    assert (
        main(
            ["run", "--once", "--config", config_path],
            client=WrongTitleClient(),
            analyzer=FakeAnalyzer(),
        )
        == 0
    )
    assert "unmatched" in (tmp_path / "data" / "podscribe.log").read_text(encoding="utf-8")

    status = main(["status", "--config", config_path])
    output = capsys.readouterr().out
    assert status == 0
    assert "unmatched" in output
    assert "MCP, CLIs and agents" in output
    notes = sorted((tmp_path / "failures").glob("_Failed - *.md"))
    assert [path.name for path in notes] == ["_Failed - MCP, CLIs and agents.md"]




def test_add_episode_done_outcome_carries_the_audio_path(tmp_path):
    from podscribe.cli import add_episode

    analyzer = FakeAnalyzer()
    outcome = add_episode(
        "https://open.spotify.com/episode/abc123", make_config(tmp_path), client=FakeClient(), analyzer=analyzer
    )

    assert outcome.status == "done"
    assert outcome.audio_path == analyzer.audio
    assert outcome.audio_path is not None and outcome.audio_path.exists()


def test_add_episode_analyzer_failure_carries_the_audio_path(tmp_path):
    from podscribe.cli import add_episode

    analyzer = FailingAnalyzer()
    outcome = add_episode(
        "https://open.spotify.com/episode/abc123", make_config(tmp_path), client=FakeClient(), analyzer=analyzer
    )

    assert outcome.status == "failed"
    assert outcome.reason == "analyzer"
    assert outcome.audio_path == analyzer.audio


def test_add_episode_write_failure_carries_the_audio_path(tmp_path):
    from podscribe.cli import add_episode

    config = make_config(tmp_path)
    output = Path(config.paths["output_dir"])
    output.rmdir()
    output.write_text("not a directory", encoding="utf-8")
    analyzer = FakeAnalyzer()

    outcome = add_episode("https://open.spotify.com/episode/abc123", config, client=FakeClient(), analyzer=analyzer)

    assert outcome.status == "failed"
    assert outcome.reason == "write"
    assert outcome.audio_path == analyzer.audio


def test_add_episode_download_failure_has_no_audio_path(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=FailingDownloadClient(),
        analyzer=FakeAnalyzer(),
    )

    assert outcome.status == "failed"
    assert outcome.reason == "download"
    assert outcome.audio_path is None


def test_add_episode_unmatched_has_no_audio_path(tmp_path):
    from podscribe.cli import add_episode

    outcome = add_episode(
        "https://open.spotify.com/episode/abc123",
        make_config(tmp_path),
        client=WrongTitleClient(),
        analyzer=FakeAnalyzer(),
    )

    assert outcome.status == "unmatched"
    assert outcome.audio_path is None


def test_main_prune_uses_audio_keep_days_from_config(tmp_path, capsys):
    from podscribe.cli import main
    from podscribe.queue import claim_next, enqueue, finish, open_store

    audio = tmp_path / "data" / "audio" / "old.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"audio")
    store = open_store(str(tmp_path / "data"))
    enqueue(store, "https://open.spotify.com/episode/abc123")
    finish(store, claim_next(store), "done", audio_path=audio, now=datetime.now() - timedelta(days=8))

    exit_code = main(["prune", "--config", str(_write_config(tmp_path))])

    assert exit_code == 0
    assert not audio.exists()
    assert "deleted audio" in capsys.readouterr().out
