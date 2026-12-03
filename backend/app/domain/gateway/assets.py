"""Exact string-valued cell lookup, with explicit ambiguity and provenance."""
from contextlib import ExitStack
import json
import re
import sqlite3
from .legacy_assets import AssetStore
from .common import read_json, contained
from .routing import select_entries, add_numeric_prefix_matches

class AmbiguousSelection(ValueError):
    pass


class PermissionReader:
    """Finite read-only registry session for whole-catalog permission checks."""
    def __init__(self, store):
        self.stack = ExitStack()
        self.documents = {}
        try:
            for output, path in store.registries():
                connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
                self.stack.callback(connection.close)
                for (document_id,) in connection.execute("SELECT DISTINCT document_id FROM assets"):
                    self.documents.setdefault(document_id, []).append((output, connection))
        except Exception:
            self.close()
            raise

    def close(self):
        self.stack.close()

    def lookup(self, asset_id, kind=None):
        match = re.fullmatch(r"(?:fig|tbl)_([0-9a-f]{24})_p\d{4,}_[0-9a-f]{16}", asset_id)
        if not match:
            raise ValueError("Permission checks require a canonical asset ID")
        found = []
        for output, connection in self.documents.get("doc_" + match[1], []):
            row = connection.execute("SELECT payload FROM assets WHERE asset_id=?", (asset_id,)).fetchone()
            if row:
                asset = json.loads(row[0])
                if asset.get("asset_id") != asset_id or asset.get("document_id") != "doc_" + match[1]:
                    raise ValueError("Registry asset identity mismatch")
                if kind and asset["kind"] != kind:
                    raise KeyError("Asset is not the requested kind")
                path = contained(output, asset["file_path"])
                if not path.is_file():
                    raise FileNotFoundError("Asset file is missing")
                found.append((asset, path))
        if not found:
            raise KeyError("Unknown asset ID; no same-label fallback is performed")
        if len(found) != 1:
            raise ValueError("Duplicate asset ownership; registry repair required")
        return found[0]

class GatewayStore(AssetStore):
    def permission_reader(self):
        return PermissionReader(self)

    def __init__(self, bundle, cache_dir=None, assets_root=None, enrich_tags=True):
        from pathlib import Path
        self.bundle = Path(bundle).resolve()
        super().__init__(self.bundle / "assets")
        if assets_root is not None:
            self.root = Path(assets_root).resolve()
        self.catalog = read_json(self.bundle/"catalog.json")
        if enrich_tags:
            from .tag_index import enrich_catalog_tags
            self.catalog=enrich_catalog_tags(self.catalog,self.registries(),self.root,cache_dir)
        self.owners = {}
        for entry in self.catalog["files"]:
            for owner in entry["source_equipment"]:
                self.owners[(entry["package_id"], owner)] = entry

    def alias_index(self):
        # The V5 alias map can stay with the catalog when assets live elsewhere.
        paths = [self.bundle/'asset-aliases.json', self.root/'asset-aliases.json',
                 self.root.parent/'asset-aliases.json']
        paths.extend(output/'registry/asset-aliases.json' for output, _ in self.registries())
        return self._alias_cache.get(list(dict.fromkeys(paths)))

    def registries(self):
        """Discover site folders, retaining support for older exported bundles."""
        if self.root.is_dir():
            for site in sorted(self.root.iterdir()):
                if not site.is_dir():
                    continue
                for package in sorted(site.iterdir()):
                    if not package.is_dir():
                        continue
                    output=contained(package,self.output_name)
                    registry=output/'registry/assets.sqlite3'
                    if registry.is_file():
                        yield output,registry
        legacy=self.bundle/'asset-packages'
        if legacy.is_dir():
            yield from AssetStore(legacy,self.output_name).registries()

    def table_value(self, table_id, *, column=None, column_index=None,row_index=None, row_column=None,row_column_index=None, row_value=None, document_id=None):
        asset, _ = self.lookup(table_id, "table")
        if document_id and document_id != asset["document_id"]:
            raise ValueError("Table does not belong to the expected document")
        # Validates the complete CSV against the registry before reading any cell.
        first = self.table(table_id, limit=1)
        headers = asset["table"]["headers"]
        rows = asset["table"]["rows"]
        def resolve_column(selector,explicit_index=None):
            if explicit_index is not None:
                if selector is not None or type(explicit_index) is not int:raise ValueError('Choose an exact header or integer column index')
                selector=explicit_index
            if selector is None:raise ValueError('Choose a column header or index')
            if isinstance(selector,str):
                matches=[i for i,h in enumerate(headers) if h.strip().casefold()==selector.strip().casefold()]
                if len(matches)==1:return matches[0]
                if len(matches)>1:raise AmbiguousSelection('Duplicate header; use column_index or row_column_index')
            if type(selector) is int or (isinstance(selector, str) and selector.isdigit()):
                index = int(selector)
                if not 0 <= index < len(headers):
                    raise ValueError("Column index outside the table")
                return index
            matches = [i for i, h in enumerate(headers) if h.strip().casefold() == str(selector).strip().casefold()]
            if len(matches) != 1:
                raise AmbiguousSelection("Column must match exactly one header; use a zero-based column index. Headers: " + repr(headers))
            return matches[0]
        ci = resolve_column(column,column_index)
        if row_index is not None:
            if row_column is not None or row_column_index is not None or row_value is not None:
                raise ValueError("Choose either row_index or row_column + row_value")
            ri = int(row_index)
            if not 0 <= ri < len(rows):
                raise ValueError("Row index outside the table (data rows are zero-based)")
        else:
            if row_column is None and row_column_index is None or row_value is None:
                raise ValueError("Provide row_index or both row_column and row_value")
            rci = resolve_column(row_column,row_column_index)
            matches = [i for i, row in enumerate(rows) if row[rci].strip().casefold() == str(row_value).strip().casefold()]
            if len(matches) != 1:
                raise AmbiguousSelection(f"Row selector matched {len(matches)} rows; inspect get_table and select row_index. Candidate indexes: {matches[:20]}")
            ri = matches[0]
        return dict(table_id=table_id, document_id=asset["document_id"], row_index=ri, column_index=ci,
                    header=headers[ci], value=rows[ri][ci], row=rows[ri], headers=headers,
                    header_hierarchy=asset["table"]["header_hierarchy"][ci],
                    source=first["source"], notes=asset.get("notes", []),
                    source_context=asset.get("context", ""), quality_flags=asset["quality_flags"],
                    unit_note="Units remain exactly as printed in headers, row labels, notes or cell text; no unit inference or numeric conversion is performed.")

    def scoped_search(self, query, *, category=None, equipment_tag=None, site=None, domain=None, **kwargs):
        # Existing exact document/equipment/package constraints remain available.
        if not any([category, equipment_tag, site, domain]):
            return self.search(query, **kwargs)
        decision = dict(domain=domain or "technical", categories=[category] if category else [],
                        equipment=[equipment_tag] if equipment_tag else [], sites=[site] if site else [])
        # Asset search is a bounded lookup, not a document-context routing step.
        selection = select_entries(self.catalog, decision, routing_policy=False)
        selection = add_numeric_prefix_matches(self.catalog,selection)
        owners = {(e["package_id"], owner) for e in selection["files"] for owner in e["source_equipment"]}
        documents = None
        if equipment_tag:
            documents = set()
            for entry in selection["files"]:
                mention_docs = selection["shared_manual_matches"].get(entry["catalog_id"])
                documents.update(mention_docs if mention_docs is not None else entry.get("document_ids", []))
        limit = kwargs.pop("limit", 10)
        if not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        registry_scope = {e["asset_package"] for e in selection["files"] if e.get("asset_package")}
        part = self.search(query, limit=limit, _owner_scope=owners, _document_scope=documents,
                           _registry_scope=registry_scope or None, **kwargs)
        return dict(results=part["results"], total_matches=part["total_matches"], selection_required=part["selection_required"],
                    searchable_fields=part['searchable_fields'],
                    unmatched_equipment=selection["unmatched_equipment"], scope=selection['decision'],
                    tag_discovery_matches=selection['tag_discovery_matches'],
                    note="Search is restricted to catalog ownership. Use the exact returned F:/T: reference or a legacy full asset ID.")
