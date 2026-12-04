import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app import agent, providers, retrieval
from app.db import Chunk, DB, Job, User
from app.research_trace import cited_originals, previous_source_context
from tests.retrieval_scenario import search_scoped_passages
from tests.test_agent_workflow import make_turn
from tests.test_application import create_kb, provider_config, upload
from tests.test_native_agent import mock_provider
from tests.test_v5_native import CFG, decision, document, model


@pytest.mark.parametrize(("site", "topic", "precondition"), [
    ("S1", "sample custody handover", "The receiving laboratory must acknowledge the seal."),
    ("S2", "instrument calibration certificate", "Confirm the reference certificate is in date."),
])
def test_followup_recalls_original_and_neighbors_with_current_grants(
        admin_client, monkeypatch, site, topic, precondition):
    kb = create_kb(admin_client)
    hidden_kb = create_kb(admin_client, name="Unselected library")
    with DB() as db:
        user = db.scalar(select(User))
        target = document(db, kb, precondition, category="general", equipment=[], site=site, source="manual")
        db.add(Chunk(document_id=target.id, source_document_id="manual", ordinal=1, page=2,
                     text=topic, search_text=topic))
        db.add(Chunk(document_id=target.id, source_document_id="other", ordinal=2,
                     text="Private chapter", search_text="private"))
        wrong_site = document(db, kb, topic, equipment=[], site="S2" if site == "S1" else "S1")
        hidden = document(db, hidden_kb, topic, equipment=[], site=site)
        distractor = document(db, kb, topic, equipment=[], site=site)
        db.commit()
        answer = SimpleNamespace(role="assistant", content="See the original [1] [2] [3].", attributes={
            "sources": [{"number": i, "document_id": d.id, "source_document_id": "manual"}
                        for i, d in enumerate([target, wrong_site, hidden, distractor], 1)]})
        cfg = {**CFG, "hybrid": True, "_previous_citations": cited_originals(answer)}
        model(monkeypatch, decision(scope="category", context_action="clear", sites=[site], equipment=[],
                                    reuse_cited_source=True, library_search="open", retrieval_query=topic,
                                    document_task="procedure"))
        async def verify(provider, messages, **options):
            batch = json.loads(messages[-1]["content"])["chunks"]
            return json.dumps({"relevant_indexes": [row["index"] for row in batch if row["text"] == topic]})
        monkeypatch.setattr(retrieval, "complete", verify)
        found, scope, _, _ = asyncio.run(search_scoped_passages(db, user, cfg, [
            {"role": "user", "content": f"Find the {topic} procedure at {site}."},
            {"role": "assistant", "content": answer.content},
            {"role": "user", "content": f"At {site}, what does {topic} require?"},
        ], [kb]))
        assert scope["_cited_originals"] == {target.id: ["manual"]}
        assert {s["document_id"] for s in found} <= {target.id, distractor.id}
        assert {s["text"] for s in found if s["document_id"] == target.id} == {topic, precondition}
        assert any(s["score_kind"] == "adjacent_passage" and s["text"] == precondition for s in found)


def test_incomplete_review_searches_across_folders_even_when_model_stops(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    with DB() as db:
        user = db.scalar(select(User))
        initial = document(db, kb, "The shift report is stored here.", category="general", equipment=[])
        target = document(db, kb, "Custody transfer requires an incoming signature.", category="quality",
                          title="Appendix IX", equipment=[])
        turn = make_turn(db, user, knowledge=True)
        turn.kb_ids, turn.routed = [kb], True
        turn.docs = turn.search_docs = [initial]
        turn.scope = turn.search_scope = decision(scope="category", sites=["S1"], equipment=[],
            _library_search=True, _retrieval_query="custody transfer", categories=["general"])
        turn.sources = [{"number": 1, "document_id": initial.id, "text": "Shift report"}]
        turn.question = "Who signs on receipt?"
        turn.conversation = [{"role": "user", "content": turn.question}]
        async def verify(provider, messages, **options):
            chunks = json.loads(messages[-1]["content"])["chunks"]
            return json.dumps({"relevant_indexes": [c["index"] for c in chunks if "signature" in c["text"]]})
        monkeypatch.setattr(retrieval, "complete", verify)
        evidence, remaining = asyncio.run(turn.recover_gap(
            {"complete": False, "continue_search": False, "query": "custody signature"}, 4))
        assert remaining == 2 and "incoming signature" in evidence[0]["passages"]
        assert turn.sources[-1]["document_id"] == target.id


@pytest.mark.parametrize("qualifier", ["Only signed samples qualify.", "Unsupported precondition.", ""])
def test_procedure_completion_requires_grounded_qualifications(monkeypatch, qualifier):
    source = {"number": 4, "title": "Handover", "site": "S2", "page": 8,
              "text": "At receipt, log the seal. Only signed samples qualify."}
    checks = {k: [{"source": 4, "quote": quote}] for k, quote in [
        ("applicability", "At receipt"), ("prerequisites", qualifier), ("requested_actions", "log the seal")]}
    monkeypatch.setattr(agent, "complete", AsyncMock(return_value=json.dumps({
        "complete": True, "procedure_check": checks,
    })))
    result = asyncio.run(agent.assess({}, [], {"_document_task": "procedure"}, [source], [], {}))
    assert result["complete"] == (qualifier == "Only signed samples qualify.")
    assert result["answer_sources"] == [4]


def test_embedding_operation_isolated_across_concurrent_import_and_chat(monkeypatch, caplog):
    payloads = []
    def respond(request):
        inputs = json.loads(request.content)["input"]
        payloads.extend(inputs)
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [1.0]} for i in range(len(inputs))]})
    mock_provider(monkeypatch, respond)
    provider = {"base_url": "http://provider.invalid", "model": "fixture"}
    async def chat():
        with providers.track_embeddings("chat", "turn-1") as usage:
            await asyncio.sleep(0)
            await providers.embed(provider, ["user query"])
            with pytest.raises(providers.ProviderError):
                await providers.embed(provider, ["never sent"], purpose="document")
        return usage
    async def importing():
        with providers.track_embeddings("import", "job-1") as usage:
            await asyncio.sleep(0)
            await providers.embed(provider, ["imported passage", "second passage"], purpose="document")
        return usage
    async def concurrent():
        return await asyncio.gather(chat(), importing())
    chat_counts, job_counts = asyncio.run(concurrent())
    assert chat_counts == {"query_inputs": 1, "document_inputs": 0, "blocked_document_inputs": 1}
    assert job_counts == {"query_inputs": 0, "document_inputs": 2, "blocked_document_inputs": 0}
    assert sorted(payloads) == ["imported passage", "second passage", "user query"]
    assert "turn-1" in caplog.text and "never sent" not in caplog.text


def test_import_job_persists_zero_when_no_embeddings_are_requested(admin_client):
    ident = upload(admin_client, create_kb(admin_client), text="Sample custody instructions.")
    with DB() as db:
        job = db.scalar(select(Job).where(Job.document_id == ident))
        assert job.status == "complete"
        assert job.embedding_usage == {"query_inputs": 0, "document_inputs": 0, "blocked_document_inputs": 0}


def test_document_embedding_retries_after_provider_rate_limit(monkeypatch):
    replies = iter([
        httpx.Response(429, headers={"x-ratelimit-reset-requests": "29s"},
                       json={"error": {"code": "rate_limit_exceeded"}}),
        httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]}),
    ])
    mock_provider(monkeypatch, lambda request: next(replies))
    wait = AsyncMock()
    monkeypatch.setattr(providers.asyncio, "sleep", wait)
    provider = {"base_url": "http://provider.invalid", "model": "fixture"}

    async def import_passage():
        with providers.track_embeddings("import", "job-1"):
            return await providers.embed(provider, ["archive opening hours"], purpose="document")

    assert asyncio.run(import_passage()) == [[1.0]]
    wait.assert_awaited_once_with(29)


def test_response_log_persists_provider_counts_without_embedding_text(admin_client, monkeypatch):
    provider_config(admin_client)
    conversation = admin_client.post("/api/conversations", json={}).json()["id"]
    mock_provider(monkeypatch, lambda req: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]}))
    async def research(db, user, cfg, provider, conversation, **kwargs):
        await providers.embed(provider, ["query used internally"])
        yield "result", {"reply": "Checked.", "sources": [], "assets": [], "scope": {},
                         "routing_mode": "disabled", "limitations": []}
    monkeypatch.setattr("app.main.native_agent_research", research)
    response = admin_client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Check the handover record."})
    assert "event: done" in response.text
    attributes = admin_client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["attributes"]
    assert attributes["embedding_usage"] == {"query_inputs": 1, "document_inputs": 0, "blocked_document_inputs": 0}
    assert "query used internally" not in json.dumps(attributes)


def test_reference_drawing_must_match_grounded_identifier_and_be_inspected(monkeypatch):
    turn = make_turn(None, None, knowledge=True)
    turn.search_scope = {"_drawing_title": "wiring schedule"}
    turn.tool_names.update({"search_assets", "inspect_figure"})
    turn.sources = [{"number": 2, "text": "Refer to schedule DR-812."}]
    review = {"related_document": {"name": "DR-812", "quote": "schedule DR-812", "source": 2}}
    tools = AsyncMock(side_effect=[{"results": [
        {"reference": "F:8", "caption": "Similar schedule"}, {"reference": "F:2", "title": "DR-812"}]},
        {"reading": "Drawing number DR-812"}])
    monkeypatch.setattr(turn, "use_asset", tools)
    evidence, remaining = asyncio.run(turn.recover_gap(review, 2))
    assert tools.await_args.args == ("inspect_figure", {"figure_id": "F:2"})
    assert len(evidence) == 2 and remaining == 0


def test_limited_reply_cannot_replace_last_verified_document():
    def reply(ident, complete):
        return SimpleNamespace(role="assistant", content="See [2].", attributes={
            "research_complete": complete, "scope": {"scope": "general"},
            "sources": [{"number": 2, "document_id": ident}],
        })
    context = previous_source_context([reply("manual", True), reply("irrelevant", False)])
    assert context == {"_previous_citations": {"manual": [""]}, "_previous_document_question": True}


def test_document_continuation_cannot_open_another_site_or_original(admin_client, monkeypatch):
    kb = create_kb(admin_client)
    with DB() as db:
        user = db.scalar(select(User))
        handbook = document(db, kb, "Archive receipt.", equipment=[], source="handover",
                            attributes={"catalog_entry": {"document_ids": ["handover", "other"]}})
        document(db, kb, "Another site", site="S2", equipment=[])
        cfg = {**CFG, "_previous_citations": {handbook.id: ["handover"]}, "_previous_document_question": True}
        for site in ("S1", "S2"):
            model(monkeypatch, decision(scope="equipment", followup=True, context_action="retain",
                equipment=["XX-9876"], sites=[site], library_search="open", document_task="procedure",
                retrieval_query="document control procedure", cited_document_question=True))
            docs, scope, _ = asyncio.run(retrieval.route_documents(db, user, cfg, [
                {"role": "user", "content": "What does the handover handbook say?"},
                {"role": "assistant", "content": "It covers records [1]."},
                {"role": "user", "content": f"What does it require at {site}?"},
            ], [kb]))
            assert scope["source_content_only"] and scope["sites"] == [site]
            assert [d.id for d in docs] == ([handbook.id] if site == "S1" else [])
            if docs:
                assert scope["_source_documents"] == {handbook.id: ["handover"]}


def test_truncated_procedure_review_is_repaired_before_completion(monkeypatch):
    source = {"number": 1, "title": "Handover", "site": "S1", "page": 2, "text": "Signed receipts only."}
    checks = {k: [{"source": 1, "quote": "Signed receipts only."}] for k in agent.PROCEDURE_FIELDS}
    model_call = AsyncMock(side_effect=['{"procedure_check":', json.dumps({"procedure_check": checks, "complete": True})])
    monkeypatch.setattr(agent, "complete", model_call)
    reviewed = asyncio.run(agent.assess({}, [], {"_document_task": "procedure"}, [source], [], {}))
    assert reviewed["complete"] and reviewed["answer_sources"] == [1] and model_call.await_count == 2
