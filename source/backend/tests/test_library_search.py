import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app import library_search, retrieval, source_coverage
from app.db import DB, User
from app.modules.router import catalog_for
from tests.retrieval_scenario import search_scoped_passages
from tests.test_application import create_kb
from tests.test_v5_native import CFG, decision, document, model


@pytest.mark.parametrize(("topic", "passage"), [
    ("membrane preservation", "For membrane preservation use the storage checklist."),
    ("instrument calibration", "The instrument calibration interval is recorded on the certificate."),
    ("shift handover", "The shift handover record is signed by the incoming operator."),
])
def test_open_and_restricted_library_routes(admin_client, monkeypatch, topic, passage):
    kb = create_kb(admin_client)
    other = create_kb(admin_client, name="Unselected library")
    question = f"What does site S1 require for {topic}?"
    cfg = {**CFG, "hybrid": True}
    with DB() as db:
        user = db.scalar(select(User))
        document(db, kb, "Equipment inventory.", equipment=[], category="pumps")
        target = document(db, kb, passage, category="general", equipment=[])
        document(db, kb, passage, site="S2", category="general", equipment=[])
        document(db, other, passage, category="general", equipment=[])
        async def verify(provider, messages, **options):
            batch = json.loads(messages[-1]["content"])["chunks"]
            return json.dumps({"relevant_indexes": [row["index"] for row in batch if passage in row["text"]]})
        monkeypatch.setattr(retrieval, "complete", verify)
        for policy in ("restricted", "open"):
            model(monkeypatch, decision(scope="category", context_action="clear", sites=["S1"], equipment=[],
                                        library_search=policy, retrieval_query=topic))
            found, scope, _, docs = asyncio.run(search_scoped_passages(
                db, user, cfg, [{"role": "user", "content": question}], [kb]))
            assert all(d.kb_id == kb and d.attributes["catalog_entry"]["site"] == "S1" for d in docs)
            if policy == "open":
                assert scope["_library_candidates"] == [target.id]
                assert found[0]["document_id"] == target.id and found[0]["text"] == passage
            else:
                assert target.id not in {d.id for d in docs}
                assert not found


def test_grouped_search_reads_only_scoped_import_ids_and_embeds_only_query(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    provider = {"id": "test", "model": "test", "base_url": "http://embed.invalid"}
    collection = retrieval.vector_collection(provider)
    cfg = {**CFG, "hybrid": False, "providers": [provider], "embedding_provider_id": "test",
           "qdrant_url": "http://vectors.invalid"}
    question = "What does the incoming shift record?"
    with DB() as db:
        docs = [document(db, kb, "Private imported passage.", equipment=[], site=site,
                         attributes={"vector_collection": collection}) for site in ("S1", "S2")]
        catalog = catalog_for(docs)
        expected = docs[0].id
        embed = AsyncMock(return_value=[[1, 0]])
        monkeypatch.setattr(library_search, "embed", embed)
        client = httpx.AsyncClient
        def respond(request):
            body = json.loads(request.content)
            assert request.url.path == f"/collections/{collection}/points/query/groups"
            assert body["filter"] == {"must": [{"key": "document_id", "match": {"any": [expected]}}]}
            assert body["with_payload"] is False and body["with_vector"] is False
            return httpx.Response(200, json={"result": {"groups": [
                {"id": d.id, "hits": [{"score": 0.9}]} for d in docs
            ]}})
        monkeypatch.setattr(library_search.httpx, "AsyncClient", lambda **kw: client(
            **kw, transport=httpx.MockTransport(respond)))
        scope = decision(equipment=[], sites=["S1"], _library_search=True, _retrieval_query=question)
        selected = {"decision": scope, "files": []}
        result = asyncio.run(library_search.additional_files(db, cfg, catalog, selected, question))
        assert [row["catalog_id"] for row in result] == [expected]
    embed.assert_awaited_once_with(provider, [library_search.native_embedding_query(provider, question)])


def test_vector_only_reports_unavailable_with_locally_searchable_text(admin_client):
    with DB() as db:
        doc = document(db, create_kb(admin_client), "membrane calibration")
        with pytest.raises(retrieval.StoredVectorUnavailable):
            asyncio.run(retrieval.search_chunks(db, {**CFG, "hybrid": False}, "calibration", [doc], {}))


def test_coverage_audit_distinguishes_catalog_and_user_grants(tmp_path, monkeypatch):
    entry = {"catalog_id": "file", "document_ids": ["original"], "package_id": "unit",
             "source_equipment": ["train"], "routing_unit_version": 1, "source_pages": [7]}
    store = SimpleNamespace(catalog={"files": [entry]})
    path = tmp_path / "figure.png"
    path.touch()
    asset = {"kind": "figure", "document_id": "original", "package_id": "unit", "equipment": "train",
             "asset_id": "figure", "source_page": 7}
    docs = [SimpleNamespace(attributes={"catalog_only": True, "catalog_entry": entry})]
    monkeypatch.setattr(source_coverage, "documents_for", lambda *args, **kw: docs)
    items = [(asset, path), ({**asset, "source_page": 8}, path),
             ({**asset, "document_id": "unregistered"}, path), (asset, tmp_path / "missing")]
    assert source_coverage.audit_assets(None, None, store, items)["counts"] == {
        "available": 1, "no_catalog_grant": 1, "no_catalog_owner": 1, "missing_file": 1}
    docs.clear()
    assert source_coverage.audit_assets(None, None, store, [(asset, path)])["counts"] == {"no_readable_registration": 1}
