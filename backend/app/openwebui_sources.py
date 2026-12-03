"""Register existing OpenWebUI company vectors without copying source content.

Only Qdrant read endpoints are used. Writes stay in Atlas's own database.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import httpx
from sqlalchemy import select

from .config import settings
from .db import AppSetting, DB, Document, Group, KnowledgeBase, KnowledgeFolder
from .database_guard import require_dedicated_database
from .knowledge import folder_path

STATE_KEY = "openwebui-company-libraries"
COLLECTION = "open-webui_knowledge"


def scroll(client, tenant, fields):
    offset, seen = None, set()
    while True:
        body = {"limit": 1000, "with_vector": False, "with_payload": fields,
                "filter": {"must": [{"key": "tenant_id", "match": {"value": tenant}}]}}
        if offset is not None:
            body["offset"] = offset
        response = client.post(f"/collections/{COLLECTION}/points/scroll", json=body)
        response.raise_for_status()
        result = response.json()["result"]
        for point in result["points"]:
            if str(point["id"]) in seen:
                raise ValueError("Duplicate point in OpenWebUI inventory")
            seen.add(str(point["id"]))
            if point.get("payload", {}).get("tenant_id") != tenant:
                raise ValueError("Qdrant returned a different tenant")
            yield point
        offset = result.get("next_page_offset")
        if offset is None:
            break
        if not result["points"]:
            raise ValueError("Incomplete OpenWebUI inventory")


def company_inventory(client, tenant, name):
    files = {}
    for point in scroll(client, tenant, True):
        payload = point["payload"]
        metadata = payload.get("metadata", {})
        file_id, filename, digest = (metadata.get(k) for k in ("file_id", "name", "hash"))
        text = payload.get("text")
        profile = metadata.get("embedding_config")
        if isinstance(profile, str):
            # OpenWebUI versions also store a Python dictionary representation.
            import ast
            profile = ast.literal_eval(profile)
        if (not isinstance(file_id, str) or not file_id or not isinstance(filename, str)
                or not filename or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or not isinstance(text, str) or not text.strip()
                or not isinstance(profile, dict) or profile.get("model") != settings.embedding_model):
            raise ValueError("Incomplete file identity, revision, text or embedding profile")
        file = files.setdefault(file_id, {"id": file_id, "name": filename, "hash": digest, "points": {}})
        if (file["name"], file["hash"]) != (filename, digest):
            raise ValueError("Conflicting OpenWebUI file revisions")
        file["points"][str(point["id"])] = hashlib.sha256(text.encode()).hexdigest()
    if not files:
        raise ValueError("OpenWebUI knowledge base has no indexed files")
    return {"id": tenant, "name": name, "files": list(files.values())}


def register_company_libraries(db, inventories, folder_maps=None):
    require_dedicated_database(db.connection())
    folder_maps = folder_maps or {}
    row = db.get(AppSetting, STATE_KEY) or AppSetting(key=STATE_KEY, value={})
    state = dict(row.value)
    results = []
    for inventory in inventories:
        tenant = inventory["id"]
        prior = state.get(tenant, {})
        kb = db.get(KnowledgeBase, prior.get("library_id")) if prior.get("library_id") else None
        if not kb:
            group = Group(name=inventory["name"][:70] + " access " + tenant[:12],
                          description="Access to imported OpenWebUI company instructions")
            db.add(group)
            db.flush()
            kb = KnowledgeBase(name=inventory["name"], groups=[group.id])
            db.add(kb)
            db.flush()
        existing = {d.attributes.get("openwebui_file_id"): d for d in db.scalars(
            select(Document).where(Document.kb_id == kb.id)) if d.attributes.get("openwebui_file_id")}
        known_folders = set(db.scalars(select(KnowledgeFolder.path).where(KnowledgeFolder.kb_id == kb.id)))
        incoming = {f["id"] for f in inventory["files"]}
        # Retained records from a previous revision stop authorizing retrieval.
        for file_id, document in existing.items():
            if file_id not in incoming:
                document.status = "unavailable"
        for file in inventory["files"]:
            document = existing.get(file["id"])
            if not document:
                document = Document(kb_id=kb.id, title=file["name"], filename=file["name"], path="")
                db.add(document)
            document.title = file["name"]
            document.filename = file["name"]
            document.domain = "nontechnical"
            document.category = "general"
            document.applicability = "company-wide"
            document.status = "ready"
            document.attributes = {**(document.attributes or {}), "catalog_only": True,
                "openwebui_file_id": file["id"], "chunk_count": len(file["points"]),
                "external_qdrant": {"collection": COLLECTION, "text_field": "text",
                    "source_mode": "openwebui", "sha256": file["hash"],
                    "match": {"tenant_id": tenant, "metadata.file_id": file["id"], "metadata.hash": file["hash"]},
                    "point_hashes": file["points"], "embedding_model": settings.embedding_model,
                    "query_prefix": settings.embedding_query_prefix}}
            if file["id"] in folder_maps.get(tenant, {}):
                path = folder_path(folder_maps[tenant][file["id"]])
                document.folder_path = path
                add_folders(db, kb.id, path, known_folders)
        state[tenant] = {"library_id": kb.id, "name": inventory["name"], "files": len(incoming)}
        results.append(state[tenant])
    row.value = state
    db.add(row)
    db.commit()
    return results


def add_folders(db, kb_id, path, known):
    parts = folder_path(path).split("/") if path else []
    for i in range(1, len(parts) + 1):
        parent = "/".join(parts[:i])
        if parent not in known:
            db.add(KnowledgeFolder(kb_id=kb_id, path=parent))
            known.add(parent)


def read_folder_inventory(client, tenant):
    """OpenWebUI 0.12.5 metadata listing; never request file content."""
    files, page, total = {}, 1, None
    while total is None or len(files) < total:
        response = client.get(f"/api/v1/knowledge/{tenant}/files",
                              params={"page": page, "limit": 500, "include_content": "false"})
        response.raise_for_status()
        data = response.json()
        if total is not None and data['total'] != total:
            raise ValueError("OpenWebUI inventory changed during pagination; retry")
        total = data['total']
        if not data['items'] and len(files) < total:
            raise ValueError("Incomplete OpenWebUI folder listing")
        for file in data['items']:
            if file['id'] in files:
                raise ValueError("Duplicate file in OpenWebUI folder listing")
            if file.get('directory_id') and not file.get('directory_path'):
                raise ValueError("OpenWebUI did not resolve a directory path")
            files[file['id']] = {"path": folder_path(file.get('directory_path') or ''),
                                 "name": file['filename'], "hash": file.get('hash')}
        page += 1
    # This endpoint computes a comparison only. It does not upload, remove or
    # update anything; its directory_map includes empty nested directories too.
    response = client.post(f"/api/v1/knowledge/{tenant}/sync/diff", json={"manifest": []})
    response.raise_for_status()
    directories = [folder_path(path) for path in response.json()['directory_map']]
    return files, directories


def apply_source_folders(db, snapshots):
    """Join source file IDs to registered records, preserving every access grant."""
    require_dedicated_database(db.connection())
    folders = {}
    changed = 0
    managed_ids = set()
    for key in ('v5-auto-registration', STATE_KEY):
        state = db.get(AppSetting, key)
        if state:
            if key == STATE_KEY:
                managed_ids.update(v['library_id'] for v in state.value.values())
            else:
                managed_ids.update(state.value.get('libraries', {}).values())
    for doc in db.scalars(select(Document).where(Document.kb_id.in_(managed_ids))):
        binding = doc.attributes.get('external_qdrant')
        if binding:
            tenant, file_id = (binding['match'].get(k) for k in ('tenant_id', 'metadata.file_id'))
        else:
            # Figure/table records use their own metadata tenant; resolve the
            # exact filename within that tenant rather than borrowing prose IDs.
            entry = doc.attributes.get('catalog_entry', {})
            kind = 'figure' if 'figure_catalog_version' in entry else 'table' if 'table_catalog_version' in entry else None
            tenant = snapshots.get('_companions', {}).get(kind)
            matches = [ident for ident, f in snapshots.get(tenant, {}).items() if f['name'] == doc.filename]
            if len(matches) != 1:
                raise ValueError('Missing or ambiguous companion folder identity')
            file_id = matches[0]
        source = snapshots.get(tenant, {}).get(file_id)
        if not source or source['name'] != doc.filename:
            raise ValueError('Missing or conflicting OpenWebUI folder file identity')
        path = folder_path(source['path'])
        doc.folder_path = path
        if doc.kb_id not in folders:
            folders[doc.kb_id] = set(db.scalars(select(KnowledgeFolder.path).where(KnowledgeFolder.kb_id == doc.kb_id)))
        add_folders(db, doc.kb_id, path, folders[doc.kb_id])
        changed += 1
    # Include empty source directories in the same managed target library.
    states = db.get(AppSetting, 'v5-auto-registration')
    v5 = states.value.get('libraries', {}) if states else {}
    company = db.get(AppSetting, STATE_KEY)
    tenant_kbs = {tenant: value['library_id'] for tenant, value in (company.value if company else {}).items()}
    for doc in db.scalars(select(Document).where(Document.kb_id.in_(set(v5.values())))):
        binding = doc.attributes.get('external_qdrant')
        if binding:
            tenant_kbs[binding['match']['tenant_id']] = doc.kb_id
    for kind, tenant in snapshots.get('_companions', {}).items():
        if kind in v5:
            tenant_kbs[tenant] = v5[kind]
    for tenant, paths in snapshots.get('_directories', {}).items():
        kb_id = tenant_kbs.get(tenant)
        if kb_id:
            known = folders.setdefault(kb_id, set(db.scalars(select(KnowledgeFolder.path).where(KnowledgeFolder.kb_id == kb_id))))
            for path in paths:
                add_folders(db, kb_id, path, known)
    db.commit()
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", action="append", default=[],
                        help="Explicit nontechnical OpenWebUI knowledge-base ID")
    parser.add_argument("--folders", type=Path, help="Metadata-only tenant/file-ID to folder-path JSON")
    parser.add_argument("--sync-folders", action="store_true", help="Read and mirror folders for every registered source")
    parser.add_argument("--table-tenant")
    parser.add_argument("--figure-tenant")
    args = parser.parse_args()
    if not args.tenant_id and not args.sync_folders:
        parser.error('Select company tenants or --sync-folders')
    headers = {"api-key": settings.qdrant_api_key} if settings.qdrant_api_key else {}
    with httpx.Client(base_url=settings.qdrant_url, headers=headers, timeout=60, follow_redirects=False) as client:
        names = {p["payload"]["metadata"]["knowledge_base_id"]: p["payload"]["text"].split("\n")[0]
                 for p in scroll(client, "knowledge-bases", True)}
        if any(tenant not in names or names[tenant].lower().startswith("technical") for tenant in args.tenant_id):
            raise ValueError("Select explicit existing nontechnical libraries; V5 uses its catalog registration")
        inventories = [company_inventory(client, tenant, names[tenant]) for tenant in args.tenant_id]
    maps = json.loads(args.folders.read_text(encoding="utf-8")) if args.folders else {}
    if inventories:
        with DB() as db:
            print(json.dumps(register_company_libraries(db, inventories, maps), ensure_ascii=True))
    if args.sync_folders:
        if not settings.openwebui_url or not settings.openwebui_api_key:
            parser.error('Set RAG_OPENWEBUI_URL and RAG_OPENWEBUI_API_KEY for read-only metadata access')
        from .providers import validate_url
        validate_url(settings.openwebui_url)
        companions = {kind: tenant for kind, tenant in [('table', args.table_tenant), ('figure', args.figure_tenant)] if tenant}
        with DB() as db:
            tenants = {d.attributes['external_qdrant']['match']['tenant_id'] for d in db.scalars(select(Document))
                       if d.attributes.get('external_qdrant')}
        snapshots = {'_companions': companions, '_directories': {}}
        with httpx.Client(base_url=settings.openwebui_url, headers={'Authorization': 'Bearer ' + settings.openwebui_api_key},
                          timeout=60, follow_redirects=False) as client:
            for tenant in sorted(tenants | set(companions.values())):
                snapshots[tenant], snapshots['_directories'][tenant] = read_folder_inventory(client, tenant)
        with DB() as db:
            print(json.dumps({'folder_documents_updated': apply_source_folders(db, snapshots)}))


if __name__ == "__main__":
    main()
