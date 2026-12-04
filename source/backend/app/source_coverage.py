"""Audit extracted figure/table availability as a named user, without modifying any stores.

Run from backend: python -m app.source_coverage --username NAME --reference F:12345
Or scan an exact registry equipment owner with --equipment "owner name".
"""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import sqlite3

from sqlalchemy import select, text

from .auth import documents_for
from .db import DB, User
from .domain.gateway.common import contained
from .domain.gateway.metadata import asset_in_entry
from .modules.registry import store_for
from .providers import config


def audit_assets(db, user, store, assets):
    catalog = {e["catalog_id"]: e for e in store.catalog["files"]}
    owners = defaultdict(list)
    for entry in catalog.values():
        for doc_id in entry.get("document_ids", ()):
            owners[doc_id].append(entry)
    counts = Counter()
    registered = {}
    examples = []
    for asset, path in assets:
        original = asset["document_id"]
        if not path.is_file():
            status = "missing_file"
        elif not owners.get(original):
            status = "no_catalog_owner"
        elif not any(asset_in_entry(asset, entry) for entry in owners[original]):
            status = "no_catalog_grant"
        else:
            if original not in registered:
                docs = documents_for(db, user, source_document_id=original)
                entries = []
                for doc in docs:
                    entry = doc.attributes.get("catalog_entry", {})
                    if not doc.attributes.get("catalog_only") or catalog.get(entry.get("catalog_id")) == entry:
                        entries.append(entry)
                registered[original] = entries
            status = ("available" if any(asset_in_entry(asset, e) for e in registered[original])
                      else "no_readable_registration")
        counts[status] += 1
        if status != "available" and len(examples) < 25:
            examples.append({"source": original, "asset": asset["asset_id"], "page": asset.get("source_page"),
                             "status": status})
    return {"counts": dict(counts), "gap_examples": examples}


def equipment_assets(store, equipment):
    for root, registry in store.registries():
        with closing(sqlite3.connect(registry.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
            for (payload,) in con.execute("SELECT payload FROM assets WHERE equipment=?", (equipment,)):
                asset = json.loads(payload)
                yield asset, contained(root, asset["file_path"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--reference", action="append")
    choice.add_argument("--equipment")
    args = parser.parse_args()
    with DB() as db:
        if db.bind.dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))
        user = db.scalar(select(User).where(User.username == args.username, User.active.is_(True)))
        store = store_for(config(db))
        if not user or not store:
            parser.error("Select an active account and configure the source registry.")
        if args.equipment:
            print(json.dumps(audit_assets(db, user, store, equipment_assets(store, args.equipment))))
        else:
            for ref in args.reference:
                try:
                    result = audit_assets(db, user, store, [store.lookup(ref)])
                except KeyError:
                    result = {"counts": {"unknown_reference": 1}}
                except FileNotFoundError:
                    result = {"counts": {"missing_file": 1}}
                print(json.dumps({"reference": ref, **result}))


if __name__ == "__main__":
    main()
