"""Scheduled application backups. Run from a trusted host with persistent storage.

    python -m scripts.snapshot /private/backups [--server https://opendag.onrender.com]
    python -m scripts.snapshot --import-empty /private/backups/backup-....json

Without --server, read the configured database directly. Remote access requires ADMIN_TOKEN.
"""
import argparse
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from app import backup, canonical, config, db


def download(server):
    uri = urlsplit(server)
    if uri.scheme != "https" or not uri.hostname or uri.username or uri.password:
        raise ValueError("Provide a trusted HTTPS server URL.")
    if not config.ADMIN_TOKEN:
        raise ValueError("Set ADMIN_TOKEN for remote backup.")
    response = httpx.get(server.rstrip("/") + "/api/admin/backup",
                         headers={"X-Admin-Token": config.ADMIN_TOKEN}, timeout=120)
    response.raise_for_status()
    return response.json()


def snapshot(directory, data, keep=30):
    """Only rotate after validating and publishing a complete private file."""
    backup.validate(data)
    if not data["records"]:
        raise ValueError("Empty dataset. Check the database connection before rotating backups.")
    if keep < 1:
        raise ValueError("Keep at least one backup.")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("backup-opendag-%Y%m%dT%H%M%S%fZ.json")
    destination = directory / name
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False) as tmp:
        try:
            json.dump(data, tmp, allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            backup.validate(json.loads(Path(tmp.name).read_text()))
            os.replace(tmp.name, destination)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    for old in sorted(directory.glob("backup-opendag-????????T????????????Z.json"), reverse=True)[keep:]:
        old.unlink()
    return destination


def import_empty(data):
    """Migrate before starting the app so startup seed records cannot preempt the backup."""
    with db.transaction():
        if db.list_records() or canonical.lookup_all():
            raise ValueError("Destination already contains records or mappings. Import requires an empty database.")
        return backup.restore(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--import-empty", action="store_true")
    mode.add_argument("--server")
    parser.add_argument("--keep", type=int, default=30)
    args = parser.parse_args()
    if args.import_empty:
        print(import_empty(json.loads(args.path.read_text())))
    else:
        print(snapshot(args.path, download(args.server) if args.server else backup.make(), args.keep))
