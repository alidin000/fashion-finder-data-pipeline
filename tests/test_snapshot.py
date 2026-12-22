"""The free API's catalogue survives Render's wipe-on-sleep through a public snapshot.

A snapshot is published as a release file, so it must carry the catalogue and nothing
private; restoring runs before the API starts, so it must refuse anything unexpected
and never replace a catalogue that is already there.
"""

from __future__ import annotations

import gzip
import io
import json
import sqlite3
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.auth import get_user_model
from django.test import Client

from fashion_finder_data import cli
from fashion_finder_data.admin_account import PASSWORD_ENV, USERNAME_ENV, ensure_admin
from fashion_finder_data.api import ingest
from fashion_finder_data.api.views import api_context
from fashion_finder_data.catalogue.models import ShopCheck
from fashion_finder_data.image_index import INDEX_FILE
from fashion_finder_data.shop_checks import save_checks
from fashion_finder_data.snapshot import DATABASE_FILE, build_snapshot, restore_snapshot
from fashion_finder_data.storage import open_database

TOKEN = "t" * 40
URL = "https://www.reserved.com/hu/hu/gyapju-kabat-101aa-99x"
SECRET = "pbkdf2_sha256$secret-password-hash"


def catalogue(folder: Path) -> Path:
    """A catalogue with one offer, a photo index and private rows beside them."""
    database = open_database(folder / DATABASE_FILE)
    item = {
        "type": "observation",
        "record": {
            "source_key": "reserved",
            "source_url": URL,
            "fetched_at": "2026-12-19T10:00:00+00:00",
            "product": {
                "url": URL,
                "sku": "101AA-99X",
                "name": "Gyapjú kabát",
                "price": 39995,
                "currency": "HUF",
                "availability": "in_stock",
            },
        },
    }
    with api_context(database):
        response = Client().post(
            "/api/v1/ingest/offers",
            data=json.dumps({"items": [item]}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {TOKEN}",
        )
    assert response.status_code == 200, response.content
    connection = sqlite3.connect(database.path)
    connection.execute(
        "INSERT INTO auth_user (password, is_superuser, username, first_name, last_name,"
        " email, is_staff, is_active, date_joined) VALUES (?, 1, 'admin', '', '',"
        " 'owner@example.com', 1, 1, '2026-12-19')",
        (SECRET,),
    )
    connection.execute(
        "INSERT INTO django_session (session_key, session_data, expire_date)"
        " VALUES ('k', 'secret-session-data', '2027-01-01')"
    )
    connection.execute(
        "INSERT INTO daily_metric (day, event_type, source_key, search_type, filtered,"
        " result_bucket, error_code, count) VALUES ('2026-12-19', 'search', '', 'text',"
        " 0, '1-10', '', 7)"
    )
    connection.commit()
    connection.close()
    (folder / INDEX_FILE).write_text(json.dumps({"version": 2, "entries": []}))
    return database.path


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv(ingest.TOKEN_ENV, TOKEN)
    ingest._calls.clear()


def unpacked(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {member.name: tar.extractfile(member).read() for member in tar.getmembers()}


def test_a_snapshot_keeps_the_catalogue_and_drops_every_private_row(tmp_path) -> None:
    path = catalogue(tmp_path / "live")
    buffer = io.BytesIO()
    assert build_snapshot(path, buffer) == {"offers": 1, "photo_index": True}
    files = unpacked(buffer.getvalue())
    assert sorted(files) == [DATABASE_FILE, INDEX_FILE]
    # Deleted rows can linger in free pages; the vacuumed file holds none of them.
    for private in (SECRET.encode(), b"owner@example.com", b"secret-session-data"):
        assert private not in files[DATABASE_FILE]
    restored = tmp_path / "wiped"
    restored.mkdir()
    (restored / "snapshot.tar.gz").write_bytes(buffer.getvalue())
    assert restore_snapshot(restored / "snapshot.tar.gz", restored) == {
        "offers": 1,
        "photo_index": True,
    }
    connection = sqlite3.connect(restored / DATABASE_FILE)
    counts = {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("retailer_offer", "auth_user", "django_session", "daily_metric")
    }
    connection.close()
    assert counts == {"retailer_offer": 1, "auth_user": 0, "django_session": 0, "daily_metric": 0}
    # The API's own start-up migration accepts the restored file and keeps the offer.
    database = open_database(restored / DATABASE_FILE)
    assert sqlite3.connect(database.path).execute(
        "SELECT COUNT(*) FROM retailer_offer"
    ).fetchone() == (1,)
    # The live catalogue itself is untouched by taking a snapshot.
    live = sqlite3.connect(path)
    assert live.execute("SELECT COUNT(*) FROM auth_user").fetchone() == (1,)
    live.close()


def test_the_snapshot_endpoint_needs_the_ingest_token(tmp_path) -> None:
    path = catalogue(tmp_path)
    with api_context(open_database(path)):
        client = Client()
        assert client.get("/api/v1/ingest/snapshot").status_code == 401
        wrong = client.get("/api/v1/ingest/snapshot", HTTP_AUTHORIZATION="Bearer " + "x" * 40)
        assert wrong.status_code == 401
        response = client.get("/api/v1/ingest/snapshot", HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
        assert response.status_code == 200
        assert response["X-Snapshot-Offers"] == "1"
        assert response["X-Snapshot-Photo-Index"] == "1"
        body = b"".join(response.streaming_content)
    assert SECRET.encode() not in gzip.decompress(body)
    assert sorted(unpacked(body)) == [DATABASE_FILE, INDEX_FILE]


def archive(tmp_path: Path, members: dict[str, bytes], *, link: str | None = None) -> Path:
    path = tmp_path / "snapshot.tar.gz"
    with tarfile.open(path, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return path


@pytest.mark.parametrize(
    "members, link",
    [
        ({"../fashion_finder.sqlite": b"x"}, None),  # a path out of the data directory
        ({DATABASE_FILE: b"x", "settings.py": b"x"}, None),  # anything but the two files
        ({INDEX_FILE: b"{}"}, None),  # no catalogue
        ({DATABASE_FILE: b"not a database at all"}, None),  # damaged
        ({}, DATABASE_FILE),  # a link, not a file
    ],
)
def test_restore_refuses_an_unexpected_archive_and_writes_nothing(tmp_path, members, link):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = archive(tmp_path, members, link=link)
    with pytest.raises(ValueError):
        restore_snapshot(path, data_dir)
    assert list(data_dir.iterdir()) == []


@pytest.mark.parametrize("extra", ["../escaped.txt", "settings.py", "./fashion_finder.sqlite"])
def test_restore_refuses_any_other_file_even_beside_a_good_catalogue(tmp_path, extra) -> None:
    good = io.BytesIO()
    build_snapshot(catalogue(tmp_path / "live"), good)
    members = unpacked(good.getvalue()) | {extra: b"x"}
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with pytest.raises(ValueError, match="unexpected snapshot member"):
        restore_snapshot(archive(tmp_path, members), data_dir)
    assert list(data_dir.iterdir()) == []
    assert not (tmp_path / "escaped.txt").exists()


def test_restore_never_replaces_an_existing_catalogue(tmp_path, monkeypatch, capsys) -> None:
    good = io.BytesIO()
    build_snapshot(catalogue(tmp_path / "live"), good)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / DATABASE_FILE).write_bytes(b"newer catalogue")

    def download(url: str, destination: Path) -> None:
        raise AssertionError("an existing catalogue needs no download")

    monkeypatch.setattr(cli, "download_snapshot", download)
    assert cli.main(["--data-dir", str(data_dir), "restore-snapshot", "https://x.hu/s"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "skipped"
    assert (data_dir / DATABASE_FILE).read_bytes() == b"newer catalogue"
    with pytest.raises(FileExistsError):
        (tmp_path / "s.tar.gz").write_bytes(good.getvalue())
        restore_snapshot(tmp_path / "s.tar.gz", data_dir)


def test_the_start_up_command_restores_or_reports_without_stopping(tmp_path, monkeypatch, capsys):
    good = io.BytesIO()
    build_snapshot(catalogue(tmp_path / "live"), good)

    def download(url: str, destination: Path) -> None:
        destination.write_bytes(good.getvalue())

    monkeypatch.setattr(cli, "download_snapshot", download)
    data_dir = tmp_path / "wiped"
    assert cli.main(["--data-dir", str(data_dir), "restore-snapshot", "https://x.hu/s"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "status": "restored",
        "offers": 1,
        "photo_index": True,
    }
    monkeypatch.undo()
    # A plain-HTTP address (or a missing release) fails with a reason; the start script
    # then starts the API empty instead of crashing it.
    fresh = tmp_path / "fresh"
    assert cli.main(["--data-dir", str(fresh), "restore-snapshot", "http://x.hu/s"]) == 1
    assert "HTTPS" in json.loads(capsys.readouterr().out)["reason"]
    assert not (fresh / DATABASE_FILE).exists()


def test_the_admin_login_and_log_stay_private_and_shop_checks_survive(
    tmp_path, monkeypatch
) -> None:
    """The env-created admin, its sessions and admin log are emptied; shop checks are kept."""
    path = catalogue(tmp_path / "live")
    database = open_database(path)
    monkeypatch.setenv(USERNAME_ENV, "shop-owner")
    monkeypatch.setenv(PASSWORD_ENV, "a-long-admin-password-123")
    assert ensure_admin(database)["status"] == "created"
    owner = get_user_model().objects.db_manager(database.alias).get(username="shop-owner")
    LogEntry.objects.using(database.alias).create(
        user_id=owner.pk,
        object_id="1",
        object_repr="secret-log-entry",
        action_flag=ADDITION,
        change_message="secret-change-message",
    )
    finished = datetime.now(UTC) - timedelta(minutes=1)
    check = {
        "pipeline": "deals",
        "command": "discover",
        "run_id": "20412345678",
        "source_key": "ikea",
        "started_at": (finished - timedelta(minutes=20)).isoformat(),
        "finished_at": finished.isoformat(),
        "outcome": "blocked",
        "records_discovered": 0,
        "records_saved": 0,
        "status_counts": {"403": 3},
        "stop_reason": "HTTP 403 answered 3 times",
        "error_summary": "",
    }
    assert [result["status"] for result in save_checks(database, [check])] == ["saved"]
    buffer = io.BytesIO()
    build_snapshot(path, buffer)
    files = unpacked(buffer.getvalue())
    for private in (
        owner.password.encode(),
        b"shop-owner",
        b"secret-log-entry",
        b"secret-change-message",
        b"secret-session-data",
    ):
        assert private not in files[DATABASE_FILE]
    restored = tmp_path / "wiped"
    restored.mkdir()
    (restored / "snapshot.tar.gz").write_bytes(buffer.getvalue())
    restore_snapshot(restored / "snapshot.tar.gz", restored)
    connection = sqlite3.connect(restored / DATABASE_FILE)
    counts = {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("auth_user", "django_session", "django_admin_log", "shop_check")
    }
    columns = {row[1] for row in connection.execute("PRAGMA table_info(shop_check)")}
    connection.close()
    assert counts == {"auth_user": 0, "django_session": 0, "django_admin_log": 0, "shop_check": 1}
    # Only the fields the model declares travel: counts, reasons and times, no secrets.
    assert columns == {field.column for field in ShopCheck._meta.fields}
    restarted = open_database(restored / DATABASE_FILE)
    kept = ShopCheck.objects.using(restarted.alias).get()
    assert (kept.source_key, kept.outcome, kept.status_counts) == ("ikea", "blocked", {"403": 3})
