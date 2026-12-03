"""Read-only Qdrant inspection and explicit V5 mapping; no vectors are written."""
import argparse
import json
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from .config import settings
from .v5_hashes import HASH_FIELDS, metadata_hash_values


def build_manifest(catalog, root, points, collection, tenant, vector_name=None):
    tenants = {tenant} if isinstance(tenant, str) else set(tenant)
    by_name = {}
    hashes = {}
    for point in points:
        payload = point.get("payload", {})
        if payload.get("tenant_id") not in tenants:
            raise ValueError("Qdrant returned a point from a different tenant")
        metadata = payload.get("metadata", {})
        ident = metadata.get("file_id")
        name = metadata.get("name") or metadata.get("source")
        if isinstance(ident, str) and isinstance(name, str):
            by_name.setdefault(name, set()).add((payload["tenant_id"], ident))
            identity = (payload["tenant_id"], ident)
            hashes.setdefault(identity, set()).add(frozenset(metadata_hash_values(metadata).items()))
    files = {}
    for entry in catalog["files"]:
        if any(key in entry for key in ("figure_catalog_version", "table_catalog_version")):
            continue
        # Exact names only; no fuzzy matching or neighboring-equipment inference.
        identities = by_name.get(entry["filename"], set())
        if len(identities) != 1:
            raise ValueError("Missing or ambiguous Qdrant file identity: " + entry["filename"])
        digest = entry.get("sha256", "")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("V5 catalog requires an exact indexed file hash")
        owner_tenant, file_id = next(iter(identities))
        identity = (owner_tenant, file_id)
        matching_fields = [{field for field, value in row if value == digest} for row in hashes[identity]]
        if not matching_fields or any(not fields for fields in matching_fields):
            raise ValueError("Cannot verify Qdrant file revision against the catalog (no matching metadata.hash/file_hash on every point): " + entry["filename"])
        # Prefer the standard indexed hash when every point supplies it. Mixed
        # aliases retain all points through an exact hash OR, never a sample.
        common_fields = set.intersection(*matching_fields)
        available_fields = set.union(*matching_fields)
        common = [field for field in HASH_FIELDS if field in common_fields]
        fields = common[:1] or [field for field in HASH_FIELDS if field in available_fields]
        matches = {"tenant_id": owner_tenant, "metadata.file_id": file_id}
        if len(fields) == 1:
            matches[fields[0]] = digest
        binding = {"collection": collection, "text_field": "text",
                   "match": matches, "hash_fields": fields, "sha256": digest}
        if vector_name:
            binding["vector_name"] = vector_name
        files[entry["catalog_id"]] = binding
    if not files:
        raise ValueError("No V5 prose files found")
    return {"version": 2, "embedding_model": settings.embedding_model,
            "query_prefix": settings.embedding_query_prefix, "files": files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inspect", "map", "register"])
    parser.add_argument("--collection")
    parser.add_argument("--tenant-id", action="append")
    parser.add_argument("--vector-name")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--kb-id")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    if args.action == "register":
        if not args.kb_id:
            parser.error("register requires an existing Atlas --kb-id")
        from sqlalchemy import select
        from .db import User
        from .main import ImportBody, import_bundle
        from .v5_registration import registration_session
        with registration_session(wait=True) as db:
            administrator = db.scalar(select(User).where(User.role == "admin", User.active.is_(True)))
            if not administrator:
                raise ValueError("Create the initial administrator first")
            result = import_bundle(ImportBody(kb_id=args.kb_id, refresh=args.refresh), administrator, db)
            print(json.dumps(result))
        return
    if not settings.qdrant_url:
        parser.error("Set RAG_QDRANT_URL")
    headers = {"api-key": settings.qdrant_api_key} if settings.qdrant_api_key else {}
    with httpx.Client(base_url=settings.qdrant_url.rstrip("/"), headers=headers, timeout=60,
                      follow_redirects=False) as client:
        def request(path, body=None):
            response = client.get(path) if body is None else client.post(path, json=body)
            response.raise_for_status()
            return response.json()["result"]
        if args.action == "inspect":
            for item in request("/collections")["collections"]:
                collection = item["name"]
                info = request("/collections/" + quote(collection, safe=""))
                print(json.dumps({"collection": collection, "points_count": info.get("points_count"),
                                  "vectors": info.get("config", {}).get("params", {}).get("vectors")}, ensure_ascii=False))
                if collection.endswith("_knowledge"):
                    kb_points, offset = [], None
                    while True:
                        body = {"limit": 256, "with_vector": False, "with_payload": ["text", "metadata"],
                                "filter": {"must": [{"key": "tenant_id", "match": {"value": "knowledge-bases"}}]}}
                        if offset is not None:
                            body["offset"] = offset
                        result = request("/collections/" + quote(collection, safe="") + "/points/scroll", body)
                        kb_points.extend(result["points"])
                        offset = result.get("next_page_offset")
                        if offset is None:
                            break
                        if len(kb_points) >= 10000:
                            raise ValueError("Knowledge inventory exceeds inspection limit")
                    for point in kb_points:
                        metadata = point.get("payload", {}).get("metadata", {})
                        print(json.dumps({"knowledge_base_id": metadata.get("knowledge_base_id"),
                                          "name": point.get("payload", {}).get("text", "").split("\n")[0][:200]}, ensure_ascii=False))
            return
        if not all((args.collection, args.tenant_id, args.output, settings.bundle_path)):
            parser.error("map requires --collection, --tenant-id, --output and RAG_BUNDLE_PATH")
        root = Path(settings.bundle_path).resolve()
        points, offset = [], None
        while True:
            body = {"limit": 1000, "with_vector": False, "with_payload": ["tenant_id", "metadata"],
                    "filter": {"must": [{"key": "tenant_id", "match": {"any": args.tenant_id}}]}}
            if offset is not None:
                body["offset"] = offset
            result = request("/collections/" + quote(args.collection, safe="") + "/points/scroll", body)
            points.extend(result["points"])
            offset = result.get("next_page_offset")
            if offset is None:
                break
            if len(points) >= 200000:
                raise ValueError("Incomplete Qdrant inventory; mapping was not written")
        manifest = build_manifest(json.loads((root / "catalog.json").read_text(encoding="utf-8")),
                                  root, points, args.collection, args.tenant_id, args.vector_name)
        # Exclusive creation prevents accidental replacement of a working binding.
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2, ensure_ascii=False)
        args.output.chmod(0o640)
        print(f"Mapped {len(manifest['files'])} V5 prose files; Qdrant unchanged")


if __name__ == "__main__":
    main()
