"""Prune cached audio for jobs that finished past the keep window."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from podscribe.failure import log_line
from podscribe.queue import DONE, FAILED, UNMATCHED, Job, Store

LOG_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def prune_audio(
    store: Store,
    data_dir: Path | str,
    keep_days: int | float,
    dry_run: bool = False,
    log: Callable[[str], None] = log_line,
    now: datetime | None = None,
) -> list[Path]:
    """Delete cached audio for finished jobs older than ``keep_days``.

    Args:
        store: The queue database.
        data_dir: Base directory for relative audio paths.
        keep_days: Days to keep audio after a job finishes.
        dry_run: Report paths without deleting them. Audio referenced by
            queued, running or still-kept jobs is never deleted.
        log: Sink for one timestamped line per reported path.
        now: Current time; defaults to the current time.

    Returns:
        The paths deleted, or those that a dry run would delete.
    """
    moment = now or datetime.now()
    cutoff = moment - timedelta(days=keep_days)
    base = Path(data_dir).expanduser()
    connection = sqlite3.connect(store.path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute("SELECT * FROM jobs ORDER BY id").fetchall()
    finally:
        connection.close()
    protected: set[Path] = set()
    targets: dict[Path, Path] = {}
    for row in rows:
        job = Job(**dict(row))
        if not job.audio_path:
            continue
        try:
            finished = datetime.fromisoformat(job.finished_at) if job.finished_at else None
        except ValueError:
            finished = None
        prunable = job.state in (DONE, UNMATCHED, FAILED) and finished is not None and finished < cutoff
        path = Path(job.audio_path).expanduser()
        path = path if path.is_absolute() else base / path
        if prunable:
            targets[path.resolve()] = path
        else:
            protected.add(path.resolve())
    for key in protected:
        targets.pop(key, None)
    stamp = moment.strftime(LOG_TIME_FORMAT)
    pruned: list[Path] = []
    for key in sorted(targets):
        path = targets[key]
        if not path.exists():
            continue
        if not dry_run:
            try:
                path.unlink()
            except OSError as exc:
                log(f"[{stamp}] could not delete audio {path}: {exc}")
                continue
        log(f"[{stamp}] {'would delete' if dry_run else 'deleted'} audio {path}")
        pruned.append(path)
    return pruned
