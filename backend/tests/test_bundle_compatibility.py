"""Existing extraction bundles must preserve source bytes, aliases and exact cells."""

import asyncio
import base64
import csv
import json
import hashlib
import sqlite3
import time
import pytest

from app.ingestion import process_one


def finish_bundle_import(client, kb_id):
    path = "/api/admin/bundle/import"
    accepted = client.post(path, json={"kb_id": kb_id})
    assert accepted.status_code == 202, accepted.text
    ident = accepted.json()["id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = client.get(path).json()
        assert job["id"] == ident
        if job["status"] not in {"queued", "running"}:
            assert job["status"] == "complete", job
            return job
        time.sleep(.02)
    pytest.fail("Bundle import did not finish")


def test_figure_discovery_uses_existing_labels_and_recovers_authorized_chart_parts(tmp_path):
    from app.domain.gateway.legacy_assets import AssetStore

    output = tmp_path / "package/rag_v2"
    (output / "registry").mkdir(parents=True)
    (output / "figure.png").touch()
    document_id = "doc_" + "a" * 24
    common = {
        "document_id": document_id, "kind": "figure", "package_id": "package",
        "equipment": "C-2001", "source_page": 1, "file_path": "figure.png",
        "page_bbox": [0, 0, 100, 100],
    }
    header = {**common, "asset_id": "fig_" + "a" * 24 + "_p0001_" + "1" * 16,
              "bbox": [0, 0, 90, 10], "quality_flags": ["tabular_figure"],
              "caption": "Cold start", "figure_metadata": {"visible_tags": ["C2001_TRIP"]}}
    body = {**common, "asset_id": "fig_" + "a" * 24 + "_p0001_" + "2" * 16,
            "bbox": [0, 12, 90, 70], "quality_flags": ["uncaptioned_graphic"]}
    linked = {**common, "asset_id": "fig_" + "a" * 24 + "_p0002_" + "3" * 16,
              "source_page": 2, "figure_metadata": {"visible_tags": ["C2001_TRIP"]}}
    denied = {**body, "asset_id": "fig_" + "a" * 24 + "_p0001_" + "4" * 16}
    with sqlite3.connect(output / "registry/assets.sqlite3") as db:
        db.execute(
            "CREATE TABLE assets (asset_id TEXT PRIMARY KEY, kind TEXT, document_id TEXT, "
            "source_page INTEGER, search_text TEXT, payload TEXT)"
        )
        db.executemany("INSERT INTO assets VALUES (?,?,?,?,?,?)", [
            (asset["asset_id"], asset["kind"], document_id, asset["source_page"], "", json.dumps(asset))
            for asset in (header, body, linked, denied)
        ])
    store = AssetStore(tmp_path)
    result = store.search(
        "C2001_TRIP", kind="figure", limit=5, _document_scope={document_id},
        _asset_allowed=lambda asset: asset["asset_id"] != denied["asset_id"],
    )
    by_id = {row["asset_id"]: row for row in result["results"]}
    assert set(by_id) == {asset["asset_id"] for asset in (header, body, linked)}
    assert by_id[header["asset_id"]]["figure_parts"][1]["reference"] == body["asset_id"]
    assert by_id[linked["asset_id"]]["linked_figures"][0]["reference"] == header["asset_id"]
    nearby = store.search(
        "", kind="figure", document_id=document_id, limit=1, _near_page=2,
        _document_scope={document_id}, _asset_allowed=lambda asset: asset["asset_id"] != denied["asset_id"],
    )
    assert nearby["total_matches"] == 3 and nearby["results"][0]["asset_id"] == linked["asset_id"]
    assert store.follow_figure_signals(
        [(header, {"C2001_TRIP"})], asset_allowed=lambda asset: True,
    ) == [{
        "reference": linked["asset_id"], "signals": ["C2001_TRIP"],
        "title": None, "source_page": 2, "command_candidate": False,
    }]
    assert store.follow_figure_signals(
        [(header, {"C2001_TRIP"})], asset_allowed=lambda asset: False,
    ) == []
    assert store.follow_figure_signals(
        [(header, {"C2001_TRIP"})], asset_allowed=lambda asset: True, exclude={linked["asset_id"]},
    ) == []

    alternative = {**linked, "asset_id": "fig_" + "a" * 24 + "_p0002_" + "1" * 16,
                   "figure_metadata": {"visible_tags": ["GENERAL_BUS"]}}
    with sqlite3.connect(output / "registry/assets.sqlite3") as db:
        db.execute("INSERT INTO assets (asset_id, kind, document_id, source_page, search_text, payload) "
                   "VALUES (?,?,?,?,?,?)", (
            alternative["asset_id"], "figure", document_id, 2, "", json.dumps(alternative),
        ))
    origin = {**header, "figure_metadata": {"visible_tags": ["C2001_TRIP", "GENERAL_BUS"]}}
    candidates = [(origin, {"C2001_TRIP", "GENERAL_BUS"})]
    assert store.follow_figure_signals(candidates, asset_allowed=lambda asset: True)[0]["reference"] == alternative["asset_id"]
    assert store.follow_figure_signals(
        candidates, asset_allowed=lambda asset: True, preferred_signals={"C2001_TRIP"},
    )[0]["reference"] == linked["asset_id"]


@pytest.mark.parametrize("external_layout", [None, "direct", "bundle"])
@pytest.mark.parametrize("indexed_only", [False, True])
def test_import_existing_registry_and_serve_native_assets(admin_client, tmp_path, monkeypatch, external_layout, indexed_only):
    c = admin_client
    document_id = "doc_" + "a" * 24
    table_id = "tbl_" + "a" * 24 + "_p0001_" + "b" * 16
    figure_id = "fig_" + "a" * 24 + "_p0001_" + "c" * 16
    asset_root = tmp_path / "assets"
    if external_layout:
        from app.config import settings
        external = tmp_path / "existing-assets"
        asset_root = external / ("assets" if external_layout == "bundle" else "tree")
        monkeypatch.setattr(settings, "assets_path", str(external if external_layout == "bundle" else asset_root))
    output = asset_root / "s1/p5010/rag_v2"
    for folder in ["tables", "figures", "registry"]:
        (output / folder).mkdir(parents=True)
    headers, rows = ["Item", "Value", "Unit"], [["Design", "001.20", "bar"]]
    with (output / "tables/source.csv").open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([headers, *rows])
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jZ1kAAAAASUVORK5CYII="
    )
    (output / "figures/source.png").write_bytes(image)
    common = dict(
        document_id=document_id,
        package_id="package",
        package_name="Pump manual",
        equipment="P-5010",
        source_pdf="manual.pdf",
        source_document="Manual",
        source_page=1,
        source_sha256="source-sha",
        label="1",
        title="Operating characteristics",
        description="pump characteristics",
        context="technical figure",
        notes=["Source transcription"],
        quality_flags=["ocr_unverified"],
    )
    table = dict(
        common,
        asset_id=table_id,
        kind="table",
        file_path="tables/source.csv",
        table=dict(headers=headers, rows=rows, header_hierarchy=[[h] for h in headers]),
    )
    figure = dict(
        common,
        asset_id=figure_id,
        kind="figure",
        file_path="figures/source.png",
        pixel_size=[1, 1],
    )
    with sqlite3.connect(output / "registry/assets.sqlite3") as db:
        db.execute(
            "CREATE TABLE assets (asset_id TEXT PRIMARY KEY,kind TEXT,document_id TEXT,package_id TEXT,equipment TEXT,source_page INTEGER,search_text TEXT,payload TEXT)"
        )
        for a in [table, figure]:
            db.execute(
                "INSERT INTO assets VALUES (?,?,?,?,?,?,?,?)",
                (
                    a["asset_id"],
                    a["kind"],
                    document_id,
                    "package",
                    "P-5010",
                    1,
                    "pump",
                    json.dumps(a),
                ),
            )
    (tmp_path / "asset-aliases.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "aliases": {"T:00001": table_id, "F:00001": figure_id},
            }
        )
    )
    source = tmp_path / "manual.md"
    source.write_text(
        f"Source page 1; Equipment: P-5010; Document: Manual; Document ID: {document_id}\n\nمشخصات پمپ P-5010. Table T:00001. Figure F:00001.\n",
        encoding="utf-8",
    )
    entry = dict(
        catalog_id="a" * 12,
        site="S1",
        domain="technical",
        category="pumps",
        parent_category=None,
        equipment_tags=["P-5010"],
        equipment_bases=["P-5010"],
        source_equipment=["P-5010"],
        package_id="package",
        title="راهنمای پمپ P-5010",
        filename="manual.md",
        path="manual.md",
        document_ids=[document_id],
    )
    entries = [entry]
    if indexed_only:
        from app.config import settings
        from app.v5_setup import build_manifest
        entry.update(sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                     routing_unit_version=1, source_pages=[1])
        indexed = {"payload": {"tenant_id": "text-kb", "metadata": {
            "file_id": "indexed-file", "file_hash": entry["sha256"], "name": entry["filename"]}}}
        manifest = build_manifest({"files": entries}, tmp_path, [indexed], "open-webui_knowledge", "text-kb")
        manifest_path = tmp_path / "mapping.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        monkeypatch.setattr(settings, "qdrant_manifest", str(manifest_path))
        source.unlink()
        for kind, asset_id in [("table", table_id), ("figure", figure_id)]:
            entries.append({**entry, "catalog_id": kind + "-permission", "filename": kind + ".md",
                            "path": kind + ".md", kind + "_catalog_version": 1,
                            kind + "_asset_ids": [asset_id]})
    (tmp_path / "catalog.json").write_text(
        json.dumps({"sites": ["S1"], "categories": ["pumps"], "files": entries})
    )
    cfg = c.get("/api/admin/settings").json()
    cfg["bundle_path"] = str(tmp_path)
    assert c.put("/api/admin/settings", json=cfg).status_code == 200
    kb = c.post("/api/knowledge", json={"name": "مدارک تجهیزات دوار"}).json()["id"]
    assert finish_bundle_import(c, kb)["count"] == len(entries)
    assert asyncio.run(process_one()) is not indexed_only
    if indexed_only:
        from app.db import DB, Document, Chunk, Job
        from sqlalchemy import select
        with DB() as db:
            docs = list(db.scalars(select(Document)))
            assert len(docs) == len(entries)
            assert all(d.status == "ready" and d.content == "" and d.path == "" for d in docs)
            assert not list(db.scalars(select(Chunk)))
            assert not list(db.scalars(select(Job)))
        assert c.post(f"/api/documents/{docs[0].id}/reindex").status_code == 409
        assert c.get(f"/api/documents/{docs[0].id}/file").status_code == 409
        assert c.post(f"/api/knowledge/{kb}/reindex").json()["count"] == 0
    result = c.post(
        "/api/assets/T:00001/value", json={"column": "Value", "row_index": 0}
    )
    assert result.status_code == 200, result.text
    assert result.json()["value"] == "001.20"
    assert result.json()["source"]["document_id"] == document_id
    assert c.get("/api/assets/F:00001/image").content == image
    assert c.get("/api/assets/F:99999/image").status_code == 404
    assert finish_bundle_import(c, kb)["count"] == 0
    cfg["modules"]["figures"] = False
    c.put("/api/admin/settings", json=cfg)
    assert c.get("/api/assets/F:00001/image").status_code == 403
