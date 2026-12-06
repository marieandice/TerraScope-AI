"""Create a verified Studio backup or restore it to a new dataset directory."""

import argparse
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.studio_store import StudioError, StudioStore


def image_records(database):
    with closing(sqlite3.connect(database)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise StudioError("The backup database failed its integrity check.")
        return db.execute("SELECT path,file_sha256 FROM patches ORDER BY patch_id").fetchall()


def checked_path(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root / "collections") or path == root / "collections":
        raise StudioError("A backup image is outside the collections directory.")
    return path


def verify(path, expected):
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise StudioError(f"Image file failed its backup integrity check: {path.name}")


def backup(directory, archive_path):
    store = StudioStore(directory, initialize=False)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.exists():
        raise StudioError("Choose a new filename for the backup.")
    with TemporaryDirectory(dir=archive_path.parent, prefix="terrascope-backup-") as temporary:
        stage = Path(temporary)
        database = stage / "studio.sqlite3"
        store.backup_database(database)
        records = image_records(database)
        with ZipFile(stage / "backup.zip", "w", ZIP_STORED) as archive:
            archive.write(database, "studio.sqlite3")
            for relative, expected in records:
                path = checked_path(store.root, relative)
                verify(path, expected)
                archive.write(path, path.relative_to(store.root).as_posix())
        (stage / "backup.zip").rename(archive_path)
    return len(records)


def restore(archive_path, directory):
    if directory.exists():
        raise StudioError("Restore into a new directory.")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent, prefix="terrascope-restore-") as temporary:
        stage = Path(temporary) / "dataset"
        stage.mkdir()
        with ZipFile(archive_path) as archive:
            database = stage / "studio.sqlite3"
            with archive.open("studio.sqlite3") as source, database.open("wb") as target:
                shutil.copyfileobj(source, target)
            records = image_records(database)
            for relative, expected in records:
                path = checked_path(stage, relative)
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(path.relative_to(stage).as_posix()) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
                verify(path, expected)
        stage.rename(directory)
    return len(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    directory, archive = args.directory.resolve(), args.archive.resolve()
    if args.operation == "backup":
        if not (directory / "studio.sqlite3").is_file():
            parser.error("Choose an existing Studio dataset directory.")
        rows = backup(directory, archive)
    else:
        rows = restore(archive, directory)
    print(f"{args.operation}: verified {rows} original patch files")


if __name__ == "__main__":
    main()
