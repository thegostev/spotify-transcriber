"""Drain the queue through the add pipeline, one episode at a time."""

from __future__ import annotations

import os
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from podscribe.analyzer import DEFAULT_TIMEOUT_SECONDS, Analyzer, AnalyzerResult
from podscribe.cache import prune_audio
from podscribe.cli import add_episode, superwhisper_lock_held
from podscribe.config import AUDIO_KEEP_DAYS_DEFAULT, Config
from podscribe.heartbeat import Heartbeat, heartbeat_path, write_heartbeat
from podscribe.http import HttpClientLike
from podscribe.models import EpisodeRef
from podscribe.queue import DONE, FAILED, UNMATCHED, Job, Store, claim_next, finish, requeue_stale

POLL_SECONDS = 60.0
LOCK_POLL_SECONDS = 5.0
LOG_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
TRACEBACK_TAIL_LINES = 5

Log = Callable[[str], None]
Clock = Callable[[], datetime]


def append_log(log_file: Path | str, line: str, *, now: datetime | None = None) -> None:
    """Append one timestamped line to the log file, creating its directory."""
    path = Path(log_file).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime(LOG_TIME_FORMAT)
    with path.open("a", encoding="utf-8") as sink:
        sink.write(f"[{stamp}] {line}\n")


def process_job(
    config: Config, job: Job, *, store: Store, client: HttpClientLike,
    analyzer: Analyzer, log: Log, now: datetime,
) -> Job:
    """Run one claimed job through the add pipeline and record the result."""
    log(f"start {job.episode_url}")
    try:
        outcome = add_episode(
            job.episode_url, config, client=client, analyzer=analyzer,
            dry_run=False, now=now, job_id=job.id,
        )
    except Exception as exc:
        log(f"failed {job.episode_url}: {exc}")
        for line in traceback.format_exc().strip().splitlines()[-TRACEBACK_TAIL_LINES:]:
            log(f"  {line}")
        return finish(store, job, FAILED, reason=str(exc), now=now)
    if outcome.status in ("done", "already_done"):
        log(f"done {job.episode_url} -> {outcome.episode_note}")
        return finish(store, job, DONE, note_path=outcome.episode_note, audio_path=outcome.audio_path, now=now)
    if outcome.status == "unmatched":
        reason = f"unmatched episode: {outcome.ref.episode_title}"
        log(f"unmatched {job.episode_url}: {outcome.ref.episode_title}")
        return finish(store, job, UNMATCHED, reason=reason, audio_path=outcome.audio_path, now=now)
    if outcome.status == "no_feed":
        reason = f"no public feed for show: {outcome.ref.show}"
    elif outcome.status == "failed":
        reason = outcome.detail or outcome.reason or "add failed"
    else:
        reason = f"add ended as {outcome.status}"
    log(f"failed {job.episode_url}: {reason}")
    return finish(store, job, FAILED, reason=reason, audio_path=outcome.audio_path, now=now)


def _prune_audio(config: Config, *, store: Store, log: Log, now: datetime) -> list[Path]:
    """Delete audio of finished jobs past ``paths.audio_keep_days``.

    Args:
        config: The validated configuration.
        store: The queue database.
        log: Sink for each deletion line.
        now: Current time used to decide which jobs are past the window.

    Returns:
        The audio paths deleted.
    """
    keep_days = config.paths.get("audio_keep_days", AUDIO_KEEP_DAYS_DEFAULT)
    return prune_audio(
        store, config.paths["data_dir"], keep_days, dry_run=False, log=log, now=now,
    )


def _beat(
    path: Path, *, at: datetime, last_poll: datetime | None,
    job_id: int | None = None, deadline: datetime | None = None,
) -> None:
    """Write one heartbeat snapshot for the worker loop."""
    heartbeat = Heartbeat(
        timestamp=at, pid=os.getpid(), last_poll=last_poll, current_job_id=job_id, analyzer_deadline=deadline,
    )
    write_heartbeat(path, heartbeat)


def _analyzer_timeout(config: Config) -> float:
    """Return the active analyzer's timeout in seconds, or its default."""
    backend = config.analyzer.get("backend")
    options = config.analyzer.get(backend) if isinstance(backend, str) else None
    if isinstance(options, dict) and "timeout_seconds" in options:
        return float(options["timeout_seconds"])
    return DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True, slots=True)
class _HeartbeatAnalyzer:
    """Wrap an analyzer to record the active job and deadline on the heartbeat."""

    analyzer: Analyzer
    path: Path
    job_id: int
    timeout_seconds: float
    now: Clock
    last_poll: datetime | None
    wait_for_lock: bool

    def _update(self, *, at: datetime | None = None, deadline: datetime | None = None) -> None:
        _beat(self.path, at=at or self.now(), last_poll=self.last_poll, job_id=self.job_id, deadline=deadline)

    def analyze(self, audio: Path, ref: EpisodeRef) -> AnalyzerResult:
        """Record the job and a fresh deadline when analyze starts, after lock waits."""
        if self.wait_for_lock:
            while superwhisper_lock_held():
                self._update()
                time.sleep(LOCK_POLL_SECONDS)
        started = self.now()
        self._update(at=started, deadline=started + timedelta(seconds=self.timeout_seconds))
        try:
            return self.analyzer.analyze(audio, ref)
        finally:
            self._update(deadline=None)


def run_jobs(
    config: Config, *, store: Store, client: HttpClientLike, analyzer: Analyzer, log: Log,
    once: bool = False, poll_seconds: float = POLL_SECONDS, now: Clock = datetime.now,
) -> list[Job]:
    """Process queued jobs one at a time; with ``once`` drain the queue first.

    Prunes cached audio once before claiming jobs and after every processed
    job, keeping the cache bounded without a separate timer. Writes the worker
    heartbeat on start, on every poll, on claim and after each job.

    Args:
        config: The validated configuration.
        store: The queue database.
        client: HTTP client passed to the add pipeline.
        analyzer: The configured analyzer.
        log: Sink for one line per event; the CLI wraps it in the log file.
        once: Process the currently queued jobs and return instead of polling.
        poll_seconds: Sleep between empty polls, when not ``once``.
        now: Clock for job timestamps; tests inject a fake.

    Returns:
        The jobs processed in this call, in claim order.
    """
    path = heartbeat_path(config.paths["data_dir"])
    timeout_seconds = _analyzer_timeout(config)
    wait_for_lock = config.analyzer.get("backend") == "superwhisper"
    last_poll: datetime | None = None
    _beat(path, at=now(), last_poll=last_poll)
    for stale in requeue_stale(store, now=now()):
        log(f"requeued {stale.episode_url} after a stale run")
    _prune_audio(config, store=store, log=log, now=now())
    processed: list[Job] = []
    while True:
        last_poll = now()
        _beat(path, at=last_poll, last_poll=last_poll)
        job = claim_next(store, now=last_poll)
        if job is None:
            if once:
                return processed
            time.sleep(poll_seconds)
            continue
        _beat(path, at=now(), last_poll=last_poll, job_id=job.id)
        wrapped = _HeartbeatAnalyzer(
            analyzer, path=path, job_id=job.id, timeout_seconds=timeout_seconds,
            now=now, last_poll=last_poll, wait_for_lock=wait_for_lock,
        )
        processed.append(process_job(config, job, store=store, client=client, analyzer=wrapped, log=log, now=now()))
        _beat(path, at=now(), last_poll=last_poll)
        _prune_audio(config, store=store, log=log, now=now())
