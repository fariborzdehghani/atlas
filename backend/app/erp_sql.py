"""Schema discovery and bounded read-only SQL Server access for the ERP pilot."""

import json
import logging
import re
import struct
from contextlib import closing, contextmanager
from datetime import date, datetime, time, timezone
from decimal import Decimal

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel, SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from .config import settings

logger = logging.getLogger("uvicorn.error").getChild("erp")

MAX_SQL_CHARS = 10000
MAX_ROWS = 75
MAX_TEXT_CHARS = 1500
MAX_RESULT_CHARS = 18000
SCHEMA_PAGE_SIZE = 80
TEXTSIZE_BYTES = 8192

CATALOG_SQL = """
SELECT s.name, o.name, o.type
FROM sys.objects AS o
JOIN sys.schemas AS s ON s.schema_id = o.schema_id
WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0
  AND HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), N'OBJECT', N'SELECT') = 1
ORDER BY s.name, o.name
"""

COLUMNS_SQL = """
SELECT c.name, t.name, c.max_length, c.precision, c.scale, c.is_nullable,
       pk.key_ordinal
FROM sys.columns AS c
JOIN sys.types AS t ON t.user_type_id = c.user_type_id
LEFT JOIN sys.indexes AS i ON i.object_id = c.object_id AND i.is_primary_key = 1
LEFT JOIN sys.index_columns AS pk
  ON pk.object_id = i.object_id AND pk.index_id = i.index_id AND pk.column_id = c.column_id
WHERE c.object_id = OBJECT_ID(QUOTENAME(?) + N'.' + QUOTENAME(?))
ORDER BY c.column_id
OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
"""

FOREIGN_KEYS_SQL = """
SELECT TOP (101) fk.name, srcs.name, src.name, srcc.name, refs.name, ref.name, refc.name, fkc.constraint_column_id
FROM sys.foreign_key_columns AS fkc
JOIN sys.foreign_keys AS fk ON fk.object_id = fkc.constraint_object_id
JOIN sys.objects AS src ON src.object_id = fkc.parent_object_id
JOIN sys.schemas AS srcs ON srcs.schema_id = src.schema_id
JOIN sys.columns AS srcc ON srcc.object_id = src.object_id AND srcc.column_id = fkc.parent_column_id
JOIN sys.objects AS ref ON ref.object_id = fkc.referenced_object_id
JOIN sys.schemas AS refs ON refs.schema_id = ref.schema_id
JOIN sys.columns AS refc ON refc.object_id = ref.object_id AND refc.column_id = fkc.referenced_column_id
WHERE (srcs.name = ? AND src.name = ?) OR (refs.name = ? AND ref.name = ?)
ORDER BY srcs.name, src.name, fk.name, fkc.constraint_column_id
"""

# Only expressions used by the supported SELECT grammar can reach the renderer.
# SQLGlot treats unknown functions as Anonymous and unsupported commands as Command.
READ_NODES = frozenset("""
    Select Union Intersect Except Subquery With CTE From Join Lateral
    Table TableAlias Identifier Column Alias Star Distinct
    Where Group Having Order Ordered Limit LimitOptions Offset Fetch
    And Or Not EQ NEQ LT LTE GT GTE Is In Exists Between Like Escape
    Paren Tuple Literal National Null Neg Add Sub Mul Div Mod
    Count Sum Avg Min Max Abs Round Floor Ceil
    Case If Coalesce Nullif Cast TryCast Convert DataType DataTypeParam
    Lower Upper Trim Length Substring Replace Concat ConcatWs Left Right GroupConcat WithinGroup
    CurrentTimestamp CurrentDate DateAdd DateDiff DateFromParts LastDay
    Year Month Day Extract TimeStrToTime TsOrDsToDate StrToTime
    Window RowNumber Rank DenseRank Lag Lead WindowSpec
    Anonymous Var
""".split())
READ_FUNCTIONS = frozenset("""
    SYSDATETIME SYSUTCDATETIME SYSDATETIMEOFFSET DATEPART DATENAME DATEDIFF_BIG
    DATEFROMPARTS DATETIMEFROMPARTS DATETIME2FROMPARTS DATETRUNC DAY MONTH YEAR
    LTRIM RTRIM CHARINDEX PATINDEX STUFF DATALENGTH FORMAT ISNUMERIC
""".split())
DATE_PARTS = frozenset("""
    YEAR YY YYYY QUARTER QQ Q MONTH MM M DAYOFYEAR DY Y DAY DD D WEEK WK WW
    WEEKDAY DW W HOUR HH MINUTE MI N SECOND SS S MILLISECOND MS
    MICROSECOND MCS NANOSECOND NS ISO_WEEK ISOWK ISOWW TZOFFSET TZ
""".split())


class ERPReadError(ValueError):
    """Failure safe to return to the planner without SQL Server diagnostics."""


def validated_sql(sql, catalog):
    if not isinstance(sql, str) or not sql.strip() or len(sql) > MAX_SQL_CHARS:
        raise ERPReadError("Send one nonempty T-SQL SELECT query of at most 10,000 characters.")
    try:
        statements = [statement for statement in sqlglot.parse(sql, read="tsql") if statement is not None]
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
            raise ERPReadError("Send a single SELECT query, optionally with a CTE or set operation.")
        statement = statements[0]
        for node in statement.walk():
            if (type(node).__name__ not in READ_NODES
                    or isinstance(node, exp.Anonymous) and node.name.upper() not in READ_FUNCTIONS
                    or isinstance(node, exp.Var) and node.name.upper() not in DATE_PARTS
                    or isinstance(node, exp.DataType) and node.this == exp.DType.USERDEFINED
                    or isinstance(node, exp.Identifier) and not re.fullmatch(r"[^\x00-\x1f\x7f]+", node.name)):
                raise ERPReadError("The query uses a construct outside the pilot's supported SELECT syntax.")
            if isinstance(node, (exp.Table, exp.Column)) and (
                node.catalog or node.args.get("catalog") is not None
                or isinstance(node, exp.Column) and node.args.get("db") is not None
            ):
                raise ERPReadError("Use tables from the configured database and table aliases for columns.")

        validated_tables = set()
        physical_tables = set()
        for scope in traverse_scope(statement):
            for reference, source in scope.selected_sources.values():
                if isinstance(reference, exp.Table) and isinstance(source, Scope) and not reference.db:
                    validated_tables.add(id(reference))
                if not isinstance(source, exp.Table):
                    continue
                if not isinstance(source.this, exp.Identifier) or (source.db, source.name) not in catalog:
                    raise ERPReadError("Use exact schema-qualified table or view names returned by inspect_schema.")
                physical_tables.add((source.db, source.name))
                validated_tables.add(id(source))
        if not physical_tables or any(id(table) not in validated_tables for table in statement.find_all(exp.Table)):
            raise ERPReadError("Every table reference must resolve to a visible ERP table, view, or local CTE.")
        rendered = statement.sql(dialect="tsql", identify=True, comments=False, unsupported_level=ErrorLevel.RAISE)
    except (SqlglotError, RecursionError) as exc:
        raise ERPReadError("This SQL could not be parsed and rendered as a supported T-SQL SELECT.") from exc
    return rendered, sorted(physical_tables)


def _odbc_value(value):
    return "{" + value.replace("}", "}}") + "}"


def _datetimeoffset(raw):
    year, month, day, hour, minute, second, fraction, zone_hour, zone_minute = struct.unpack("<6hI2h", raw)
    stamp = datetime(year, month, day, hour, minute, second).isoformat()
    zone = "-" if zone_hour < 0 or zone_minute < 0 else "+"
    subseconds = f"{fraction:09d}"[:7]
    return f"{stamp}.{subseconds}{zone}{abs(zone_hour):02d}:{abs(zone_minute):02d}"


@contextmanager
def erp_connection():
    try:
        import pyodbc
    except ImportError as exc:
        raise ERPReadError("The Atlas host is missing the SQL Server ODBC runtime.") from exc

    fields = {
        "Driver": "ODBC Driver 18 for SQL Server",
        "Server": settings.erp_sql_server,
        "Database": settings.erp_sql_database,
        "UID": settings.erp_sql_username,
        "PWD": settings.erp_sql_password.get_secret_value(),
        "Encrypt": "yes",
        "TrustServerCertificate": "yes" if settings.erp_sql_trust_server_certificate else "no",
    }
    connection_string = ";".join(f"{key}={_odbc_value(value)}" for key, value in fields.items())
    try:
        with closing(pyodbc.connect(connection_string, autocommit=True, timeout=5)) as connection:
            connection.timeout = 12
            connection.add_output_converter(-155, _datetimeoffset)  # SQL_SS_TIMESTAMPOFFSET
            with closing(connection.cursor()) as cursor:
                yield cursor
    except pyodbc.Error as exc:
        state = str(exc.args[0]) if exc.args else ""
        logger.warning("ERP SQL Server failure sqlstate=%s", state if re.fullmatch(r"[A-Z0-9]{5}", state) else "unknown")
        if state in {"HYT00", "HYT01"}:
            message = "SQL Server timed out. Narrow the request or try a simpler query."
        elif state in {"42S02", "42S22"}:
            message = "SQL Server could not find a referenced object or column. Inspect the relevant schema."
        elif state == "42000":
            message = "SQL Server could not execute this SELECT. Check its syntax, functions, types, and table access."
        else:
            message = "SQL Server could not complete this read. Check the connection and permissions."
        raise ERPReadError(message) from exc


def _cell(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value, False
    if isinstance(value, (date, datetime, time)):
        return value.isoformat(), False
    if isinstance(value, Decimal):
        return str(value), False
    if isinstance(value, (bytes, bytearray)):
        return "[binary value omitted]", True
    text = str(value)
    return text[:MAX_TEXT_CHARS], len(text) > MAX_TEXT_CHARS


class ERPDatabase:
    def __init__(self):
        self.catalog = None

    def objects(self):
        if self.catalog is None:
            with erp_connection() as cursor:
                self.catalog = {(schema, name): "view" if kind.strip() == "V" else "table"
                                for schema, name, kind in cursor.execute(CATALOG_SQL)}
        return self.catalog

    def inspect(self, *, schema=None, table=None, search=None, offset=0):
        catalog = self.objects()
        if not table:
            terms = (search or "").casefold().split()
            objects = [(s, name, kind) for (s, name), kind in catalog.items()
                       if (not schema or s == schema)
                       and all(term in f"{s}.{name}".casefold() for term in terms)]
            page = objects[offset:offset + SCHEMA_PAGE_SIZE]
            return {"objects": [{"schema": s, "name": name, "kind": kind} for s, name, kind in page],
                    "next_offset": offset + len(page) if offset + len(page) < len(objects) else None}

        if not schema or (schema, table) not in catalog:
            raise ERPReadError("Choose an exact schema and table/view pair from the object listing.")
        with erp_connection() as cursor:
            rows = cursor.execute(COLUMNS_SQL, schema, table, offset, SCHEMA_PAGE_SIZE + 1).fetchall()
            key_rows = cursor.execute(FOREIGN_KEYS_SQL, schema, table, schema, table).fetchall() if offset == 0 else []
        columns = [{"name": name, "type": kind, "max_bytes": size, "precision": precision, "scale": scale,
                    "nullable": bool(nullable), "primary_key_position": key_position}
                   for name, kind, size, precision, scale, nullable, key_position in rows[:SCHEMA_PAGE_SIZE]]
        keys = [{"name": name, "from": [src_schema, src, src_column], "to": [ref_schema, ref, ref_column],
                 "position": position}
                for name, src_schema, src, src_column, ref_schema, ref, ref_column, position in key_rows[:100]
                if (src_schema, src) in catalog and (ref_schema, ref) in catalog]
        return {"object": {"schema": schema, "name": table, "kind": catalog[schema, table]},
                "columns": columns, "foreign_key_columns": keys, "foreign_keys_truncated": len(key_rows) > 100,
                "next_offset": offset + len(columns) if len(rows) > SCHEMA_PAGE_SIZE else None}

    def read(self, sql, *, reference):
        normalized, tables = validated_sql(sql, self.objects())
        logger.info("ERP pilot SELECT %s %r", reference, normalized)
        with erp_connection() as cursor:
            cursor.execute(f"SET ROWCOUNT {MAX_ROWS + 1}; SET TEXTSIZE {TEXTSIZE_BYTES};")
            cursor.execute(normalized)
            columns = [column[0] for column in cursor.description]
            rows = []
            cells_truncated = False
            budget = MAX_RESULT_CHARS - len(json.dumps(columns, ensure_ascii=False))
            if budget <= 0 or len(columns) > SCHEMA_PAGE_SIZE:
                raise ERPReadError("The result has too many columns. Select only fields needed for the answer.")
            rows_truncated = False
            for raw in cursor:
                if len(rows) >= MAX_ROWS:
                    rows_truncated = True
                    break
                cells = [_cell(value) for value in raw]
                row = [value for value, _ in cells]
                budget -= len(json.dumps(row, ensure_ascii=False)) + 2
                if budget < 0:
                    rows_truncated = True
                    break
                rows.append(row)
                cells_truncated = cells_truncated or any(clipped for _, clipped in cells)
        return {"columns": columns, "rows": rows, "tables": [f"{s}.{name}" for s, name in tables],
                "executed_sql": normalized, "read_at_utc": datetime.now(timezone.utc).isoformat(),
                "rows_truncated": rows_truncated, "cells_truncated": cells_truncated}
