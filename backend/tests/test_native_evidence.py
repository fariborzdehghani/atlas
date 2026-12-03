"""Native evidence gating, authorization, and continuation checks."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app import agent, native_agent, retrieval
from app.db import Chunk, DB, User
from tests.test_agent_workflow import make_turn
from tests.test_application import create_kb, provider_config
from tests.test_native_agent import tool_call
from tests.test_v5_native import CFG, document


def test_general_questions_are_classified_before_model_tools(monkeypatch):
    turn = make_turn(None, None, knowledge=True)
    turn.question = "What is a centrifugal pump?"
    turn.conversation = [{"role": "user", "content": turn.question}]
    classify = AsyncMock(return_value='{"knowledge_needed":false,"intent":"general"}')
    model = AsyncMock()
    route = AsyncMock()
    monkeypatch.setattr(native_agent, "complete", classify)
    monkeypatch.setattr(native_agent, "complete_with_tools", model)
    monkeypatch.setattr(native_agent, "route_documents", route)
    assert not asyncio.run(turn.run())["sources"]
    classify.assert_awaited_once()
    model.assert_not_awaited()
    route.assert_not_awaited()

    turn.question = "Hello!"
    asyncio.run(turn.run())
    classify.assert_awaited_once()


@pytest.mark.parametrize("applicability", ["company-wide", "unknown"])
def test_company_procedure_title_triggers_native_search(admin_client, monkeypatch, applicability):
    kb = create_kb(admin_client)
    other_kb = create_kb(admin_client, name="Other library")
    classify = AsyncMock(return_value='{"knowledge_needed":false,"intent":"general"}')
    monkeypatch.setattr(native_agent, "complete", classify)
    monkeypatch.setattr(native_agent, "complete_with_tools", AsyncMock(return_value={"content": "Draft"}))
    monkeypatch.setattr(agent, "assess", AsyncMock(return_value={"complete": True}))
    with DB() as db:
        doc = document(db, kb, title="ADP-WI-11 دستورالعمل جامعه پذیری کارکنان جدیدالاستخدام.docx",
                       domain="nontechnical", site="", equipment=[], applicability=applicability)
        db.commit()
        turn = make_turn(db, db.scalar(select(User)), knowledge=True)
        turn.question = "در مورد جامعه‌پذیری کارکنان چی می‌دونی؟"
        turn.conversation = [{"role": "user", "content": turn.question}]
        scope = {"_preferred_company_documents": [doc.id]}
        passage = {"document_id": doc.id, "chunk_id": "onboarding", "title": doc.title,
                   "page": None, "site": "", "text": "معارفه کارکنان جدید در نخستین روز کاری."}
        route = AsyncMock(return_value=([doc], scope, "semantic-v5"))
        search = AsyncMock(return_value=([passage], "semantic-v5"))
        monkeypatch.setattr(native_agent, "route_documents", route)
        monkeypatch.setattr(native_agent, "search_chunks", search)

        turn.kb_ids = [other_kb]
        assert not asyncio.run(turn.run())["sources"]
        classify.assert_awaited_once()
        route.assert_not_awaited()

        turn.kb_ids = [kb]
        result = asyncio.run(turn.run())
        assert [source["chunk_id"] for source in result["sources"]] == ["onboarding"]
        route.assert_awaited_once()
        search.assert_awaited_once()
        classify.assert_awaited_once()


def test_native_troubleshooting_starts_with_scoped_table_search(monkeypatch):
    cfg = {**CFG, "modules": {"router": True, "tables": True, "figures": False}}
    turn = make_turn(None, None, knowledge=True, cfg=cfg)
    turn.question = "Why is the B-1002 fan flow volume insufficient?"
    turn.conversation = [{"role": "user", "content": turn.question}]
    query = "fan flow volume insufficient"
    scope = {"_initial_evidence": "troubleshooting_table", "_retrieval_query": query}
    route = AsyncMock(return_value=([], scope, "semantic-v5"))
    monkeypatch.setattr(native_agent, "route_documents", route)
    assets = AsyncMock(return_value={"results": [{"reference": "T:00001"}]})
    research = AsyncMock()
    monkeypatch.setattr(turn, "use_asset", assets)
    monkeypatch.setattr(turn, "research_tools", research)

    asyncio.run(turn.run())

    route.assert_awaited_once()
    assets.assert_awaited_once_with("search_assets", {"query": query, "kind": "table", "limit": 6})
    messages, remaining = research.await_args.args
    assert remaining == native_agent.MAX_TOOL_CALLS - 1
    lookup = json.loads(messages[-1]["content"])
    assert lookup["initial_table_candidates"]["results"] == [{"reference": "T:00001"}]


def test_native_figure_lookup_uses_verified_original_source_and_page():
    from unittest.mock import Mock

    turn = make_turn(None, None, knowledge=True)
    turn.search_scope = {"assets_required": True}
    turn.sources = [{"number": 1, "document_id": "routing-bundle", "source_document_id": "original", "page": 6}]
    search = Mock(return_value={"results": [{"kind": "figure", "reference": "F:00007", "source_page": 7}]})
    turn.session = SimpleNamespace(search=search, previous=[])
    result = asyncio.run(turn.asset_result("search_assets", {"kind": "figure", "source": 1, "limit": 4}))
    search.assert_called_once_with({"kind": "figure", "query": "", "limit": 4,
                                    "document_id": "original", "near_page": 6})
    assert result["results"][0]["source_page"] == 7
    assert turn.source_figure_candidate == (turn.session, "F:00007")
    with pytest.raises(native_agent.UnverifiedAssetReference):
        asyncio.run(turn.asset_result("search_assets", {"kind": "figure", "source": 2}))
    search.assert_called_once()


def test_incomplete_drawing_lookup_leads_with_the_verified_index_and_inspected_view():
    from unittest.mock import Mock

    turn = make_turn(None, None, knowledge=True)
    turn.search_scope = {"assets_required": True, "equipment": ["P-5010"], "_drawing_title": "foundation plan"}
    index = {"number": 2, "source_document_id": "manual", "page": 8,
             "source_title": "Installation Drawing Index", "text": "ITEM: P - 5010\n**B) FOUNDATION PLAN**"}
    turn.sources = [index]
    cover_image = {"reference": "F:00008", "kind": "figure", "source_page": 8}
    following_image = {"reference": "F:00009", "kind": "figure", "source_page": 9}
    search = Mock(return_value={"results": [cover_image, following_image]})
    turn.session = SimpleNamespace(search=search, previous=[], items=[
        {**cover_image, "page": 8}, {**following_image, "page": 9},
    ])
    turn.sessions = {"scope": turn.session}
    asyncio.run(turn.asset_result("search_assets", {"kind": "figure", "source": 2}))
    assert turn.source_figure_candidate == (turn.session, "F:00009")
    assert "indexed_drawing" not in turn.result()

    turn.visuals = {"F:00009": {"reading": "An extracted view of the foundation."}}
    partial = turn.result()
    assert not partial["complete"]
    assert [asset["reference"] for asset in partial["assets"]] == ["F:00009"]
    reply = agent.incomplete_visual_reply(partial)
    assert "Installation Drawing Index" in reply and "FOUNDATION PLAN" in reply
    assert "[2]" in reply and "[figure:F:00009]" in reply
    assert not native_agent.drawing_index_title(index, "foundation plan", ["P-5011"])
    assert not native_agent.drawing_index_title(index, "wiring diagram", ["P-5010"])


def test_weld_map_index_entry_is_recognized_in_flattened_text():
    passage = {"text": 'ITEM: **D - 1003 - " PROCESS CONDENSATE SEPARATOR "** '
                       '**CONTAIN:** **A) WELD MAP** 1 SHEET **B) WELDING PROCEDURE SPECIFICATIONS (WPS):**'}
    assert native_agent.drawing_index_title(passage, "weld map", ["D-1003"]) == "WELD MAP"
    assert not native_agent.drawing_index_title(passage, "weld map", ["D-1004"])
    assert not native_agent.drawing_index_title(
        {"text": "ITEM: D-1003. Review the weld map in the attachment."}, "weld map", ["D-1003"]
    )


def test_drawing_index_outranks_procedure_passages(admin_client):
    kb = create_kb(admin_client)
    with DB() as db:
        procedure = document(db, kb, text="D-1003 weld map procedure notes", source="procedure")
        index = document(db, kb, text="ITEM: **D - 1003** CONTENTS **A) WELD MAP** 1 SHEET", source="index")
        for chunk in db.scalars(select(Chunk).where(Chunk.document_id.in_([procedure.id, index.id]))):
            chunk.page = 1
        db.commit()
        sources, _ = asyncio.run(retrieval.search_chunks(
            db, {**CFG, "top_k": 1}, "weld map D-1003", [procedure, index],
            {"_drawing_title": "weld map", "equipment": ["D-1003"]},
        ))
        assert [source["document_id"] for source in sources] == [index.id]


def test_native_named_drawing_starts_by_reading_the_index(monkeypatch):
    turn = make_turn(None, None, knowledge=True, cfg=CFG)
    query = "weld map D-1003"
    turn.question = "نقشه جوشکاری D-1003 رو برام پیدا کن"
    turn.conversation = [{"role": "user", "content": turn.question}]
    scope = {"equipment": ["D-1003"], "assets_required": True, "_drawing_title": "weld map",
             "_initial_evidence": "assets", "_retrieval_query": query}
    monkeypatch.setattr(native_agent, "route_documents", AsyncMock(return_value=([], scope, "semantic-v5")))
    read = AsyncMock(return_value={"passages": "ITEM D-1003"})
    research = AsyncMock()
    monkeypatch.setattr(turn, "read_text", read)
    monkeypatch.setattr(turn, "research_tools", research)

    asyncio.run(turn.run())

    read.assert_awaited_once_with("search_knowledge", {"query": query})
    messages, remaining = research.await_args.args
    assert remaining == native_agent.MAX_TOOL_CALLS - 1
    assert json.loads(messages[-1]["content"])["drawing_index_evidence"] == {"passages": "ITEM D-1003"}


def test_native_inspects_adjacent_source_candidate_before_review(monkeypatch):
    turn = make_turn(None, None, knowledge=True)
    turn.session = SimpleNamespace(diagram_sources={})
    model = AsyncMock(side_effect=[
        {"tool_calls": [tool_call("lookup", "search_assets", kind="figure", source=1)]},
        {"content": "Draft"},
    ])
    monkeypatch.setattr(native_agent, "complete_with_tools", model)

    async def execute_calls(*args):
        turn.source_figure_candidate = (turn.session, "F:00007")

    monkeypatch.setattr(turn, "execute_calls", execute_calls)
    inspect = AsyncMock(return_value={"reading": "It shows the vessel and seam locations."})
    monkeypatch.setattr(turn, "execute", inspect)
    review = AsyncMock(return_value={})
    monkeypatch.setattr(turn, "review", review)

    messages = list(turn.conversation)
    asyncio.run(turn.research_tools(messages, 4))

    inspect.assert_awaited_once_with({"name": "inspect_figure", "arguments": '{"figure_id": "F:00007"}'})
    assert json.loads(messages[-1]["content"])["source_figure_reading"] == inspect.return_value
    review.assert_awaited_once()


@pytest.mark.parametrize("scope", [{"blocked_scope": True}, {"equipment_options": ["P-5010 A", "P-5010 B"]}])
def test_blocked_or_ambiguous_scope_never_searches(monkeypatch, scope):
    turn = make_turn(None, None, knowledge=True)
    route = AsyncMock(return_value=([SimpleNamespace(id="doc")], scope, "semantic-v5"))
    search = AsyncMock()
    review = AsyncMock()
    monkeypatch.setattr(native_agent, "route_documents", route)
    monkeypatch.setattr(native_agent, "search_chunks", search)
    monkeypatch.setattr(native_agent, "complete_with_tools", AsyncMock(return_value={"content": "Draft"}))
    monkeypatch.setattr(agent, "assess", review)
    result = asyncio.run(turn.run())
    assert result["scope"] == scope and not result["complete"]
    search.assert_not_awaited()
    review.assert_not_awaited()


@pytest.mark.parametrize("validated", [True, False])
def test_independent_review_reopens_research_and_rejects_unverified_selections(monkeypatch, validated):
    turn = make_turn(None, None, knowledge=True)
    route = AsyncMock(return_value=([], {"_retrieval_query": "working capacity"}, "semantic-v5"))
    monkeypatch.setattr(native_agent, "route_documents", route)
    initial = {"document_id": "doc", "chunk_id": "one", "text": "Capacity depends on the model.", "title": "Manual", "page": 7, "site": "S1"}
    second = {"document_id": "doc", "chunk_id": "two", "text": "The installed variant uses the large tank.", "title": "Manual", "page": 7, "site": "S1"}
    search = AsyncMock(side_effect=[([initial], "agent"), ([second], "agent")])
    monkeypatch.setattr(native_agent, "search_chunks", search)
    answer_sources = [1, 2] if validated else [1, 99]
    review = AsyncMock(side_effect=[
        {"complete": False, "missing": "Which variant?", "query": "installed tank variant"},
        {"complete": True, "answer_sources": answer_sources, "continue_search": False},
    ])
    monkeypatch.setattr(agent, "assess", review)

    async def tools(provider, messages, available):
        if "installed tank variant" in messages[-1]["content"]:
            return {"role": "assistant", "content": None, "tool_calls": [
                tool_call("follow", "search_knowledge", query="installed tank variant"),
            ]}
        return {"role": "assistant", "content": "Private draft"}

    monkeypatch.setattr(native_agent, "complete_with_tools", tools)
    result = asyncio.run(turn.run(ensure_passages=True))
    assert [source["chunk_id"] for source in result["sources"]] == ["one", "two"]
    assert result["complete"] is validated
    assert ("incomplete evidence" in result["limitations"]) is not validated
    assert review.await_count == search.await_count == 2


def test_custom_dispatch_never_enters_native_turn(admin_client, monkeypatch):
    provider_config(admin_client)
    assert admin_client.get("/api/admin/settings").json()["providers"][0]["agent_engine"] == "custom"
    native = AsyncMock(side_effect=AssertionError("Unexpected Native Tool Calling"))
    monkeypatch.setattr(native_agent.NativeTurn, "run", native)

    async def custom(*args, **kwargs):
        yield "result", {"sources": [], "scope": {}, "assets": [], "limitations": [],
                         "evidence": {}, "complete": True, "routing_mode": "disabled"}

    async def answer(*args):
        yield "Custom "
        yield "reply."

    monkeypatch.setattr("app.main.agent_research", custom)
    monkeypatch.setattr("app.main.stream", answer)
    conv = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{conv}/messages",
                                 json={"message": "Hello", "mode": "agent", "knowledge": False})
    assert response.text.count("event: token") == 2 and "event: done" in response.text
    assert admin_client.get(f"/api/conversations/{conv}").json()["messages"][-1]["attributes"]["agent_engine"] == "custom"
    native.assert_not_awaited()


@pytest.mark.parametrize("dense", [True, False])
def test_only_native_continuation_moves_past_candidate_window(admin_client, monkeypatch, dense):
    kb = create_kb(admin_client)
    limits = []
    embedding = {"id": "fixture", "kind": "embedding", "base_url": "http://embed.invalid", "model": "test"}
    collection = retrieval.vector_collection(embedding)
    provider_cfg = {**CFG, "top_k": 1, "candidate_k": 1, "hybrid": not dense}
    monkeypatch.setattr(retrieval, "LEXICAL_CANDIDATE_LIMIT", 1)
    with DB() as db:
        doc = document(db, kb, attributes={"vector_collection": collection})
        extra = Chunk(document_id=doc.id, text="Pump pressure reference.", search_text="pump pressure",
                      ordinal=1, source_document_id="")
        db.add(extra)
        db.commit()
        chunk_ids = [c.id for c in db.query(Chunk).filter_by(document_id=doc.id).order_by(Chunk.ordinal)]
        if dense:
            provider_cfg.update(providers=[embedding], embedding_provider_id="fixture", qdrant_url="http://vectors.invalid")
            monkeypatch.setattr(retrieval, "embed", AsyncMock(return_value=[[1., 0.]]))
            original = httpx.AsyncClient

            def respond(request):
                body = json.loads(request.content)
                limits.append(body["limit"])
                assert body["filter"]["must"] == [{"key": "document_id", "match": {"any": [doc.id]}}]
                points = [{"id": cid, "payload": {"document_id": doc.id}} for cid in chunk_ids[:body["limit"]]]
                return httpx.Response(200, json={"result": {"points": points}})

            monkeypatch.setattr(retrieval.httpx, "AsyncClient", lambda **kw: original(
                transport=httpx.MockTransport(respond), **kw))

        async def checks():
            initial, _ = await retrieval.search_chunks(db, provider_cfg, "pump", [doc], {})
            seen = {initial[0]["chunk_id"]}
            original, _ = await retrieval.search_chunks(db, provider_cfg, "pump", [doc], {}, exclude=seen)
            deeper, _ = await retrieval.search_chunks(db, provider_cfg, "pump", [doc], {},
                                                       exclude=seen, continuation=True)
            assert not original
            assert deeper[0]["document_id"] == doc.id and deeper[0]["chunk_id"] not in seen

        asyncio.run(checks())
    assert limits == ([1, 1, 2] if dense else [])
