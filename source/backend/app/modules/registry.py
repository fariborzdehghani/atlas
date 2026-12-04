"""Read-only source registry and authorization shared by asset modules."""

from functools import lru_cache
from pathlib import Path

from ..auth import accessible_kb, documents_for
from ..config import settings
from ..db import Document, KnowledgeBase, User
from ..domain.gateway.assets import GatewayStore
from ..domain.gateway.metadata import asset_in_entry


@lru_cache(maxsize=2)
def bundle_store(path, mtime, assets_path):
    # V5 already carries source-backed routing metadata. Avoid rereading stored
    # page text from the raw registries or rebuilding a second tag index.
    return GatewayStore(path, assets_root=assets_path or None, enrich_tags=False)


def store_for(cfg):
    path = cfg.get("bundle_path", "")
    if not path:
        return None
    root = Path(path).resolve()
    assets = ""
    if settings.assets_path:
        asset_root = Path(settings.assets_path).resolve()
        # Accept either the existing bundle directory or its assets/ directory.
        if (asset_root / "assets").is_dir():
            asset_root = asset_root / "assets"
        if not asset_root.is_dir():
            raise FileNotFoundError("RAG_ASSETS_PATH is not an accessible asset directory")
        assets = str(asset_root)
    return bundle_store(str(root), (root / "catalog.json").stat().st_mtime_ns, assets)


def asset_owner(db, user, cfg, reference, allowed_ids=None, allowed_sources=None):
    """Recheck current permissions and owning source before every asset read."""
    user = db.get(User, user.id, populate_existing=True)
    if not user or not user.active:
        raise PermissionError("User access is no longer active")
    doc = db.get(Document, reference)
    if doc:
        kb = db.get(KnowledgeBase, doc.kb_id, populate_existing=True)
        if (
            not kb
            or not accessible_kb(user, kb)
            or (allowed_ids is not None and doc.id not in allowed_ids)
        ):
            raise PermissionError("Asset outside readable scope")
        kind = (
            "table"
            if "table" in doc.attributes
            else "figure"
            if doc.attributes.get("figure")
            else None
        )
        if not kind:
            raise ValueError("Not an asset")
        return (
            {
                "kind": kind,
                "document_id": doc.id,
                "title": doc.title,
                "source_document": doc.title,
                "equipment": doc.attributes.get("catalog_entry", {}).get("equipment_tags", []),
                "source_page": None,
                "source_pdf": doc.filename,
            },
            Path(doc.path),
            doc,
        )
    store = store_for(cfg)
    if not store:
        raise KeyError("Unknown asset")
    asset, path = store.lookup(reference)
    if allowed_sources is not None and asset["document_id"] not in allowed_sources:
        raise PermissionError("Asset outside verified source documents")
    docs = documents_for(db, user, document_ids=allowed_ids, source_document_id=asset["document_id"])
    current_entries = {entry["catalog_id"]: entry for entry in store.catalog["files"]}
    doc = next(
        (
            d
            for d in docs
            if (not d.attributes.get("catalog_only") or
                current_entries.get(d.attributes.get("catalog_entry", {}).get("catalog_id"))
                == d.attributes.get("catalog_entry"))
            if asset_in_entry(asset, d.attributes.get("catalog_entry", {}))
            and (allowed_ids is None or d.id in allowed_ids)
        ),
        None,
    )
    if not doc:
        raise PermissionError("Asset outside readable scope")
    return asset, path, doc
