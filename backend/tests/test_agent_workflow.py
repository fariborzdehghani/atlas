"""Regression coverage for attachment continuity and bounded agent recovery."""

import asyncio
import copy
import io
import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image
from sqlalchemy import select

from app import agent, native_agent
from app.db import Chunk, DB, Document, KnowledgeBase, User
from app.ingestion import process_one, tokenize
from app.providers import OutputLengthLimit, ProviderError
from app.research_trace import ResearchTrace
from tests.test_application import create_kb, provider_config, upload
from tests.test_native_agent import mock_provider, tool_call
from tests.test_v5_native import CFG, PROVIDER, decision, document


def make_turn(db, user, *, attached=(), knowledge=False, cfg=None):
    cfg = cfg or {**copy.deepcopy(CFG), "modules": {"router": True, "tables": False, "figures": False}}
    return native_agent.NativeTurn(
        db, user, cfg, PROVIDER, [{"role": "user", "content": "Find the working capacity."}],
        knowledge, None, None, list(attached), [], [], ResearchTrace(lambda *args: None),
    )


def call(turn, name, **args):
    return turn.execute({"name": name, "arguments": json.dumps(args)})


@pytest.mark.parametrize("already_read", [True, False])
def test_native_planner_length_finishes_chat_with_verified_evidence(admin_client, monkeypatch, already_read):
    cfg = provider_config(admin_client)
    cfg["providers"][0]["agent_engine"] = "native"
    assert admin_client.put("/api/admin/settings", json=cfg).is_success
    kb = create_kb(admin_client)
    doc = upload(admin_client, kb, text="Keep the spare seal in its original packaging.")
    steps = ([{"tool_calls": [tool_call("read", "read_attachments")]}] if already_read else [])
    monkeypatch.setattr(native_agent, "complete_with_tools", AsyncMock(side_effect=[*steps, OutputLengthLimit()]))
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"complete": True, "answer_sources": [1]}))

    async def draft(provider, messages):
        assert "original packaging" in messages[0]["content"]
        yield "Use the original packaging [1]."

    monkeypatch.setattr("app.main.stream", draft)
    ident = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{ident}/messages", json={
        "message": "What does this manual say?", "mode": "agent", "attachments": [doc], "knowledge": False,
    })
    assert "event: done" in response.text and "event: error" not in response.text
    answer = admin_client.get(f"/api/conversations/{ident}").json()["messages"][-1]
    assert answer["content"] == "Use the original packaging [1]."
    assert "planner output length" in answer["attributes"]["research_limitations"]
    assert answer["attributes"]["sources"][0]["document_id"] == doc


@pytest.mark.parametrize("engine", ["custom", "native"])
def test_followup_retains_attachment_and_new_set_replaces_it(admin_client, monkeypatch, engine):
    client = admin_client
    cfg = provider_config(client)
    cfg["providers"][0]["agent_engine"] = engine
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    kb = create_kb(client)
    first = upload(client, kb, text="Keep the spare seal in its original packaging.")
    replacement = upload(client, kb, text="The replacement attachment gives different instructions.")
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"complete": True}))

    async def draft(*args):
        yield "Use the attachment [1]."

    monkeypatch.setattr("app.main.stream", draft)

    async def native_reply(provider, messages, tools, **kwargs):
        if messages[-1]["role"] == "tool":
            assert "passages" in json.loads(messages[-1]["content"])
            return {"content": "Use the attachment [1]."}
        return {"content": None, "tool_calls": [tool_call("read", "read_attachments")]}

    monkeypatch.setattr(native_agent, "complete_with_tools", native_reply)
    ident = client.post("/api/conversations", json={}).json()["id"]
    for attachments, expected in [([first], first), ([], first), ([replacement], replacement), ([], replacement)]:
        response = client.post(f"/api/conversations/{ident}/messages", json={
            "mode": "agent", "knowledge": False, "message": "Explain the instructions.", "attachments": attachments,
        })
        assert "event: done" in response.text
        messages = client.get(f"/api/conversations/{ident}").json()["messages"]
        assert {source["document_id"] for source in messages[-1]["attributes"]["sources"]} == {expected}
        assert messages[-2]["attributes"]["attachments"] == attachments
        assert messages[-2]["attributes"]["active_attachments"] == [expected]
        assert messages[-2]["attributes"].get("attachment_files", []) == [
            {"id": ident, "filename": "maintenance.md"} for ident in attachments
        ]


def test_inherited_attachments_are_reauthorized(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    kb = create_kb(client)
    doc = upload(client, kb)
    staff = client.post("/api/admin/users", json={
        "name": "Staff", "email": "attachment@atlas.test", "password": "Attachment-test-passphrase",
    }).json()
    client.post("/api/auth/logout")
    login = client.post("/api/auth/login", json={
        "email": staff["email"], "password": "Attachment-test-passphrase",
    }).json()
    client.headers["X-CSRF-Token"] = login["csrf"]
    captured = []

    async def research(*args, attached, **kwargs):
        captured.append([item.id for item in attached])
        yield "result", {"reply": "Fixture reply", "sources": [], "scope": {},
                         "routing_mode": "disabled", "assets": [], "limitations": []}

    monkeypatch.setattr("app.main.agent_research", research)
    ident = client.post("/api/conversations", json={}).json()["id"]
    for index in range(3):
        if index == 1:
            with DB() as db:
                db.get(KnowledgeBase, kb).owner_id = "another-owner"
                db.commit()
        response = client.post(f"/api/conversations/{ident}/messages", json={
            "mode": "agent", "knowledge": False, "message": "Explain this file.",
            "attachments": [doc] if index == 0 else [],
        })
        assert "event: done" in response.text
    assert captured == [[doc], [], []]
    messages = client.get(f"/api/conversations/{ident}").json()["messages"]
    assert messages[0]["attributes"]["attachment_files"] == []
    assert client.get(f"/api/documents/{doc}/file").status_code == 404


def test_download_restored_upload_requires_original_bytes(admin_client):
    client = admin_client
    original = b"Original attachment content"
    attachment = client.post("/api/attachments", files={
        "file": ("attachment.txt", original, "text/plain"),
    }).json()
    ident = attachment["id"]
    with DB() as db:
        doc = db.get(Document, ident)
        local_file = Path(doc.path)
        doc.path = f"/original-app/data/uploads/{ident}.txt"
        db.commit()

    response = client.get(f"/api/documents/{ident}/file")
    assert response.status_code == 200
    assert response.content == original
    assert response.headers["content-disposition"] == 'attachment; filename="attachment.txt"'

    local_file.write_bytes(b"A different file")
    assert client.get(f"/api/documents/{ident}/file").status_code == 404


def test_native_can_search_and_page_beyond_initial_attachment_chunks(admin_client):
    kb = create_kb(admin_client)
    with DB() as db:
        doc = document(db, kb, text="First attachment section.")
        for ordinal in range(1, 22):
            text = f"Section {ordinal}: " + ("ordinary text " * 55)
            if ordinal == 21:
                text += "unusualneedle capacity is 40 L"
            db.add(Chunk(document_id=doc.id, ordinal=ordinal, text=text, search_text=" ".join(tokenize(text))))
        outside = document(db, kb, text="unusualneedle outside the active attachment")
        db.commit()
        turn = make_turn(db, db.scalar(select(User)), attached=[doc])

        async def run():
            first = await call(turn, "read_attachments")
            assert first["next_offset"] == 8
            second = await call(turn, "read_attachments", document_id=doc.id, offset=8, limit=8)
            assert second["next_offset"] == 16
            result = await call(turn, "read_attachments", document_id=doc.id, query="unusualneedle")
            assert "40 L" in result["passages"] and result["next_offset"] is None
            rejected = await call(turn, "read_attachments", document_id=outside.id)
            assert "error" in rejected
            remaining = await call(turn, "read_attachments", offset=16, limit=8)
            assert remaining["next_offset"] is None

        asyncio.run(run())
        assert len(turn.sources) == 22
        assert {source["document_id"] for source in turn.sources} == {doc.id}
        assert turn.remaining > 0


@pytest.mark.parametrize("engine", ["custom", "native"])
def test_soft_pass_budget_keeps_full_authorized_chunk(admin_client, monkeypatch, engine):
    kb = create_kb(admin_client)
    text = "working capacity context " * 60 + "The working capacity is exactly 40 L."
    with DB() as db:
        doc = document(db, kb, text=text)
        user = db.scalar(select(User))
        cfg = {**copy.deepcopy(CFG), "context_chars": 4000,
               "modules": {"router": True, "tables": False, "figures": False}}
        monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([doc], {}, "semantic-v5")))
        monkeypatch.setattr(native_agent, "route_documents", AsyncMock(return_value=([doc], {}, "semantic-v5")))
        if engine == "custom":
            monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"complete": True}))

            async def run():
                events = [event async for event in agent.research(
                    db, user, cfg, PROVIDER, [{"role": "user", "content": "working capacity"}],
                    knowledge=True, kb_ids=[kb], context_id=None, attached=[], attachment_sources=[], previous_assets=[],
                )]
                return events[-1][1]["sources"]
        else:
            turn = make_turn(db, user, cfg=cfg, knowledge=True)

            async def run():
                await call(turn, "search_knowledge", query="working capacity")
                return turn.sources

        sources = asyncio.run(run())
        assert sources[0]["text"] == text
        assert sources[0]["context_truncated"] is False
        assert "content" not in sources[0]
        assert sum(len(source["text"]) for source in sources) <= cfg["context_chars"]


@pytest.mark.parametrize("ending", ["length", "content_filter", "disconnect"])
def test_custom_incomplete_stream_preserves_draft_and_reports_error(admin_client, monkeypatch, ending):
    client = admin_client
    provider_config(client)

    async def research(*args, **kwargs):
        yield "result", {"sources": [], "scope": {}, "assets": [], "routing_mode": "disabled",
                         "limitations": [], "complete": True, "evidence": {}}

    monkeypatch.setattr("app.main.agent_research", research)
    content = "A partial answer"
    payload = "data: " + json.dumps({"choices": [{"delta": {"content": content}, "finish_reason": None}]}) + "\n\n"
    if ending != "disconnect":
        payload += "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": ending}]}) + "\n\ndata: [DONE]\n\n"
    mock_provider(monkeypatch, lambda request: httpx.Response(200, text=payload))
    ident = client.post("/api/conversations", json={}).json()["id"]
    response = client.post(f"/api/conversations/{ident}/messages", json={
        "mode": "agent", "knowledge": False, "message": "Write an answer.",
    })
    assert "event: error" in response.text and "event: done" not in response.text
    saved = client.get(f"/api/conversations/{ident}").json()["messages"][-1]
    assert saved["content"] == content and saved["attributes"]["status"] == "error"


def test_native_follows_named_file_and_grounded_equipment_within_grants(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    outside_kb = create_kb(admin_client)
    quote = "For capacity of P-5010, see Seal Capacity Guide. Supply comes from V-2200."
    with DB() as db:
        original = document(db, kb, text=quote)
        target = document(db, kb, title="Seal Capacity Guide", text="P-5010 working capacity is 40 L.")
        related = document(db, kb, title="Vessel Guide", equipment=["V-2200"], category="vessels",
                           text="V-2200 working capacity is 80 L.")
        document(db, kb, title=target.title, site="S2", text="P-5010 working capacity is 90 L.")
        document(db, outside_kb, title=target.title, text="P-5010 working capacity is 100 L.")
        document(db, kb, title="Vessel Guide", equipment=["V-2200"], category="vessels", site="S2",
                 text="V-2200 working capacity is 180 L.")
        monkeypatch.setattr(native_agent, "route_documents", AsyncMock(return_value=(
            [original], decision(sites=["S1"]), "semantic-v5",
        )))

        async def select_file(provider, messages, **kwargs):
            candidates = json.loads(messages[-1]["content"])["candidates"]
            assert candidates == [{"index": 0, "title": target.title, "filename": target.filename}]
            return '{"indexes":[0]}'

        monkeypatch.setattr("app.retrieval.complete", select_file)
        turn = make_turn(db, db.scalar(select(User)), knowledge=True)
        turn.kb_ids = [kb]

        async def run():
            await call(turn, "search_knowledge", query="P-5010 capacity")
            result = await call(turn, "discover_documents", query="P-5010 capacity", document_name=target.title,
                                source=1, quote=quote)
            assert {doc["document_id"] for doc in result["documents"]} == {original.id, target.id}
            await call(turn, "search_knowledge", query="P-5010 working capacity")
            result = await call(turn, "discover_documents", query="V-2200 capacity", equipment="V-2200",
                                source=1, quote=quote)
            assert result["verified_scope"]["sites"] == ["S1"]
            await call(turn, "search_knowledge", query="V-2200 working capacity")
            assert turn.scope["equipment"] == ["P-5010"]
            assert {source["document_id"] for source in turn.sources} == {original.id, target.id, related.id}
            assert all("180 L" not in source["text"] for source in turn.sources)

        asyncio.run(run())


def test_native_rejects_fabricated_and_owner_restricted_cross_references(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    quote = "P-5010 supply comes from V-2200."
    with DB() as db:
        doc = document(db, kb, text=quote)
        scope = {**decision(sites=["S1"]), "_named_owner_documents": [doc.id]}
        monkeypatch.setattr(native_agent, "route_documents", AsyncMock(return_value=([doc], scope, "semantic-v5")))
        turn = make_turn(db, db.scalar(select(User)), knowledge=True)

        async def run():
            await call(turn, "search_knowledge", query="P-5010 supply")
            for args in [
                {"query": "V-9999 capacity", "equipment": "V-9999", "source": 1, "quote": quote},
                {"query": "V-2200 capacity", "equipment": "V-2200", "source": 1, "quote": quote},
                {"query": "P-5010 capacity", "document_name": "Invented Guide", "source": 1, "quote": quote},
                {"query": "V-9999 capacity"},
            ]:
                assert "error" in await call(turn, "discover_documents", **args)
            assert turn.search_docs == [doc]

        asyncio.run(run())


def test_native_figure_provider_failure_can_retry_once(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    image = io.BytesIO()
    Image.new("RGB", (20, 10), "white").save(image, format="PNG")
    response = admin_client.post("/api/documents", data={"kb_id": kb, "title": "Seal drawing"},
                                 files={"file": ("seal.png", image.getvalue(), "image/png")})
    assert response.status_code == 200 and asyncio.run(process_one())
    vision = AsyncMock(side_effect=[ProviderError("temporary provider failure"), "Visible label: FLUSH IN"])
    monkeypatch.setattr("app.modules.asset_actions.inspect_figure", vision)
    with DB() as db:
        doc = db.get(Document, response.json()["id"])
        image_model = {"id": "images", "kind": "chat", "model": "image-reader"}
        cfg = {
            **copy.deepcopy(CFG),
            "modules": {"router": True, "tables": False, "figures": True},
            "providers": [image_model],
        }
        turn = make_turn(db, db.scalar(select(User)), attached=[doc], cfg=cfg)
        turn.provider = {**turn.provider, "generation": {"vision_provider_id": "images"}}

        async def run():
            failed = await call(turn, "inspect_figure", figure_id=doc.id)
            assert failed["retryable"] is True
            succeeded = await call(turn, "inspect_figure", figure_id=doc.id)
            assert succeeded["reading"] == "Visible label: FLUSH IN"
            assert "already run" in (await call(turn, "inspect_figure", figure_id=doc.id))["error"]
            assert not turn.failed_actions

        asyncio.run(run())
        assert vision.await_count == 2 and len(turn.asset_items()) == 1
        assert all(call.args[1] == image_model for call in vision.await_args_list)


def test_native_incomplete_location_review_keeps_retrieved_passages(admin_client):
    with DB() as db:
        turn = make_turn(db, db.scalar(select(User)), knowledge=True)
        turn.scope["source_location_only"] = True
        turn.sources = [{"number": 1, "text": "First passage"},
                        {"number": 2, "text": "Relevant passage"}]
        turn.evidence_required = True
        assert turn.result()["sources"] == turn.sources

        turn.review_result = {"answer_sources": [2]}
        turn.review_complete = True
        assert turn.result()["sources"] == turn.sources[1:]


def test_native_temporary_search_failure_has_bounded_retries(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    with DB() as db:
        doc = document(db, kb)
        monkeypatch.setattr(native_agent, "route_documents", AsyncMock(return_value=([doc], {}, "semantic-v5")))
        search = AsyncMock(side_effect=TimeoutError())
        monkeypatch.setattr(native_agent, "search_chunks", search)
        turn = make_turn(db, db.scalar(select(User)), knowledge=True)

        async def run():
            assert (await call(turn, "search_knowledge", query="working capacity"))["retryable"]
            assert (await call(turn, "search_knowledge", query="working capacity"))["retryable"]
            assert "retry limit" in (await call(turn, "search_knowledge", query="working capacity"))["error"]

        asyncio.run(run())
        assert search.await_count == 2


@pytest.mark.parametrize("question", ["What is the leave policy?", "آیین‌نامه مرخصی چه می‌گوید؟"])
def test_native_without_model_tool_calls_still_searches_untagged_policy(monkeypatch, question):
    route = AsyncMock(return_value=([], {"_retrieval_query": "leave policy"}, "semantic-v5"))
    search = AsyncMock(return_value=([], "agent"))
    monkeypatch.setattr(native_agent, "route_documents", route)
    monkeypatch.setattr(native_agent, "search_chunks", search)
    monkeypatch.setattr(native_agent, "complete_with_tools", AsyncMock(return_value={"content": "Private draft"}))
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={
        "complete": True, "knowledge_needed": False, "continue_search": False,
    }))

    async def run():
        return [event async for event in native_agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": question}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    events = asyncio.run(run())
    result = events[-1][1]
    assert not result["complete"] and "incomplete evidence" in result["limitations"]
    assert "reply" not in result and "Private draft" not in repr(events)
    assert "leave policy" not in repr(events[:-1])
    route.assert_awaited_once()
    search.assert_awaited_once()
    assert search.call_args.kwargs == {"query": "leave policy", "exclude": set(), "continuation": True}
