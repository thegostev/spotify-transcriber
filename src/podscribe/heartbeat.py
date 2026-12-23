"""The worker heartbeat file: schema, atomic write, tolerant read and staleness."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

HEARTBEAT_FILENAME = "worker-heartbeat.json"
TEMP_SUFFIX = ".tmp"
STALE_AFTER = timedelta(minutes=3)


@dataclass(frozen=True, slots=True)
class Heartbeat:
    """One snapshot of the worker loop.

    Attributes:
        timestamp: When the heartbeat was written.
        pid: Process id of the worker.
        last_poll: When the worker last polled the queue, None before its first poll.
        current_job_id: Queue row the worker is on, None while idle.
        analyzer_deadline: When the running analyzer call times out, None when idle.
    """

    timestamp: datetime
    pid: int
    last_poll: datetime | None = None
    current_job_id: int | None = None
    analyzer_deadline: datetime | None = None


def heartbeat_path(data_dir: Path | str) -> Path:
    """Return the heartbeat file path inside the worker's data directory."""
    return Path(data_dir).expanduser() / HEARTBEAT_FILENAME


def _stamp(moment: datetime | None) -> str | None:
    """Return an ISO timestamp, or None for an absent moment."""
    return None if moment is None else moment.isoformat(timespec="seconds")


def write_heartbeat(path: Path | str, heartbeat: Heartbeat) -> None:
    """Write the heartbeat atomically so a reader never sees a partial file.

    Args:
        path: The heartbeat file; any previous file is replaced.
        heartbeat: Snapshot of the worker loop to record.
    """
    payload = {
        "timestamp": _stamp(heartbeat.timestamp),
        "pid": heartbeat.pid,
        "last_poll": _stamp(heartbeat.last_poll),
        "current_job_id": heartbeat.current_job_id,
        "analyzer_deadline": _stamp(heartbeat.analyzer_deadline),
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}{TEMP_SUFFIX}")
    try:
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, target)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
