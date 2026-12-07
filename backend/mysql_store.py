"""MySQL connections and SQL dialect support for the staff and Dataset Studio stores."""

import json
import os
import re
import sqlite3
from contextlib import contextmanager, suppress
from decimal import Decimal
from functools import lru_cache
from pathlib import Path


def mysql_config():
    path = os.getenv("TERRASCOPE_MYSQL_CONFIG")
    if not path:
        return None
    settings = json.loads(Path(path).read_text(encoding="utf-8"))
    for role in ("staff", "studio"):
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", settings[role]):
            raise ValueError("Use simple MySQL schema names for staff and Dataset Studio.")
    if settings["staff"] == settings["studio"]:
        raise ValueError("Staff and Dataset Studio require distinct MySQL schemas.")
    return settings


def raw_connection(settings, schema):
    import pymysql
    from pymysql.constants import CLIENT

    return pymysql.connect(
        host=settings["host"], port=settings.get("port", 3306),
        user=settings["user"], password=settings["password"], database=schema,
        charset="utf8mb4", collation="utf8mb4_0900_bin", binary_prefix=True,
        connect_timeout=5, read_timeout=35, write_timeout=35, client_flag=CLIENT.FOUND_ROWS,
        init_command="SET SESSION innodb_lock_wait_timeout=20, time_zone='+00:00', "
                     "max_execution_time=25000, optimizer_switch='derived_condition_pushdown=off'",
    )


class Row:
    """Expose column names, positional access and iteration like the existing row type."""

    def __init__(self, names, values):
        self.names = names
        self.values = values

    def keys(self):
        return self.names

    def __getitem__(self, key):
        return self.values[self.names.index(key) if isinstance(key, str) else key]

    def __iter__(self):
        return iter(self.values)

    def __len__(self):
        return len(self.values)


class Result:
    def __init__(self, rows, rowcount, lastrowid):
        self.rows = iter(rows)
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def __iter__(self):
        return self.rows

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


# Mark application parameters before rendering because some dialect rewrites repeat
# an expression or change the order of placeholders.
TOKEN = re.compile(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\?|:[a-zA-Z_][a-zA-Z0-9_]*")
PARAMETER = re.compile(r":_ts_bind_([a-zA-Z0-9_]+)")
NUMERIC_JSON_FIELDS = {"confidence", "quality_score", "concurrency", "priority_rank"}
BOOLEAN_JSON_FIELDS = {"agreement", "multilabel", "offline_review", "primary_review", "research_contribution"}


def _dialect():
    from sqlglot import exp
    from sqlglot.dialects.mysql import MySQL

    class TerraScopeMySQL(MySQL):
        class Generator(MySQL.Generator):
            TRANSFORMS = {
                **MySQL.Generator.TRANSFORMS,
                exp.JSONExtractScalar: lambda self, value: self.jsonextractscalar_sql(value),
            }

            def jsonextractscalar_sql(self, expression):
                document, path = self.sql(expression.this), self.sql(expression.expression)
                value = f"JSON_EXTRACT({document}, {path})"
                last = expression.expression.expressions[-1] if isinstance(expression.expression, exp.JSONPath) else None
                field = last.this if isinstance(last, exp.JSONPathKey) else None
                scalar = f"NULLIF(JSON_UNQUOTE({value}) COLLATE utf8mb4_0900_bin, 'null')"
                if field in NUMERIC_JSON_FIELDS:
                    return f"(({scalar}) + 0e0)"
                if field in BOOLEAN_JSON_FIELDS:
                    return f"(CASE {scalar} WHEN 'true' THEN 1 WHEN 'false' THEN 0 ELSE ({scalar}) + 0 END)"
                return f"({scalar})"

            def jsontype_sql(self, expression):
                return f"(LOWER(JSON_TYPE(JSON_EXTRACT({self.sql(expression.this)}, {self.sql(expression.expression)}))) COLLATE utf8mb4_0900_bin)"

            def filter_sql(self, expression):
                aggregate = expression.this
                value = "1" if isinstance(aggregate.this, exp.Star) else self.sql(aggregate.this)
                return f"{aggregate.key.upper()}(CASE WHEN {self.sql(expression.expression.this)} THEN {value} END)"

            def table_sql(self, expression, **kwargs):
                if isinstance(expression.this, exp.Anonymous) and expression.this.name.lower() == "json_each":
                    document, *path = expression.this.expressions
                    array_path = (path[0].this if path else "$") + "[*]"
                    alias = self.sql(expression.args.get("alias")) or "`json_items`"
                    value_type = "VARCHAR(255) COLLATE utf8mb4_0900_bin" if (
                        isinstance(document, exp.Placeholder) and not path or array_path == "$.compatible_labels[*]"
                    ) else "JSON"
                    return f"JSON_TABLE({self.sql(document)}, '{array_path}' COLUMNS (`key` FOR ORDINALITY, `value` {value_type} PATH '$')) AS {alias}"
                return super().table_sql(expression, **kwargs)

            def anonymous_sql(self, expression):
                if expression.name.lower() == "julianday":
                    stamp = self.sql(expression.expressions[0])
                    return f"(UNIX_TIMESTAMP(REPLACE(LEFT({stamp}, 19), 'T', ' ')) / 86400.0)"
                if expression.name.lower() == "printf":
                    pattern, latitude, longitude = expression.expressions
                    if pattern.this == "Grid %.1f, %.1f":
                        return f"CONCAT('Grid ', FORMAT({self.sql(latitude)},1), ', ', FORMAT({self.sql(longitude)},1))"
                return super().anonymous_sql(expression)

    return TerraScopeMySQL


@lru_cache(maxsize=2048)
def translate(query, studio_schema):
    import sqlglot
    from sqlglot import exp

    positional = iter(range(len(query)))

    def mark(token):
        value = token[0]
        if value == "?":
            return f":_ts_bind_{next(positional)}"
        if value.startswith(":"):
            return f":_ts_bind_{value[1:]}"
        return value

    query = TOKEN.sub(mark, query)
    query = re.sub(r"\bAS MATERIALIZED\s*\(", "AS (", query, flags=re.I)
    query = query.replace("score.key<3", "score.key<=3")
    query = re.sub(r"\bCOLLATE NOCASE\b", "COLLATE utf8mb4_0900_as_ci", query)
    if studio_schema:
        query = query.replace("studio_source.", f"{studio_schema}.")
    statement = sqlglot.parse_one(query, read="sqlite")
    prefix = ""
    if isinstance(statement, exp.Insert):
        alternative = statement.args.get("alternative")
        if alternative == "REPLACE":
            statement.set("alternative", None)
            prefix = "REPLACE"
        elif alternative == "IGNORE":
            statement.set("alternative", None)
            statement.set("ignore", True)
        conflict = statement.args.get("conflict")
        if conflict:
            if not conflict.expressions:
                statement.set("conflict", None)
                statement.set("ignore", True)
            else:
                conflict.set("duplicate", True)
                conflict.set("conflict_keys", None)
                conflict.set("action", exp.Var(this="UPDATE"))
                for column in list(conflict.find_all(exp.Column)):
                    if column.table == "excluded":
                        column.replace(exp.func("VALUES", column.this.copy()))
    converted = mysql_dialect().generate(statement, identify=True)
    if prefix:
        converted = converted.replace("INSERT INTO", f"{prefix} INTO", 1)
    converted = converted.replace("%", "%%")
    keys = []

    def bind(marker):
        identifier = marker[1]
        keys.append(int(identifier) if identifier.isdigit() else identifier)
        return "%s"

    return PARAMETER.sub(bind, converted), tuple(keys)


@lru_cache(maxsize=1)
def mysql_dialect():
    return _dialect()()


class Connection:
    is_mysql = True

    def __init__(self, raw, studio_schema):
        self.raw = raw
        self.studio_schema = studio_schema

    def execute(self, query, values=()):
        return self._run(query, values)

    def executemany(self, query, values):
        return self._run(query, values, many=True)

    def _run(self, query, values, many=False):
        import pymysql

        if query.strip().upper() == "BEGIN":
            return Result((), 0, None)
        statement, keys = translate(query, self.studio_schema)
        try:
            with self.raw.cursor() as cursor:
                if many:
                    cursor.executemany(statement, [tuple(row[key] for key in keys) for row in values])
                else:
                    cursor.execute(statement, tuple(values[key] for key in keys))
                names = tuple(column[0] for column in cursor.description or ())
                rows = [Row(names, tuple(
                    (int(cell) if cell == cell.to_integral_value() else float(cell)) if isinstance(cell, Decimal) else cell
                    for cell in row
                )) for row in cursor.fetchall()] if names else ()
                return Result(rows, cursor.rowcount, cursor.lastrowid)
        except pymysql.IntegrityError as error:
            raise sqlite3.IntegrityError(error.args[1]) from error
        except pymysql.MySQLError as error:
            code = error.args[0]
            raise sqlite3.OperationalError(f"MySQL rejected a database operation ({code}).") from error


@contextmanager
def mysql_connection(settings, role, *, write=False):
    import pymysql

    schema = settings[role]
    try:
        raw = raw_connection(settings, schema)
    except (OSError, pymysql.MySQLError) as error:
        raise sqlite3.OperationalError("Could not connect to the configured MySQL server.") from error
    try:
        raw.begin()
        if write:
            # Match the existing serialized write transactions around quota checks,
            # job claiming, review undo and account setup.
            with raw.cursor() as cursor:
                cursor.execute("SELECT id FROM write_lock WHERE id=1 FOR UPDATE")
        yield Connection(raw, settings["studio"])
        raw.commit()
    except pymysql.MySQLError as error:
        with suppress(pymysql.MySQLError):
            raw.rollback()
        raise sqlite3.OperationalError(f"MySQL transaction failed ({error.args[0]}).") from error
    except BaseException:
        with suppress(pymysql.MySQLError):
            raw.rollback()
        raise
    finally:
        if raw.open:
            raw.close()
