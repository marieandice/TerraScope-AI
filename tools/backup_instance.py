"""Back up a stopped TerraScope instance and restore it into a new data directory."""

import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from hashlib import file_digest
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

from backend.config import FRONTEND, data_home
from backend.studio_jobs import claim_scheduler
from tools.backup_studio import checked_path, image_records, verify


AUTH_DB = "staff/auth.sqlite3"
STUDIO_DB = "datasets/studio.sqlite3"
MANIFEST = "backup-manifest.json"


def read_db(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def check_db(path):
    with read_db(path) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError(f"Database integrity check failed: {path.name}")


def snapshot(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with read_db(source) as original, closing(sqlite3.connect(destination)) as copy:
        original.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")
    check_db(destination)


def artifact_records(database, dataset):
    with read_db(database) as db:
        rows = db.execute("""SELECT DISTINCT json_extract(payload,'$.artifact.stored_filename') FROM job_results
                             WHERE json_type(payload,'$.artifact.stored_filename')='text'""")
        return [dataset / "exports" / checked_filename(row[0]) for row in rows]


def checked_filename(name):
    if not name or Path(name).name != name or ":" in name or "\\" in name or name in {".", ".."}:
        raise ValueError("An export filename is outside its expected directory.")
    return name


def archive_name(raw):
    path = PurePosixPath(raw)
    if (path.as_posix() != raw or path.is_absolute() or any(part == ".." or ":" in part or "\\" in part for part in path.parts)
            or (raw not in {AUTH_DB, STUDIO_DB} and not raw.startswith(("datasets/collections/", "datasets/exports/")))):
        raise ValueError("The backup includes an unexpected file path.")
    return path


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def backup(staff, dataset, archive_path):
    if archive_path.exists() or not (dataset / "studio.sqlite3").is_file() or not staff.is_file():
        raise ValueError("Choose existing TerraScope storage and a new backup filename.")
    guard = claim_scheduler(dataset / ".scheduler.lock")
    if guard is None:
        raise ValueError("Stop the TerraScope server before taking a coordinated backup.")
    with guard, TemporaryDirectory(prefix="terrascope-instance-", dir=archive_path.parent) as temp:
        stage = Path(temp).resolve()
        snapshot(staff, stage / AUTH_DB)
        snapshot(dataset / "studio.sqlite3", stage / STUDIO_DB)
        images = image_records(stage / STUDIO_DB)
        files = {AUTH_DB: stage / AUTH_DB, STUDIO_DB: stage / STUDIO_DB}
        for relative, expected in images:
            path = checked_path(dataset, relative)
            verify(path, expected)
            files["datasets/" + path.relative_to(dataset).as_posix()] = path
        for path in artifact_records(stage / STUDIO_DB, dataset):
            if path.resolve() != path:
                raise ValueError("A private export is redirected outside its expected location.")
            if not path.is_file():
                raise ValueError(f"A recorded export file is missing: {path.name}")
            files["datasets/" + path.relative_to(dataset).as_posix()] = path
        manifest = {"schema": 1, "sha256": {name: checksum(path) for name, path in sorted(files.items())}}
        with ZipFile(stage / "backup.zip", "w", ZIP_STORED) as archive:
            for name, path in files.items():
                archive.write(path, name)
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
        (stage / "backup.zip").rename(archive_path)
    return len(images)


def restore(archive_path, directory):
    if directory.exists() or directory.is_relative_to(FRONTEND.resolve()):
        raise ValueError("Restore to a new private data directory outside the frontend.")
    with TemporaryDirectory(prefix="terrascope-recovery-", dir=directory.parent) as temp:
        stage = Path(temp).resolve() / "data"
        with ZipFile(archive_path) as archive:
            contents = archive.namelist()
            manifest = json.loads(archive.read(MANIFEST))
            expected = manifest["sha256"]
            if (manifest["schema"] != 1 or len(contents) != len(set(name.casefold() for name in contents))
                    or set(contents) != set(expected) | {MANIFEST} or not {AUTH_DB, STUDIO_DB} <= expected.keys()):
                raise ValueError("The backup file list does not match its manifest.")
            for raw, digest in expected.items():
                path = stage / archive_name(raw)
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(raw) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
                verify(path, digest)
        check_db(stage / AUTH_DB)
        check_db(stage / STUDIO_DB)
        images = image_records(stage / STUDIO_DB)
        for relative, expected_hash in images:
            verify(checked_path(stage / "datasets", relative), expected_hash)
        if any(not path.is_file() for path in artifact_records(stage / STUDIO_DB, stage / "datasets")):
            raise ValueError("A recorded Studio export is missing from the backup.")
        with closing(sqlite3.connect(stage / AUTH_DB)) as db, db:
            db.execute("DELETE FROM sessions")
            db.execute("DELETE FROM resets")
        stage.rename(directory)
    return len(images)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("operation", choices=("backup", "restore"))
    cli.add_argument("archive", type=Path)
    cli.add_argument("--data-home", type=Path, default=data_home())
    cli.add_argument("--staff-db", type=Path, help="Override the staff database path for backup.")
    cli.add_argument("--dataset-dir", type=Path, help="Override the Dataset Studio directory for backup.")
    args = cli.parse_args()
    root, archive = args.data_home.resolve(), args.archive.resolve()
    try:
        if args.operation == "backup":
            rows = backup((args.staff_db or root / AUTH_DB).resolve(), (args.dataset_dir or root / "datasets").resolve(), archive)
        else:
            rows = restore(archive, root)
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        cli.exit(1, f"{error}\n")
    print(f"{args.operation}: verified staff and Studio databases and {rows} original patch files")


if __name__ == "__main__":
    main()
