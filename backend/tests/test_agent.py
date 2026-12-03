import asyncio
import base64
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app import agent
from app.db import DB, Document, Message, User
from app.ingestion import process_one
from app.modules.asset_actions import asset_actions, diagram_observation
from sqlalchemy import select
from tests.test_application import provider_config
from tests.test_v5_native import CFG, PROVIDER, csv_asset, decision, document, library, model


def test_agent_prioritizes_manuals_then_searches_full_verified_scope(monkeypatch):
    manual = SimpleNamespace(id="manual", attributes={
        "catalog_entry": {"packing_version": 4, "subjects": ["operation"]},
    })
    other = SimpleNamespace(id="other", attributes={})
    docs = [other, manual]
    scope = {"_document_subjects": ["operation"]}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=(docs, scope, "semantic-v5")))
    search = AsyncMock(return_value=([], "agent"))
    monkeypatch.setattr(agent, "search_chunks", search)
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"continue_search": False}))
    assets = AsyncMock()
    monkeypatch.setattr(agent, "asset_actions", assets)

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "How do I start it?"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    asyncio.run(check())
    assert [call.args[3] for call in search.await_args_list] == [[manual], docs]
    assets.assert_not_awaited()


def test_optional_asset_search_reopens_only_for_new_scoped_evidence(monkeypatch):
    doc = SimpleNamespace(id="manual", attributes={})
    scope = {"_initial_evidence": "text"}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([doc], scope, "semantic-v5")))
    text_results = [[{"chunk_id": str(i), "text": text}] for i, text in enumerate([
        "First passage.", "Another passage.", "See the related original Table T:00001.",
    ])]
    monkeypatch.setattr(agent, "search_chunks", AsyncMock(
        side_effect=[(rows, "agent") for rows in text_results],
    ))
    monkeypatch.setattr(agent, "assess", AsyncMock(side_effect=[
        {"search_assets": True, "query": "first query"},
        {"search_assets": True, "query": "second query"},
        {"search_assets": True},
        {"continue_search": False},
    ]))
    assets = AsyncMock(side_effect=[
        {"status": "no_verified_assets", "items": []},
        {"status": "completed", "items": [{"kind": "value", "reference": "T:00001", "value": "40 L"}]},
    ])
    monkeypatch.setattr(agent, "asset_actions", assets)

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "How much does it hold?"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    result = asyncio.run(check())[-1][1]
    assert assets.await_count == 2
    assert result["assets"][0]["reference"] == "T:00001"


def test_research_deadline_carries_forward_evidence(monkeypatch):
    doc = SimpleNamespace(id="manual", attributes={})
    monkeypatch.setattr(agent, "RESEARCH_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([doc], {}, "semantic-v5")))
    monkeypatch.setattr(agent, "search_chunks", AsyncMock(return_value=(
        [{"chunk_id": "chunk", "text": "Relevant passage."}], "semantic-v5",
    )))

    async def slow_review(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(agent, "assess", slow_review)
    assets = AsyncMock()
    monkeypatch.setattr(agent, "asset_actions", assets)

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "How do I check it?"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    result = asyncio.run(check())[-1][1]
    assert "research time limit" in result["limitations"]
    assert result["sources"][0]["text"] == "Relevant passage."
    assets.assert_not_awaited()


def test_agent_checks_assets_before_following_an_equipment_reference(admin_client, monkeypatch):
    kb = library(admin_client)
    provider_config(admin_client)
    quote = "P-5010 seal flush comes from reservoir V-2200."
    with DB() as db:
        document(db, kb, text=quote)
        document(db, kb, text="Reservoir V-2200 working capacity is 40 L.",
                 equipment=["V-2200"], category="vessels")
        document(db, kb, text="Reservoir V-2200 working capacity is 90 L.",
                 equipment=["V-2200"], category="vessels", site="S2")
    model(monkeypatch, decision(sites=["S1"]))
    plan = {
        "complete": False, "missing": "Working capacity of the supplying reservoir",
        "query": "V-2200 reservoir working capacity",
        "public_update": "در حال بررسی ظرفیت مخزن تغذیهٔ سیستم آب‌بندی هستم.",
        "related_equipment": {"tag": "V-2200", "source": 1, "quote": quote},
        "finding": {"source": 1, "quote": quote},
    }
    review = AsyncMock(side_effect=[plan, {"complete": True}])
    monkeypatch.setattr(agent, "assess", review)

    async def search_assets(*args, research_question, **kwargs):
        assert review.await_count == 1
        assert research_question.startswith(plan["missing"])
        assert plan["query"] in research_question
        return {"items": [], "status": "no_verified_assets"}

    assets = AsyncMock(side_effect=search_assets)
    monkeypatch.setattr(agent, "asset_actions", assets)

    async def draft(provider, messages):
        assert review.await_count == 2 and assets.await_count == 1
        assert "40 L" in messages[0]["content"]
        assert "90 L" not in messages[0]["content"]
        with DB() as db:
            saved = db.scalar(select(Message).where(Message.conversation_id == chat, Message.role == "assistant"))
            assert saved.attributes["status"] == "streaming"
            assert saved.attributes["research"][-1]["kind"] == "answer"
        yield "40 L"
        yield " [2]"

    monkeypatch.setattr("app.main.stream", draft)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={
        "message": "At S1, what is the working capacity of the reservoir supplying P-5010?",
        "mode": "agent",
    })
    events = [line[7:] for line in response.text.splitlines() if line.startswith("event: ")]
    assert events[0] == "meta"
    assert events.count("sources") == 1 and events[-1] == "done"
    assert events.index("activity") < events.index("sources") < events.index("token")
    assert events.count("token") == 2
    assert events[-4:] == ["token", "token", "activity", "done"]
    assert plan["public_update"] in response.text.split("event: token")[0]
    assert "تجهیز مرتبط" in response.text
    assert "بررسی کافی بودن شواهد…" in response.text
    assert "جمع بندی جستجو…" in response.text
    messages = admin_client.get(f"/api/conversations/{chat}").json()["messages"]
    assert messages[-1]["content"] == "40 L [2]"
    assert messages[-1]["attributes"]["chat_mode"] == "agent"
    assert [s["number"] for s in messages[-1]["attributes"]["sources"]] == [1, 2]
    history = messages[-1]["attributes"]["research"]
    assert any(item["kind"] == "finding" and item["detail"] == quote for item in history)
    assert any(item.get("public_update") == plan["public_update"] for item in history)
    assert all(item["state"] != "running" for item in history)
    assert history[-1]["kind"] == "answer" and history[-1]["elapsed_ms"] >= 0


def test_saved_references_expose_original_title_to_older_clients(admin_client):
    ident = admin_client.post("/api/conversations", json={}).json()["id"]
    reference = {
        "number": 1, "title": "Equipment document bundle",
        "source_title": "Switch instructions", "page": 5,
    }
    legacy = {"number": 2, "title": "Native operations file", "page": 3}
    with DB() as db:
        message = Message(
            conversation_id=ident, role="assistant", content="See [1].",
            attributes={
                "sources": [reference, legacy],
                "research": [
                    {"kind": "finding", "sources": [reference]},
                    {"kind": "review", "title": "بررسی کفایت شواهد"},
                    {"kind": "result", "title": "جمع‌بندی پژوهش"},
                ],
            },
        )
        db.add(message)
        db.commit()
        message_id = message.id
    response = admin_client.get(f"/api/conversations/{ident}")
    saved = response.json()["messages"][0]["attributes"]
    expected = {**reference, "title": "Switch instructions", "file_title": "Equipment document bundle"}
    assert saved["sources"] == [expected, legacy]
    assert saved["research"][0]["sources"] == [expected]
    assert [step["title"] for step in saved["research"][1:]] == [
        "بررسی کافی بودن شواهد", "جمع بندی جستجو",
    ]
    with DB() as db:
        assert db.get(Message, message_id).attributes["sources"] == [reference, legacy]


def test_agent_retries_with_new_queries_and_stops_at_the_pass_limit(monkeypatch):
    document_stub = SimpleNamespace(id="manual", attributes={})
    table = SimpleNamespace(id="tables", attributes={"catalog_entry": {"table_catalog_version": 1}})
    scope = {"equipment": ["P-5010"]}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(
        return_value=([document_stub, table], scope, "semantic-v5")
    ))
    review = AsyncMock(side_effect=[
        {"query": f"flush pressure stage {index}", "search_assets": False,
         "related_equipment": {"tag": "V-2200", "source": 1, "quote": "Invented V-2200"}}
        for index in range(agent.TEXT_PASSES)
    ])
    monkeypatch.setattr(agent, "assess", review)
    asset_search = AsyncMock()
    monkeypatch.setattr(agent, "asset_actions", asset_search)

    async def chunks(db, cfg, question, docs, scope, *, query, exclude):
        assert docs == [document_stub]
        index = len(exclude)
        assert exclude == {f"chunk-{i}" for i in range(index)}
        assert query == (f"flush pressure stage {index - 1}" if index else None)
        return ([{"chunk_id": f"chunk-{index}", "text": "Partial evidence"}], "agent")

    monkeypatch.setattr(agent, "search_chunks", chunks)

    async def run():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "P-5010 flush pressure"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[],
            previous_assets=[],
        )]

    events = asyncio.run(run())
    files = next(data for event, data in events
                 if event == "activity" and data["kind"] == "files" and data["state"] == "complete")
    assert files["document_count"] == 1
    assert [doc["document_id"] for doc in files["documents"]] == ["manual"]
    outcome = events[-1][1]
    assert review.await_count == agent.TEXT_PASSES
    assert len(outcome["sources"]) == agent.TEXT_PASSES
    assert outcome["limitations"] == ["text pass limit"]
    asset_search.assert_not_awaited()


def test_agent_reads_table_cells_and_sends_figure_pixels(admin_client, monkeypatch):
    kb = library(admin_client)
    table_id = csv_asset(admin_client, kb)
    image = io.BytesIO()
    Image.new("RGB", (20, 10), "white").save(image, format="PNG")
    uploaded = admin_client.post(
        "/api/documents",
        data={"kb_id": kb, "title": "Seal drawing", "equipment": "P-5010", "category": "pumps"},
        files={"file": ("drawing.png", image.getvalue(), "image/png")},
    )
    assert uploaded.status_code == 200 and asyncio.run(process_one())
    figure_id = uploaded.json()["id"]
    planner = AsyncMock(side_effect=[
        json.dumps({"tool": tool, "arguments": args})
        for tool, args in [
            ("get_table", {"table_id": table_id}),
            ("get_table_value", {"table_id": table_id, "column": "0", "row_index": 0}),
            ("inspect_figure", {"figure_id": figure_id}),
            ("finish", {}),
        ]
    ])
    monkeypatch.setattr("app.modules.asset_actions.complete", planner)

    activities = []

    def progress(stage, tool, output=None):
        activities.append((stage, tool))
        return "activity-id"

    async def vision(provider, messages, **kwargs):
        assert activities[-1] == ("start", "inspect_figure")
        assert kwargs["json_mode"] is True
        parts = messages[-1]["content"]
        prefix, encoded = parts[1]["image_url"]["url"].split(",", 1)
        assert prefix == "data:image/jpeg;base64"
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as sent:
            assert sent.size == (20, 10)
        return json.dumps({"kind": "observation", "reading": "The drawing labels the upper connection FLUSH IN."})

    monkeypatch.setattr("app.modules.figures.complete", vision)
    with DB() as db:
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": "Read the seal schedule and drawing."}], [],
            [db.get(Document, ref) for ref in (table_id, figure_id)],
            {"assets_required": True}, research_question="Locate the flush connection.", progress=progress,
        ))
    assert result["status"] == "completed"
    assert [item["kind"] for item in result["items"]] == ["table", "value", "figure"]
    assert result["items"][1]["value"] == result["items"][0]["rows"][0][0]
    assert "FLUSH IN" in result["visual_evidence"][0]["reading"]
    assert activities[-3:] == [
        ("complete", "inspect_figure"), ("start", "plan_asset"), ("complete", "plan_asset"),
    ]


def test_agent_discovers_files_after_empty_initial_routing(monkeypatch):
    doc = SimpleNamespace(id="additional", title="Seal instructions", filename="seal.txt", attributes={})
    scope = {"domain": "technical", "equipment": ["P-5010"]}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([], scope, "semantic")))
    discovery = AsyncMock(return_value=([doc], scope))
    monkeypatch.setattr(agent, "discover_documents", discovery)
    monkeypatch.setattr(agent, "assess", AsyncMock(side_effect=[
        {"complete": False, "query": "P-5010 seal instructions", "expand_files": True, "search_assets": False},
        {"complete": True},
    ]))
    monkeypatch.setattr(agent, "search_chunks", AsyncMock(return_value=([
        {"chunk_id": "seal", "title": doc.title, "page": 2, "site": "S1", "text": "Flush supply is 5 bar."},
    ], "agent")))

    async def run():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "P-5010 flush pressure"}],
            knowledge=True, kb_ids=["chosen"], context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    events = asyncio.run(run())
    assert discovery.await_count == 1
    assert discovery.call_args.args[5] == ["chosen"]
    assert events[-1][1]["complete"] is True
    assert events[-1][1]["sources"][0]["chunk_id"] == "seal"


def test_file_discovery_preserves_site_equipment_and_library_grants(admin_client, monkeypatch):
    from app.retrieval import discover_documents
    kb = library(admin_client)
    outside_kb = library(admin_client)
    with DB() as db:
        expected = document(db, kb, title="Seal capacity", filename="capacity.txt")
        document(db, kb, title="Seal capacity", site="S2")
        document(db, kb, title="Seal capacity", equipment=["P-9999"])
        document(db, outside_kb, title="Seal capacity")
        user = db.scalar(select(User).where(User.role == "admin"))

        async def select_files(provider, messages, **kwargs):
            candidates = json.loads(messages[-1]["content"])["candidates"]
            assert candidates == [{"index": 0, "title": expected.title, "filename": expected.filename}]
            return '{"indexes":[0]}'

        monkeypatch.setattr("app.retrieval.complete", select_files)
        found, scope = asyncio.run(discover_documents(
            db, user, CFG, PROVIDER, [{"role": "user", "content": "S1 P-5010 seal capacity"}], [kb],
            decision(sites=["S1"]), "seal capacity", reference="capacity.txt",
        ))
        assert [doc.id for doc in found] == [expected.id]
        assert scope["equipment"] == ["P-5010"] and scope["sites"] == ["S1"]


def test_links_require_observed_quotes_in_text_or_inspected_assets():
    sources = [{"number": 1, "text": "Refer to Seal Capacity Guide."}]
    assert agent.grounded_source({"source": 1, "quote": "Invented Guide"}, sources) is None
    assert agent.grounded_source({"source": 1, "quote": "Seal Capacity Guide"}, sources) == sources[0]
    reading = {"reference": "drawing", "status": "inspected", "reading": "Supply comes from V-2200."}
    plan = {"related_equipment": {"tag": "V-2200", "asset": "drawing", "quote": reading["reading"]}}
    assert agent.related_tag(plan, [], {"P-5010"}, visuals={"drawing": reading}) == "V-2200"
    assert agent.related_tag(plan, [], {"P-5010"}, visuals={"drawing": {**reading, "status": "inspection_unavailable"}}) is None


def test_closing_research_cancels_inflight_work(monkeypatch):
    async def check():
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def route(*args):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        monkeypatch.setattr(agent, "route_documents", route)
        investigation = agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "P-5010 pressure"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )
        kind, entry = await anext(investigation)
        assert kind == "activity" and entry["state"] == "running"
        await asyncio.wait_for(started.wait(), 1)
        await investigation.aclose()
        assert cancelled.is_set()

    asyncio.run(check())


@pytest.mark.parametrize("timed_out", [False, True])
def test_history_survives_incomplete_draft(admin_client, monkeypatch, timed_out):
    from app.providers import ProviderError
    provider_config(admin_client)
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([], {}, "semantic")))
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"complete": True, "knowledge_needed": False}))
    if timed_out:
        monkeypatch.setattr("app.main.AGENT_RESPONSE_TIMEOUT_SECONDS", 0.75)

    async def fail(provider, messages):
        yield "Unfinished draft"
        if timed_out:
            await asyncio.Event().wait()
        raise ProviderError("Model unavailable")

    monkeypatch.setattr("app.main.stream", fail)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={"message": "سلام", "mode": "agent"})
    assert "event: error" in response.text
    assert response.text.index("event: token") < response.text.index("event: error")
    saved = admin_client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert saved["content"] == "Unfinished draft"
    assert saved["attributes"]["status"] == "error"
    assert len(saved["attributes"]["research"]) >= 3
    assert saved["attributes"]["research"][-1]["state"] == ("limited" if timed_out else "error")
    assert all(entry["state"] != "running" for entry in saved["attributes"]["research"])


def test_agent_asset_search_does_not_repeat_identical_scoped_queries(monkeypatch):
    from app.modules.asset_actions import AssetSession

    search = {"tool": "search_assets", "arguments": {"query": "Seal flush", "kind": "figure"}}
    reordered = {**search, "arguments": {**search["arguments"], "query": "flush seal"}}
    finish = {"tool": "finish", "arguments": {}}
    plan = AsyncMock(side_effect=[json.dumps(step) for step in (search, finish, reordered, finish)])
    monkeypatch.setattr("app.modules.asset_actions.complete", plan)
    lookup = []

    def search_assets(self, args):
        lookup.append(args["query"])
        return {"results": [], "complete": True, "total_matches": 0, "complete_kinds": ["figure"]}

    monkeypatch.setattr(AssetSession, "search", search_assets)
    doc = SimpleNamespace(id="manual", attributes={})

    async def check():
        memory = {}
        for _ in range(2):
            await asset_actions(
                None, None, CFG, PROVIDER, [{"role": "user", "content": "Find the flush connection."}],
                [], [doc], {"assets_required": True},
                research_question="Locate the connection", memory=memory,
            )

    asyncio.run(check())
    assert lookup == ["Seal flush"]
    prompt = json.loads(plan.await_args_list[2].args[1][1]["content"])
    assert prompt["previous_searches"][0]["total_matches"] == 0


def test_agent_caps_final_evidence_across_rounds_and_keeps_citation_numbers(monkeypatch):
    doc = SimpleNamespace(id="manual", attributes={})
    first = {"chunk_id": "a", "source_document_id": "original", "page": 1, "text": "First result"}
    duplicate = {**first, "chunk_id": "b", "text": "First   result"}
    last = {**first, "chunk_id": "c", "page": 2, "text": "Direct result"}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([doc], {}, "semantic-v5")))
    monkeypatch.setattr(agent, "search_chunks", AsyncMock(side_effect=[
        ([item], "agent") for item in (first, duplicate, last)
    ]))
    monkeypatch.setattr(agent, "assess", AsyncMock(side_effect=[
        {"query": "new terms", "search_assets": False},
        {"query": "specific identifier", "search_assets": False},
        {"complete": True, "answer_sources": [2, 99, 2]},
    ]))

    async def check():
        return [item async for item in agent.research(
            None, None, {**CFG, "top_k": 1}, PROVIDER, [{"role": "user", "content": "Find the conditions."}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[],
            previous_assets=[],
        )]

    events = asyncio.run(check())
    chunks = [entry for kind, entry in events
              if kind == "activity" and entry["kind"] == "chunks" and entry["state"] == "complete"]
    assert chunks[1]["sources"] == []
    outcome = events[-1][1]
    assert outcome["complete"]
    assert [(s["number"], s["chunk_id"]) for s in outcome["sources"]] == [(2, "c")]
    assert chunks[-1]["sources"][0]["number"] == 2


def test_agent_follows_a_named_document_reference(admin_client, monkeypatch):
    kb = library(admin_client)
    quote = "For the capacity of P-5010, refer to Seal Capacity Guide."
    with DB() as db:
        original = document(db, kb, text=quote)
        target = document(db, kb, title="Seal Capacity Guide", filename="capacity.txt", text="P-5010 seal reservoir capacity is 40 L.")
        user = db.scalar(select(User).where(User.role == "admin"))
        monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([original], decision(sites=["S1"]), "semantic")))
        monkeypatch.setattr(agent, "assess", AsyncMock(side_effect=[
            {"complete": False, "query": "P-5010 capacity", "search_assets": False,
             "related_document": {"name": target.title, "source": 1, "quote": quote}},
            {"complete": True},
        ]))
        monkeypatch.setattr("app.retrieval.complete", AsyncMock(return_value='{"indexes":[0]}'))

        async def run():
            return [item async for item in agent.research(
                db, user, CFG, PROVIDER, [{"role": "user", "content": "P-5010 seal reservoir capacity"}],
                knowledge=True, kb_ids=[kb], context_id=None, attached=[], attachment_sources=[], previous_assets=[],
            )]

        outcome = asyncio.run(run())[-1][1]
        assert outcome["complete"] is True
        assert [s["document_id"] for s in outcome["sources"]] == [original.id, target.id]


def test_asset_dependency_is_resolved_before_accepting_complete(monkeypatch):
    doc = SimpleNamespace(id="manual", attributes={})
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([doc], {}, "semantic")))
    monkeypatch.setattr(agent, "search_chunks", AsyncMock(return_value=([
        {"chunk_id": "c", "text": "See the reservoir capacity table."},
    ], "agent")))
    monkeypatch.setattr(agent, "assess", AsyncMock(side_effect=[
        {"complete": True, "assets_needed": True, "missing": "reservoir capacity"},
        {"complete": True, "assets_needed": False},
    ]))
    action = AsyncMock(return_value={"status": "completed", "items": [
        {"kind": "value", "reference": "table", "value": "40 L"},
    ]})
    monkeypatch.setattr(agent, "asset_actions", action)

    async def run():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "Reservoir capacity?"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    outcome = asyncio.run(run())[-1][1]
    assert action.await_count == 1 and outcome["complete"] is True
    assert outcome["assets"][0]["value"] == "40 L"


def test_agent_can_start_with_visual_evidence_when_routing_identifies_the_need(monkeypatch):
    doc = SimpleNamespace(id="manual", attributes={})
    monkeypatch.setattr(agent, "route_documents", AsyncMock(
        return_value=([doc], {"assets_required": False, "_initial_evidence": "assets"}, "semantic-v5")
    ))
    text_search = AsyncMock()
    monkeypatch.setattr(agent, "search_chunks", text_search)
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"complete": True}))
    monkeypatch.setattr(agent, "asset_actions", AsyncMock(return_value={
        "status": "completed", "items": [{"kind": "figure", "reference": "drawing"}],
        "visual_evidence": [{"reference": "drawing", "reading": "Verified label"}],
    }))

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": "What does this drawing show?"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[],
            previous_assets=[],
        )]

    assert asyncio.run(check())[-1][1]["complete"]
    text_search.assert_not_awaited()


def test_interlock_questions_start_with_diagrams_and_search_prose_for_missing_evidence(monkeypatch):
    doc = SimpleNamespace(id="manual", attributes={})
    query = "interlock I-1001 trip for B-1001 and B-1002"
    scope = {"_initial_evidence": "assets", "_trace_connections": True,
             "_retrieval_query": query, "equipment": ["I-1001", "B-1001", "B-1002"]}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(
        return_value=([doc], scope, "semantic-v5"),
    ))
    text_search = AsyncMock(return_value=([], "agent"))
    monkeypatch.setattr(agent, "search_chunks", text_search)
    review = AsyncMock(return_value={
        "complete": False, "continue_search": False, "query": "B-1001 B-1002 induced draft fan",
    })
    monkeypatch.setattr(agent, "assess", review)
    action = AsyncMock(return_value={
        "status": "completed", "items": [{"kind": "figure", "reference": "F:00001"}],
        "visual_evidence": [{"reference": "F:00001", "reading": "Observed connections"}],
    })
    monkeypatch.setattr(agent, "asset_actions", action)

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER, [{"role": "user", "content": query}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    result = asyncio.run(check())[-1][1]
    assert result["complete"] is False
    assert "diagram_paths" not in result
    action.assert_awaited_once()
    assert action.await_args.args[7]["_logic_diagram"]
    assert text_search.await_args.kwargs["query"] == "B-1001 B-1002 induced draft fan"
    text_search.assert_awaited_once()


def test_diagram_dependencies_are_validated_and_streamed_in_the_answer(admin_client, monkeypatch):
    origin = {
        "reference": "origin", "title": "Controller", "page": 7, "status": "inspected",
        "original_document": "manual",
        "diagram": {"outputs": {"S3000_M4": "Fan trip enable"}, "inputs": {}, "paths": []},
    }
    source = {"figure_metadata": {
        "visible_tags": ["S3000_M4", "LOCAL_OK", "X_STOP", "Y_PERM"],
        "visible_text": "Fan trip enable\nLocal inhibit clear\nSTOP F-3001\nF-3002 PERMISSIVE",
    }}
    graph = diagram_observation(json.dumps({
        "inputs": [
            {"signal": "S3000_M4", "label": "Fan trip enable"},
            {"signal": "LOCAL_OK", "label": "Local inhibit clear"},
        ],
        "outputs": [
            {"signal": "X_STOP", "label": "STOP F-3001"},
            {"signal": "Y_PERM", "label": "STOP F-3002"},
        ],
        "paths": {"X_STOP": ["S3000_M4", "LOCAL_OK"], "Y_PERM": ["S3000_M4"]},
        "logic": [
            {"signal": "X_STOP", "expression": ["&", "S3000_M4", ["NOT", "LOCAL_OK"]]},
            {"signal": "Y_PERM", "expression": ["&", "S3000_M4", "MISSING_TERMINAL"]},
        ],
    }), source)
    stop = {"reference": "destination", "title": "Fan control", "page": 12,
            "status": "inspected", "original_document": "manual", "diagram": graph}
    scope = {"equipment": ["S-3000", "F-3001", "F-3002"]}
    assert agent.diagram_output_paths(scope, {"a": origin, "b": {**stop, "original_document": "foreign"}}) == []
    paths = agent.diagram_output_paths(scope, {"a": origin, "b": stop})
    assert len(paths) == 2
    assert paths[0]["equipment"] == ["F-3001"]
    assert paths[0]["other_inputs"] == ["Local inhibit clear"]
    assert paths[1]["output_signal"] == "Y_PERM"
    assert paths[1]["output_label"] == "" and paths[1]["equipment"] == []
    assert agent.diagram_identity_query(scope, paths) == "equipment designation Fan control S-3000 F-3001 F-3002"
    unlabeled_equipment = {**paths[0], "output_label": "STOP EXHAUST FAN", "equipment": []}
    intermediate = {
        "origin": "Input logic", "origin_page": 5, "destination": "Controller", "destination_page": 7,
        "output_label": "Auxiliary shutdown", "equipment": [],
    }
    assert agent.diagram_identity_query(scope, [intermediate, unlabeled_equipment]) == (
        "equipment designation Fan control EXHAUST FAN S-3000 F-3001 F-3002"
    )
    assert graph["logic"] == {"X_STOP": "&(S3000_M4, NOT(LOCAL_OK))"}
    assert graph["outputs"]["Y_PERM"] == ""
    relay = {
        "reference": "relay", "title": "Remote relay", "page": 10, "status": "inspected",
        "original_document": "manual",
        "diagram": {"inputs": {"S3000_M4": "Fan trip enable"}, "outputs": {"REMOTE_RELAY": "Relay"},
                    "paths": [("S3000_M4", "REMOTE_RELAY")]},
    }
    remote_stop = {**stop, "diagram": {
        "inputs": {"REMOTE_RELAY": "Relay"}, "outputs": {"X_STOP": "STOP F-3001"},
        "paths": [("REMOTE_RELAY", "X_STOP")],
    }}
    linked = agent.diagram_output_paths(scope, {"a": origin, "b": relay, "c": remote_stop})
    assert [hop["page"] for hop in linked[0]["sheets"]] == [10, 12]
    result = {
        "scope": scope, "diagram_paths": paths, "evidence": agent.asset_context([], {}),
        "sources": [], "limitations": [], "complete": False, "assets": [],
        "routing_mode": "semantic-v5",
    }
    async def research(*args, **kwargs):
        yield "result", result

    async def draft(provider, messages):
        prompt = messages[0]["content"]
        assert "cross_page_dependencies" in prompt
        assert "STOP F-3001" in prompt and "STOP F-3002" not in prompt
        yield "The first output is supported."
        yield " The second output still needs evidence."

    provider_config(admin_client)
    monkeypatch.setattr("app.main.agent_research", research)
    monkeypatch.setattr("app.main.stream", draft)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={
        "message": "What stops both fans?", "mode": "agent",
    })
    events = [line[7:] for line in response.text.splitlines() if line.startswith("event: ")]
    assert events[-4:] == ["token", "token", "activity", "done"]
    saved = admin_client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert saved["content"] == "The first output is supported. The second output still needs evidence."


def test_repeated_diagram_readings_keep_paths_but_drop_conflicting_gate_logic():
    graph = {
        "inputs": {"INPUT_A": "First input", "INPUT_B": "Second input"},
        "outputs": {"COMMAND": "Stop command", "INDICATOR": "Status light"},
        "paths": [("INPUT_A", "COMMAND"), ("INPUT_B", "COMMAND"), ("INPUT_A", "INDICATOR")],
        "logic": {"COMMAND": "&(INPUT_A, INPUT_B)", "INDICATOR": "INPUT_A"},
    }
    previous = {"diagram": graph}
    newer = {"diagram": {**graph, "logic": {**graph["logic"], "COMMAND": ">=1(INPUT_A, INPUT_B)"}}}
    merged = agent.merge_diagram_observations(previous, newer)
    assert merged["diagram"]["paths"] == graph["paths"]
    assert merged["diagram"]["logic"] == {"INDICATOR": "INPUT_A"}
    assert merged["diagram"]["uncertain_logic"] == ["COMMAND"]
    assert "First input) → COMMAND" in merged["reading"]
    assert agent.merge_diagram_observations(merged, previous) == merged


@pytest.mark.parametrize("text_suffices", [True, False])
def test_agent_checks_prose_first_for_location_requests(monkeypatch, text_suffices):
    doc = SimpleNamespace(id="bundle", attributes={})
    scope = {"source_location_only": True, "assets_required": True, "_initial_evidence": "assets"}
    direct = {
        "chunk_id": "direct", "document_id": doc.id, "source_document_id": "manual",
        "title": "Equipment document bundle", "source_title": "Switch instructions",
        "page": 5, "site": "S1", "text": "Transient vibration during startup.",
    }
    duplicate = {**direct, "chunk_id": "duplicate", "source_document_id": "second-copy"}
    monkeypatch.setattr(agent, "route_documents", AsyncMock(return_value=([doc], scope, "semantic-v5")))
    search = AsyncMock(return_value=([direct, duplicate] if text_suffices else [], "agent"))
    monkeypatch.setattr(agent, "search_chunks", search)
    reviews = (
        [{"complete": True, "search_assets": True, "answer_sources": [1]}] if text_suffices else
        [{"search_assets": True, "assets_needed": True},
         {"complete": True, "answer_assets": ["startup", "unverified"]}]
    )
    monkeypatch.setattr(agent, "assess", AsyncMock(side_effect=reviews))

    async def inspect(*args, **kwargs):
        search.assert_awaited_once()
        return {"status": "completed", "items": [
            {"kind": "table", "reference": "startup", "source": "Startup checklist",
             "page": 2, "rows": [["900 g"]]},
        ]}

    assets = AsyncMock(side_effect=inspect)
    monkeypatch.setattr(agent, "asset_actions", assets)

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER,
            [{"role": "user", "content": "Where is startup vibration discussed? Name any matching table."}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    outcome = asyncio.run(check())[-1][1]
    assert outcome["complete"] and outcome["assets"] == []
    if text_suffices:
        assets.assert_not_awaited()
        assert [s["number"] for s in outcome["sources"]] == [1]
        messages = agent.answer_messages(CFG, [], outcome)
        assert "original source: Switch instructions | page 5" in messages[0]["content"]
        assert "Equipment document bundle" not in messages[0]["content"]
    else:
        assets.assert_awaited_once()
        messages = agent.answer_messages(CFG, [], outcome)
        assert outcome["location_assets"] == [
            {"kind": "table", "title": None, "source": "Startup checklist", "page": 2}
        ]
        assert "900 g" not in messages[0]["content"]


def test_interrupted_visual_research_reports_unverified_evidence():
    result = {
        "complete": False, "sources": [], "limitations": ["visual inspection"],
        "evidence": agent.asset_context([], {}),
    }
    assert "نتوانستم" in agent.incomplete_visual_reply(result)
    assert agent.incomplete_visual_reply({**result, "sources": [{"number": 1}]}) is None


def test_named_datasheet_alone_does_not_establish_operating_pressure(monkeypatch):
    doc = SimpleNamespace(id="datasheet", attributes={
        "catalog_entry": {"figure_catalog_version": "5"},
    })
    scope = {
        "_topic_asset_documents": [doc.id],
        "_retrieval_query": "nitrogen storage tank operating pressure",
    }
    monkeypatch.setattr(agent, "route_documents", AsyncMock(
        return_value=([doc], scope, "semantic-v5")
    ))
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={
        "complete": True, "continue_search": False,
    }))
    inspection = AsyncMock(return_value={
        "status": "completed",
        "items": [{"kind": "figure", "reference": "datasheet", "page": 2}],
        "visual_evidence": [{"reference": "datasheet", "reading": "Design pressure: 18 bar"}],
    })
    monkeypatch.setattr(agent, "asset_actions", inspection)

    async def check():
        return [item async for item in agent.research(
            None, None, CFG, PROVIDER,
            [{"role": "user", "content": "What should the nitrogen storage tank operating pressure be?"}],
            knowledge=True, kb_ids=None, context_id=None, attached=[], attachment_sources=[], previous_assets=[],
        )]

    outcome = asyncio.run(check())[-1][1]
    assert inspection.await_args.args[6] == [doc]
    assert outcome["complete"] is False
    assert outcome["assets"][0]["page"] == 2
    reply = agent.incomplete_visual_reply(outcome)
    assert "تأیید نشد" in reply
    assert "18" not in reply
