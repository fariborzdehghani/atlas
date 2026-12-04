"""Exact table inspection; never converts source strings to estimates."""

import csv
from itertools import islice

from .registry import asset_owner, store_for

VERSION = "5.0.0-native.1"


def table_read(
    db,
    user,
    cfg,
    reference,
    offset=0,
    limit=100,
    allowed_ids=None,
    allowed_sources=None,
):
    if not cfg["modules"]["tables"]:
        raise PermissionError("Table module disabled")
    asset, path, doc = asset_owner(
        db, user, cfg, reference, allowed_ids, allowed_sources
    )
    if asset["kind"] != "table":
        raise ValueError("Not a table")
    if not 0 <= offset or not 1 <= limit <= 100:
        raise ValueError("Invalid pagination")
    native = doc.attributes.get("table")
    if native:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            headers_ = next(reader)
            rows = list(islice(reader, offset, offset + limit))
        total = native.get("row_count", len(native.get("rows", [])))
        return {
            "table_id": reference,
            "title": doc.title,
            "headers": headers_,
            "rows": rows,
            "total_rows": total,
            "next_offset": offset + limit if offset + limit < total else None,
            "source": {"document_id": doc.id, "source_pdf": doc.filename},
            "notes": [],
            "quality_flags": [],
        }
    return store_for(cfg).table(reference, offset=offset, limit=limit)


def table_value(db, user, cfg, reference, args, allowed_ids=None, allowed_sources=None):
    data = table_read(db, user, cfg, reference, 0, 100, allowed_ids, allowed_sources)
    asset, path, doc = asset_owner(
        db, user, cfg, reference, allowed_ids, allowed_sources
    )
    if "table" not in doc.attributes:
        return store_for(cfg).table_value(reference, **args)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        headers_ = next(reader)
        rows = list(reader)

    def column(value):
        if isinstance(value, int) or str(value).isdigit():
            i = int(value)
            if 0 <= i < len(headers_):
                return i
        matches = [
            i
            for i, h in enumerate(headers_)
            if h.strip().casefold() == str(value).strip().casefold()
        ]
        if len(matches) != 1:
            raise ValueError("ستون باید دقیقاً یک نتیجه داشته باشد.")
        return matches[0]

    ci = column(args["column"])
    ri = args.get("row_index")
    if ri is not None:
        if args.get("row_column") is not None or args.get("row_value") is not None:
            raise ValueError("Only one row selector is allowed")
        if type(ri) is not int or ri < 0 or ri >= len(rows):
            raise ValueError("ردیف معتبر نیست.")
    else:
        if args.get("row_column") is None or args.get("row_value") is None:
            raise ValueError("انتخاب ردیف لازم است.")
        rci = column(args["row_column"])
        matched = [
            i
            for i, row in enumerate(rows)
            if rci < len(row)
            and row[rci].strip().casefold() == str(args["row_value"]).strip().casefold()
        ]
        if len(matched) != 1:
            raise ValueError("انتخاب ردیف مبهم است؛ شماره ردیف را مشخص کنید.")
        ri = matched[0]
    if ci >= len(rows[ri]):
        raise ValueError("سلول در جدول موجود نیست.")
    return {
        "table_id": reference,
        "value": rows[ri][ci],
        "header": headers_[ci],
        "row": rows[ri],
        "row_index": ri,
        "column_index": ci,
        "source": data["source"],
    }
