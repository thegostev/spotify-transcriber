"""A small liveness file the worker refreshes while it is alive."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

HEARTBEAT_FILENAME = "worker-heartbeat.json"


@dataclass(frozen=True, slots=True)
class Heartbeat:
    """One snapshot of the worker's liveness."""

    pid: int
    updated_at: str
    last_poll_at: str
    job_id: int | None = None
    busy_until: str | None = None


def heartbeat_path(data_dir: Path | str) -> Path:
    """Return the heartbeat file inside the worker's data directory."""
    return Path(data_dir).expanduser() / HEARTBEAT_FILENAME


def _stamp(now: datetime | None) -> str:
    """Return ``now`` as an ISO 8601 string with second precision."""
    return (now or datetime.now()).isoformat(timespec="seconds")


def write_heartbeat(
    path: Path,
    *,
    job_id: int | None = None,
    busy_until: datetime | None = None,
    now: datetime | None = None,
) -> Heartbeat:
    """Write the heartbeat atomically and return it.

    Args:
        path: Heartbeat file; its parent is created when missing.
        job_id: Job the worker is running, or None between jobs.
        busy_until: Deadline for the current long call, or None between jobs.
        now: Clock; defaults to the current time.

    Returns:
        The heartbeat as written.
    """
    stamp = _stamp(now)
    beat = Heartbeat(
        pid=os.getpid(),
        updated_at=stamp,
        last_poll_at=stamp,
        job_id=job_id,
        busy_until=busy_until.isoformat(timespec="seconds") if busy_until else None,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(asdict(beat)), encoding="utf-8")
    os.replace(temporary, path)
    return beat


def read_heartbeat(path: Path) -> Heartbeat | None:
    """Return the heartbeat, or None when missing, unreadable or incomplete."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Heartbeat(
            pid=int(raw["pid"]),
            updated_at=str(raw["updated_at"]),
            last_poll_at=str(raw["last_poll_at"]),
            job_id=raw.get("job_id"),
            busy_until=raw.get("busy_until"),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _parse(stamp: str | None) -> datetime | None:
    """Return a stored timestamp, or None when absent or unreadable."""
    try:
        return datetime.fromisoformat(stamp) if stamp else None
    except ValueError:
        return None


def heartbeat_state(beat: Heartbeat, *, now: datetime, stale_after: timedelta) -> str:
    """Return fresh, busy or stale for ``beat`` at ``now``.

    ``busy`` means a job is running inside a long call whose deadline has not
    passed, so a legitimate analyzer wait does not read as a hang.
    """
    deadline = _parse(beat.busy_until)
    if beat.job_id is not None and deadline is not None and now <= deadline:
        return "busy"
    updated = _parse(beat.updated_at)
    if updated is None:
        return "stale"
    if now <= updated + stale_after:
        return "fresh"
    return "stale"


def heartbeat_age(beat: Heartbeat, *, now: datetime) -> timedelta | None:
    """Return how long ago the heartbeat was written, or None when unreadable."""
    updated = _parse(beat.updated_at)
    return now - updated if updated is not None else None
