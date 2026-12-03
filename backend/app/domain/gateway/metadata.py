"""Exact source and asset grants for imported Knowledge packages."""

import hashlib
import re


def asset_in_entry(asset, entry):
    if "table_catalog_version" in entry:
        ids = entry.get("table_asset_ids")
        if (
            type(entry["table_catalog_version"]) is not int
            or entry["table_catalog_version"] != 1
            or not isinstance(ids, list)
            or asset.get("kind") != "table"
            or (asset.get("canonical_id") or asset.get("asset_id")) not in ids
        ):
            return False
    if "figure_catalog_version" in entry:
        ids = entry.get("figure_asset_ids")
        if (
            type(entry["figure_catalog_version"]) is not int
            or entry["figure_catalog_version"] != 1
            or not isinstance(ids, list)
            or asset.get("kind") != "figure"
            or (asset.get("canonical_id") or asset.get("asset_id")) not in ids
        ):
            return False
    if (
        asset.get("package_id") != entry.get("package_id")
        or asset.get("equipment") not in entry.get("source_equipment", [])
        or asset.get("document_id") not in entry.get("document_ids", [])
    ):
        return False
    if entry.get("routing_unit_version") == 2:
        return referenced_asset_allowed(asset, entry) or any(
            asset.get("package_id") == scope["package_id"]
            and asset.get("equipment") == scope["equipment_owner"]
            and asset.get("document_id") == scope["document_id"]
            and type(asset.get("source_page")) is int
            and asset["source_page"] in scope["allowed_pages"]
            for scope in entry_source_scopes(entry)
        )
    if entry.get("routing_unit_version") == 1:
        pages = entry.get("source_pages")
        return (
            isinstance(pages, list)
            and bool(pages)
            and type(asset.get("source_page")) is int
            and asset["source_page"] in pages
        )
    return True


def entry_reference_grants(entry):
    records = entry.get("asset_reference_grants", [])
    if not isinstance(records, list):
        raise ValueError("Invalid asset reference grants")
    scopes = entry.get("source_scopes", [])
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid asset reference grant")
        match = re.fullmatch(
            r"(fig|tbl)_([0-9a-f]{24})_p(\d{4,})_[0-9a-f]{16}",
            str(record.get("asset_id", "")),
        )
        if (
            not match
            or record.get("kind") != ("figure" if match[1] == "fig" else "table")
            or record.get("document_id") != "doc_" + match[2]
            or type(record.get("source_page")) is not int
            or record["source_page"] != int(match[3])
            or type(record.get("origin_page")) is not int
            or record.get("package_id") != entry.get("package_id")
            or record.get("equipment_owner") not in entry.get("source_equipment", [])
            or record.get("asset_package") != entry.get("asset_package")
            or not isinstance(record.get("label"), str)
            or not record["label"]
            or not isinstance(record.get("reference"), str)
            or not (
                record["reference"] == record["asset_id"]
                or re.fullmatch(
                    ("F" if record.get("kind") == "figure" else "T") + r":\d{5,}",
                    record["reference"],
                )
            )
            or not any(
                s.get("document_id") == record["document_id"]
                and s.get("package_id") == entry.get("package_id")
                and s.get("equipment_owner") == record.get("equipment_owner")
                and s.get("asset_package") == record.get("asset_package")
                and record["origin_page"] in s.get("allowed_pages", [])
                for s in scopes
            )
        ):
            raise ValueError("Reference grant is outside verified origin source")
    return records


def referenced_asset_allowed(asset, entry):
    if (
        asset.get("package_id") != entry.get("package_id")
        or asset.get("equipment") not in entry.get("source_equipment", [])
        or asset.get("document_id") not in entry.get("document_ids", [])
    ):
        return False
    canonical = asset.get("canonical_id") or asset.get("asset_id")
    return any(
        canonical == r["asset_id"]
        and asset.get("document_id") == r["document_id"]
        and asset.get("package_id") == r["package_id"]
        and asset.get("equipment") == r["equipment_owner"]
        and asset.get("kind") == r["kind"]
        and asset.get("source_page") == r["source_page"]
        for r in entry_reference_grants(entry)
    )


def entry_source_scopes(entry):
    """Exact provenance grants; never combine independent document/page lists."""
    if entry.get("routing_unit_version") != 2:
        pages = (
            entry.get("source_pages")
            if entry.get("routing_unit_version") == 1
            else None
        )
        return [
            dict(
                package_id=entry["package_id"],
                equipment_owner=owner,
                document_id=doc,
                allowed_pages=pages,
                asset_package=entry.get("asset_package"),
            )
            for owner in entry.get("source_equipment", [])
            for doc in entry.get("document_ids", [])
        ]
    scopes = entry.get("source_scopes")
    if not isinstance(scopes, list) or not scopes:
        raise ValueError("Bounded container requires nonempty exact source scopes")
    for scope in scopes:
        if (
            not isinstance(scope, dict)
            or scope.get("package_id") != entry.get("package_id")
            or scope.get("equipment_owner") not in entry.get("source_equipment", [])
            or scope.get("document_id") not in entry.get("document_ids", [])
            or scope.get("asset_package") != entry.get("asset_package")
            or not isinstance(scope.get("allowed_pages"), list)
            or not scope["allowed_pages"]
            or any(type(page) is not int or page < 1 for page in scope["allowed_pages"])
        ):
            raise ValueError("Invalid exact source scope in bounded container")
    return scopes


CANONICAL = re.compile(r"(?:fig|tbl)_[0-9a-f]{24}_p[0-9]{4,}_[0-9a-f]{16}")
TABLE_SOURCE = re.compile(
    r"^Source: (.*?) \| page (\d+) \| (doc_[0-9a-f]{24})\s*$", re.M
)


def metadata_kind(entry):
    kinds = [kind for kind in ("figure", "table") if f"{kind}_catalog_version" in entry]
    if not kinds:
        return None
    if len(kinds) != 1:
        raise ValueError("Mixed metadata kinds")
    kind = kinds[0]
    version = entry[f"{kind}_catalog_version"]
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported metadata version")
    return kind


def validate_metadata(entry, text, lookup):
    kind = metadata_kind(entry)
    if not kind:
        return
    body = text if kind == "figure" else text.partition("\n\n")[2]
    prefix = (
        "Original figure source"
        if kind == "figure"
        else "Original table source metadata"
    )
    ids = entry.get(f"{kind}_asset_ids")
    if (
        not body.startswith(prefix + "\n\n")
        or hashlib.sha256(body.encode()).hexdigest() != entry.get("original_sha256")
        or entry.get("asset_reference_grants")
        or not isinstance(ids, list)
        or not ids
        or any(
            not isinstance(value, str) or not CANONICAL.fullmatch(value)
            for value in ids
        )
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Invalid generated metadata")
    if kind == "figure":
        docs = entry.get("document_ids", [])
        if (
            len(text) > 600
            or len(docs) != 1
            or f"Figure source: {docs[0]}\n" not in text
        ):
            raise ValueError("Invalid figure source")
    elif set(CANONICAL.findall(text)) != set(ids):
        raise ValueError("Table metadata differs from its exact grants")
    locations = {}
    for value in ids:
        asset, _ = lookup(value, kind)
        if not asset_in_entry(asset, entry):
            raise ValueError("Metadata asset is outside its exact source scope")
        locations[value] = (asset["document_id"], asset["source_page"])
    if kind == "table":
        observed = {}
        for segment in table_metadata_segments(body):
            for value in CANONICAL.findall(segment["content"]):
                if value in observed:
                    raise ValueError("Duplicate table metadata reference")
                observed[value] = (segment["document_id"], segment["source_page"])
        if observed != locations:
            raise ValueError("Table metadata has incorrect source markers")


def validate_catalog_metadata(entry, lookup):
    """Validate exact permission joins using the catalog and original registries."""
    kind = metadata_kind(entry)
    if not kind:
        return
    ids = entry.get(f"{kind}_asset_ids")
    if (not isinstance(ids, list) or not ids
            or entry.get("asset_reference_grants")
            or any(not isinstance(value, str) or not CANONICAL.fullmatch(value) for value in ids)
            or len(ids) != len(set(ids))):
        raise ValueError("Invalid exact catalog asset permissions")
    for value in ids:
        asset, _ = lookup(value, kind)
        if not asset_in_entry(asset, entry):
            raise ValueError("Catalog asset is outside its exact source scope")


def table_metadata_segments(text):
    matches = list(TABLE_SOURCE.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield dict(
            document_id=match[3],
            source_page=int(match[2]),
            source_document=match[1],
            format_version="table-metadata-v1",
            content=text[match.start() : end],
        )
