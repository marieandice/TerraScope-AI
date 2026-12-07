"""Copy current TerraScope databases to empty MySQL schemas and verify every table."""

import argparse
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import pickle
import re
import sqlite3

from backend.mysql_store import mysql_config, raw_connection

SCHEMAS = Path(__file__).resolve().parents[1] / "backend" / "mysql_schema"


def identifier(name):
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
        raise ValueError("Unexpected database identifier.")
    return "`" + name + "`"


def snapshot(source, destination):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as copy:
            original.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone() != ("ok",) or copy.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("The source snapshot did not pass SQLite integrity checks.")


def fingerprint(rows, batch_size=250):
    total = checksum = 0
    while batch := rows.fetchmany(batch_size):
        for row in batch:
            checksum += int.from_bytes(sha256(pickle.dumps(tuple(row), protocol=4)).digest())
        total += len(batch)
    return total, checksum


def migrate(settings, role, source):
    schema = settings[role]
    tables_file = SCHEMAS / f"{role}.sql"
    triggers_file = SCHEMAS / f"{role}_triggers.sql"
    statements = tables_file.read_text(encoding="utf-8").split(";")
    triggers = triggers_file.read_text(encoding="utf-8").split("-- next") if triggers_file.is_file() else []
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
        with closing(raw_connection(settings, schema)) as mysql, mysql.cursor() as cursor:
            cursor.execute("SHOW FULL TABLES")
            if cursor.fetchone():
                raise ValueError(f"Choose an empty MySQL schema for {role}.")
            try:
                for command in statements:
                    if command.strip():
                        cursor.execute(command)
                mysql.commit()
                table_names = [item[0] for item in original.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid")
                               if not item[0].startswith(("sqlite_", "patch_locations_"))]
                cursor.execute("SHOW FULL TABLES WHERE Table_type='BASE TABLE'")
                expected = {name for name, _ in cursor.fetchall()} - {"write_lock"}
                if set(table_names) != expected:
                    raise ValueError(f"The {role} source tables do not match the current migration schema.")
                for table in table_names:
                    name = identifier(table)
                    columns = [row[1] for row in original.execute(f"PRAGMA table_info({name})")]
                    if table == "patches":
                        columns.append("rowid")
                    fields = ", ".join(map(identifier, columns))
                    select = f"SELECT {fields} FROM {name}"
                    copy = original.execute(select)
                    statement = f"INSERT INTO {name} ({fields}) VALUES ({','.join(['%s'] * len(columns))})"
                    while batch := copy.fetchmany(150):
                        cursor.executemany(statement, batch)
                    cursor.execute(select)
                    ledger = fingerprint(original.execute(select))
                    if fingerprint(cursor) != ledger:
                        raise ValueError(f"Data verification failed for {role}.{table}.")
                    print(f"{role}.{table}: {ledger[0]:,} verified", flush=True)
                mysql.commit()
                for trigger in triggers:
                    cursor.execute(trigger)
            except BaseException:
                mysql.rollback()
                # This schema was verified empty before creating these objects.
                cursor.execute("SHOW FULL TABLES")
                added = cursor.fetchall()
                cursor.execute("SET FOREIGN_KEY_CHECKS=0")
                try:
                    for name, kind in sorted(added, key=lambda item: item[1] != "VIEW"):
                        kind_sql = "VIEW" if kind == "VIEW" else "TABLE"
                        cursor.execute(f"DROP {kind_sql} {identifier(name)}")
                finally:
                    cursor.execute("SET FOREIGN_KEY_CHECKS=1")
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    args = parser.parse_args()
    settings = mysql_config()
    if not settings:
        parser.error("Set TERRASCOPE_MYSQL_CONFIG to the private connection configuration.")
    args.snapshots.mkdir(parents=True)
    databases = {"staff": args.source / "staff" / "auth.sqlite3",
                 "studio": args.source / "datasets" / "studio.sqlite3"}
    for role, source in databases.items():
        snapshot(source, args.snapshots / f"{role}.sqlite3")
    for role in databases:
        migrate(settings, role, args.snapshots / f"{role}.sqlite3")


if __name__ == "__main__":
    main()
