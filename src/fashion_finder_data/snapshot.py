"""Keep the free API's catalogue across Render's wipe-on-sleep.

The free Render instance keeps its SQLite catalogue and photo index in /tmp, so both
are gone after every deploy and every wake-up. After each scheduled refresh the
GitHub Actions runner downloads a snapshot (``GET /api/v1/ingest/snapshot``) and
publishes it as a release file; on start the API restores it before migrating.

A snapshot is public, so it holds the catalogue (and the per-shop crawl checks) and
nothing else: every table outside :data:`KEPT_TABLES` (Django users, sessions, admin
log, site metrics, and any table added later) is emptied, then the copy is vacuumed so deleted rows leave no trace in
free pages. Restoring checks the archive strictly before anything is written.
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit

from .image_index import INDEX_FILE

DATABASE_FILE = "fashion_finder.sqlite"
# Rows kept in a snapshot: the catalogue, plus Django's own bookkeeping so that
# ``migrate`` accepts the restored file. Every other table is emptied.
KEPT_TABLES = frozenset(
    {
        "retailer",
        "retailer_offer",
        "price_observation",
        "collection_run",
        # What each offer's text says, for the search (``prepared``); rebuilt from the
        # offers when missing, so it only saves the woken instance work.
        "offer_search",
        # Per-shop crawl checks for the admin's Shop health page: counts and reasons only.
        "shop_check",
        "django_migrations",
        "django_content_type",
        "auth_permission",
        "sqlite_sequence",
    }
)
MEMBERS = (DATABASE_FILE, INDEX_FILE)
MAX_SNAPSHOT_BYTES = 200 * 1024 * 1024  # compressed download and each unpacked file
DOWNLOAD_TIMEOUT_SECONDS = 60
# gzip's default (9) takes four times the CPU of 4 for a file 7% smaller, and the free
# instance builds it on 0.1 CPU.
COMPRESSION = 4


def build_snapshot(database_path: Path, out: BinaryIO) -> dict[str, int | bool]:
    """Write a gzip tar of the catalogue (and photo index, if any) to ``out``."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / DATABASE_FILE
        source = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
        target = sqlite3.connect(copy)
        try:
            source.backup(target)  # a consistent copy while the API keeps writing
        finally:
            source.close()
        try:
            tables = [
                row[0]
                for row in target.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            ]
            # Overwrite deleted content in place whatever SQLite's build default is.
            target.execute("PRAGMA secure_delete = ON")
            for table in tables:
                if table not in KEPT_TABLES:
                    target.execute(f'DELETE FROM "{table}"')
            target.commit()
            target.execute("VACUUM")  # deleted rows must not survive in free pages
            offers = target.execute("SELECT COUNT(*) FROM retailer_offer").fetchone()[0]
        finally:
            target.close()
        index = database_path.parent / INDEX_FILE
        with tarfile.open(fileobj=out, mode="w:gz", compresslevel=COMPRESSION) as archive:
            archive.add(copy, arcname=DATABASE_FILE)
            if index.is_file():
                archive.add(index, arcname=INDEX_FILE)
    return {"offers": offers, "photo_index": index.is_file()}


def restore_snapshot(archive: Path, data_dir: Path) -> dict[str, int | bool]:
    """Unpack a snapshot into an empty data directory; refuse anything unexpected.

    The archive may hold only the catalogue file and the photo index, as plain files.
    The catalogue must be an intact SQLite file with offers. An existing catalogue is
    never replaced.
    """
    destination = data_dir / DATABASE_FILE
    if destination.exists():
        raise FileExistsError(f"{destination} already exists; nothing restored")
    with tempfile.TemporaryDirectory(dir=data_dir) as folder:
        staging = Path(folder)
        with tarfile.open(archive, mode="r:gz") as tar:
            members = tar.getmembers()
            names = [member.name for member in members]
            if DATABASE_FILE not in names or len(set(names)) != len(names):
                raise ValueError("a snapshot needs exactly one catalogue file")
            for member in members:
                if member.name not in MEMBERS or not member.isfile():
                    raise ValueError(f"unexpected snapshot member {member.name!r}")
                if member.size > MAX_SNAPSHOT_BYTES:
                    raise ValueError(f"{member.name} is larger than the snapshot limit")
                handle = tar.extractfile(member)
                assert handle is not None  # a regular file
                with (staging / member.name).open("wb") as unpacked:
                    shutil.copyfileobj(handle, unpacked)
        offers = _check_catalogue(staging / DATABASE_FILE)
        index = staging / INDEX_FILE
        if index.exists():
            json.loads(index.read_text(encoding="utf-8"))  # a broken index is refused
            index.replace(data_dir / INDEX_FILE)
        (staging / DATABASE_FILE).replace(destination)
    return {"offers": offers, "photo_index": (data_dir / INDEX_FILE).exists()}


def _check_catalogue(path: Path) -> int:
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("the snapshot catalogue is damaged")
            return connection.execute("SELECT COUNT(*) FROM retailer_offer").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"the snapshot catalogue is not a catalogue: {exc}") from None


def download_snapshot(url: str, destination: Path) -> None:
    """Fetch a snapshot over HTTPS, at most :data:`MAX_SNAPSHOT_BYTES`."""
    if urlsplit(url).scheme != "https":
        raise ValueError("the snapshot URL must use HTTPS")
    request = urllib.request.Request(url, headers={"User-Agent": "fashion-finder-snapshot"})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        if urlsplit(response.geturl()).scheme != "https":
            raise ValueError("the snapshot URL redirected away from HTTPS")
        with destination.open("wb") as out:
            copied = 0
            while chunk := response.read(io.DEFAULT_BUFFER_SIZE * 16):
                copied += len(chunk)
                if copied > MAX_SNAPSHOT_BYTES:
                    raise ValueError("the snapshot is larger than the snapshot limit")
                out.write(chunk)
