"""Download an episode's audio enclosure into a working directory."""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from podscribe.http import HttpClientLike
from podscribe.models import FeedItem

AUDIO_DIRNAME = "audio"
DEFAULT_AUDIO_NAME = "episode.mp3"
DEFAULT_KEEP_DAYS = 7
SECONDS_PER_DAY = 24 * 60 * 60
URL_TAG_LENGTH = 10


def _url_tag(url: str) -> str:
    """Return a short stable tag for an enclosure URL."""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:URL_TAG_LENGTH]


def audio_filename(item: FeedItem) -> str:
    """Return a cache file name unique to the enclosure URL.

    The URL path's stem and suffix are kept for readability; a short hash of
    the whole URL keeps two enclosures that share a basename apart.
    """
    path = PurePosixPath(urlparse(item.audio_url).path)
    default = PurePosixPath(DEFAULT_AUDIO_NAME)
    stem = path.stem or default.stem
    suffix = path.suffix or default.suffix
    return f"{stem}-{_url_tag(item.audio_url)}{suffix}"


def download_audio(item: FeedItem, directory: Path, client: HttpClientLike, *, overwrite: bool = False) -> Path:
    """Download ``item``'s audio enclosure into ``directory``.

    Args:
        item: Feed item holding the enclosure URL.
        directory: Directory to write into; created when missing.
        client: HTTP client used for the download.
        overwrite: Re-download when the destination already exists.

    Returns:
        Path of the downloaded audio file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / audio_filename(item)
    if destination.exists() and not overwrite:
        return destination
    return client.download(item.audio_url, destination)


def prune_audio(
    directory: Path,
    *,
    keep_days: float = DEFAULT_KEEP_DAYS,
    now: datetime | None = None,
    dry_run: bool = False,
) -> list[Path]:
    """Delete cached audio older than ``keep_days`` and return the paths.

    A file is kept when its modification time is at or after the cutoff, so a
    download in progress is never touched while the window is longer than a
    run.

    Args:
        directory: Audio cache directory; a missing directory prunes nothing.
        keep_days: How long a downloaded file may stay.
        now: Clock for the cutoff; defaults to the current time.
        dry_run: Report the paths without deleting them.

    Returns:
        The deleted (or would-be deleted) paths.
    """
    if not directory.is_dir():
        return []
    cutoff = (now or datetime.now()).timestamp() - keep_days * SECONDS_PER_DAY
    pruned = []
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        if modified >= cutoff:
            continue
        if not dry_run:
            path.unlink(missing_ok=True)
        pruned.append(path)
    return pruned
