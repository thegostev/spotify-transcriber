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


def _parse_stamp(value: object) -> datetime | None:
    """Return an ISO timestamp, None for null; reject other types and text."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("timestamp must be text or null")
    return datetime.fromisoformat(value)


def _is_int(value: object) -> bool:
    """Return whether ``value`` is an integer, excluding booleans."""
    return isinstance(value, int) and not isinstance(value, bool)


def read_heartbeat(path: Path | str) -> Heartbeat | None:
    """Read a heartbeat file; missing, broken JSON or a bad schema gives None."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        timestamp = _parse_stamp(payload.get("timestamp"))
        pid = payload.get("pid")
        job = payload.get("current_job_id")
        if timestamp is None or not _is_int(pid):
            return None
        if job is not None and not _is_int(job):
            return None
        return Heartbeat(
            timestamp=timestamp,
            pid=pid,
            last_poll=_parse_stamp(payload.get("last_poll")),
            current_job_id=job,
            analyzer_deadline=_parse_stamp(payload.get("analyzer_deadline")),
        )
    except (OSError, ValueError):
        return None


def heartbeat_age(heartbeat: Heartbeat, *, now: datetime | None = None) -> timedelta:
    """Return how long ago the heartbeat was written.

    Args:
        heartbeat: Snapshot read from the heartbeat file.
        now: Reference time; defaults to the current time.

    Returns:
        The time since ``heartbeat.timestamp``.
    """
    return (now or datetime.now()) - heartbeat.timestamp


def is_stale(
    heartbeat: Heartbeat,
    *,
    now: datetime | None = None,
    stale_after: timedelta = STALE_AFTER,
) -> bool:
    """Return whether the worker behind ``heartbeat`` looks hung.

    A future analyzer deadline keeps a long analyzer call fresh even when the
    heartbeat age exceeds ``stale_after``; once that deadline passes, the call
    is stale regardless of age.

    Args:
        heartbeat: Snapshot read from the heartbeat file.
        now: Reference time; defaults to the current time.
        stale_after: Age beyond which a heartbeat with no analyzer call is stale.

    Returns:
        True when the worker looks hung, False while it is healthy.
    """
    moment = now or datetime.now()
    if heartbeat.analyzer_deadline is not None:
        return moment >= heartbeat.analyzer_deadline
    return heartbeat_age(heartbeat, now=moment) > stale_after
