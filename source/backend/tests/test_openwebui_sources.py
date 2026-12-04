import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.db import DB, Chunk, Document, KnowledgeBase, KnowledgeFolder, User
from app.external_vectors import verified_chunks
from app.openwebui_sources import (
    company_inventory, register_company_libraries, read_folder_inventory, apply_source_folders,
)
from tests.retrieval_scenario import search_scoped_passages
from tests.test_v5_native import CFG, decision, model


def point(text="Company procedure", tenant="company", file="file-1"):
    return {"id": "point-1", "payload": {"tenant_id": tenant, "text": text, "metadata": {
        "file_id": file, "name": "procedure.docx", "hash": "a" * 64,
        "embedding_config": {"model": settings.embedding_model}}}}


def inventory(points=None):
    points = points if points is not None else [point()]
    def respond(request):
        assert request.url.path.endswith('/points/scroll')
        return httpx.Response(200, json={"result": {"points": points, "next_page_offset": None}})
    with httpx.Client(transport=httpx.MockTransport(respond), base_url="http://qdrant.test") as c:
        return company_inventory(c, "company", "Company procedures")


def test_company_registration_is_repeatable_restricted_and_has_no_content(client):
    data = inventory()
    with DB() as db:
        register_company_libraries(db, [data], {"company": {"file-1": "IMS/Procedures"}})
        doc = db.scalar(select(Document))
        ident = doc.id
        assert doc.folder_path == "IMS/Procedures"
        assert not doc.path and not doc.content and not list(db.scalars(select(Chunk)))
        kb = db.get(KnowledgeBase, doc.kb_id)
        assert kb.groups
        register_company_libraries(db, [data])
        assert db.scalar(select(Document)).id == ident
        assert len(list(db.scalars(select(KnowledgeBase)))) == 1
        binding = doc.attributes['external_qdrant']
        hit = verified_chunks(doc, binding, point(), None)
        assert len(hit) == 1 and hit[0].text == "Company procedure" and hit[0].page is None
        assert not verified_chunks(doc, binding, point("Changed text"), None)
        assert not verified_chunks(doc, binding, point(tenant="another"), None)
        assert not verified_chunks(doc, binding, point(file="another"), None)
        assert not verified_chunks(doc, binding, point(), [])
        altered = point(); altered['id'] = 'unobserved'
        assert not verified_chunks(doc, binding, altered, None)


def test_company_inventory_rejects_conflicting_revision_or_model():
    other = point(); other['id'] = 'point-2'; other['payload']['metadata']['hash'] = 'b' * 64
    with pytest.raises(ValueError, match="Conflicting"):
        inventory([point(), other])
    other['payload']['metadata']['embedding_config']['model'] = 'wrong'
    with pytest.raises(ValueError, match="embedding"):
        inventory([other])
    with pytest.raises(ValueError, match="different tenant"):
        inventory([point(tenant="other")])
    with pytest.raises(ValueError, match="no indexed files"):
        inventory([])


def test_routed_company_query_reuses_vectors_without_local_source(client, monkeypatch):
    topic = "جامعه پذیری کارکنان"
    model(monkeypatch, decision(domain="nontechnical", equipment=[], scope="general",
                               context_action="clear", retrieval_query=topic))
    relevant = point("معارفه کارکنان جدید در نخستین روز کاری.", file="onboarding")
    relevant["id"] = "onboarding-point"
    relevant["payload"]["metadata"]["name"] = "دستورالعمل جامعه پذیری کارکنان جدیدالاستخدام.docx"
    other = point()
    with DB() as db:
        register_company_libraries(db, [inventory([other, relevant])])
        docs = {d.attributes["openwebui_file_id"]: d for d in db.scalars(select(Document))}
        user = db.scalar(select(User))

        def respond(request):
            assert request.url.path.endswith('/points/query')
            filters = json.loads(request.content)["filter"]["should"]
            assert len(filters) == 1
            fields = {f["key"]: f["match"]["value"] for f in filters[0]["must"]}
            hit, score = (relevant, .6) if fields["metadata.file_id"] == "onboarding" else (other, .9)
            return httpx.Response(200, json={"result": {"points": [{**hit, "score": score}]}})

        transport = httpx.MockTransport(respond)
        real_client = httpx.AsyncClient
        cfg = {**CFG, "top_k": 1, "candidate_k": 1, "qdrant_url": "http://qdrant.test",
               "embedding_provider_id": "embedding",
               "providers": [*CFG["providers"], {"id": "embedding", "base_url": "http://embed.test",
                                                "model": settings.embedding_model}]}
        with patch('app.external_vectors.httpx.AsyncClient', side_effect=lambda **kw: real_client(transport=transport, **kw)), \
             patch('app.external_vectors.embed', new=AsyncMock(return_value=[[0.1, 0.2]])), \
             patch('app.retrieval.complete', new=AsyncMock(return_value='{"relevant_indexes":[0]}')):
            sources, _, mode, selected = asyncio.run(search_scoped_passages(
                db, user, cfg, [{"role": "user", "content": "در مورد جامعه‌پذیری کارکنان چی می‌دونی؟"}]
            ))
        assert mode == "semantic-v5" and {d.id for d in selected} == {d.id for d in docs.values()}
        assert [(s["document_id"], s["text"], s["page"]) for s in sources] == [
            (docs["onboarding"].id, relevant["payload"]["text"], None)
        ]


def test_folder_metadata_pages_and_read_only_diff_include_empty_directories():
    def respond(request):
        if request.method == 'GET':
            assert request.url.params['include_content'] == 'false'
            page = int(request.url.params['page'])
            return httpx.Response(200, json={'total': 2, 'items': [{
                'id': str(page), 'filename': f'{page}.docx', 'hash': 'a' * 64,
                'directory_id': 'dir', 'directory_path': 'IMS/Procedures',
            }]})
        assert request.url.path.endswith('/sync/diff')
        assert request.content == b'{"manifest":[]}'
        return httpx.Response(200, json={'directory_map': {'IMS': 'a', 'IMS/Empty': 'b'}})
    with httpx.Client(transport=httpx.MockTransport(respond), base_url='https://openwebui.test') as c:
        files, directories = read_folder_inventory(c, 'company')
    assert set(files) == {'1', '2'}
    assert files['2']['path'] == 'IMS/Procedures'
    assert 'IMS/Empty' in directories


def test_folder_sync_preserves_identity_access_and_empty_folders(client):
    with DB() as db:
        register_company_libraries(db, [inventory()])
        doc = db.scalar(select(Document))
        kb = db.get(KnowledgeBase, doc.kb_id)
        ident, groups = doc.id, list(kb.groups)
        snapshots = {'company': {'file-1': {'name': 'procedure.docx', 'path': 'IMS/Procedures'}},
                     '_directories': {'company': ['IMS/Empty']}}
        assert apply_source_folders(db, snapshots) == 1
        assert db.get(Document, ident).folder_path == 'IMS/Procedures'
        assert db.get(KnowledgeBase, kb.id).groups == groups
        assert set(db.scalars(select(KnowledgeFolder.path))) == {'IMS', 'IMS/Procedures', 'IMS/Empty'}
        assert apply_source_folders(db, snapshots) == 1
        assert len(list(db.scalars(select(Document)))) == 1
        with pytest.raises(ValueError, match='identity'):
            apply_source_folders(db, {'company': {}})
        db.rollback()
