import asyncio
import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.native_agent import NativeTurn
from app.providers import TransientProviderError
from app.research_trace import ResearchTrace
from app.db import Chunk, DB, User
from app.retrieval import preferred_text_documents, route_documents
from sqlalchemy import select
from tests.test_application import create_kb, provider_config, upload
from tests.test_v5_native import csv_asset, document


def tool_call(ident, name, **arguments):
    return {"id": ident, "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


def mock_provider(monkeypatch, respond):
    async_client = httpx.AsyncClient
    monkeypatch.setattr("app.providers.httpx.AsyncClient", lambda **kwargs: async_client(
        transport=httpx.MockTransport(respond), **kwargs,
    ))


def completion(content=None, calls=()):
    message = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = list(calls)
        message["reasoning_content"] = "private fixture reasoning"
    return httpx.Response(200, json={"choices": [{
        "message": message, "finish_reason": "tool_calls" if calls else "stop",
    }]})


def test_native_chat_sends_up_to_thirty_distinct_passages_per_search(admin_client, monkeypatch):
    cfg = provider_config(admin_client)
    cfg.update(top_k=15, context_chars=40000)
    cfg["modules"].update(router=False, tables=False, figures=False)
    assert admin_client.put("/api/admin/settings", json=cfg).status_code == 200
    monkeypatch.setattr("app.retrieval.asset_scope", AsyncMock(return_value={}))
    monkeypatch.setattr("app.agent.assess", AsyncMock(side_effect=[
        {"complete": False}, {"complete": False}, {"complete": True, "answer_sources": [31]},
    ]))
    kb = create_kb(admin_client)
    with DB() as db:
        text = "Tender sourcing and vendor participation record. " * 58
        doc = document(db, kb, text=f"Record 0. {text}", title="Contracts and supplier notices")
        db.add_all(Chunk(document_id=doc.id, ordinal=i, text=f"Record {i}. {text}", search_text=text)
                   for i in range(1, 65))
        db.commit()

    batches = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        results = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
        if not results:
            return completion(calls=[tool_call("first", "search_knowledge", query="tender sourcing"),
                                     tool_call("second", "search_knowledge", query="tender vendor participation")])
        batches.extend(re.findall(r"(?m)^Record (\d+)\.", result["passages"]) for result in results)
        assert [len(batch) for batch in batches] == [30, 30]
        assert not set(batches[0]).intersection(batches[1])
        assert all(len(result["passages"]) > 40000 for result in results)
        return completion("Use the vendor participation notices.")

    async def answer(provider, messages):
        prompt = messages[0]["content"]
        assert "[30] retrieved file" in prompt and "[31] retrieved file" not in prompt
        yield "Tender notices are available [1]."

    mock_provider(monkeypatch, respond)
    monkeypatch.setattr("app.main.stream", answer)
    chat_id = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat_id}/messages", json={
        "message": "Find tender vendor participation records in our company.", "kb_ids": [kb],
    })
    assert "event: done" in response.text and "event: error" not in response.text
    message = admin_client.get(f"/api/conversations/{chat_id}").json()["messages"][-1]
    assert len(batches) == 2 and len(message["attributes"]["sources"]) == 30


@pytest.mark.parametrize("question,passage,stage", [
    ("Who reviewed the supplier proposal at our company?", "The audit committee reviewed the supplier proposal.", "enough"),
    ("Where are travel claims submitted in our company?", "Submit travel claims to the finance office.", "planner"),
    ("Which courier collects samples at our company?", "Cedar Courier collects samples on Fridays.", "review"),
    ("When does our company publish the stock report?", "Publish the stock report every Monday.", "final"),
])
def test_native_turn_preserves_evidence_when_model_service_fails(admin_client, monkeypatch, question, passage, stage):
    cfg = provider_config(admin_client)
    cfg["modules"].update(router=False, tables=False, figures=False)
    assert admin_client.put("/api/admin/settings", json=cfg).status_code == 200
    monkeypatch.setattr("app.retrieval.asset_scope", AsyncMock(return_value={}))
    kb = create_kb(admin_client)
    doc = upload(admin_client, kb, text=passage)
    decision = {"complete": stage == "enough", "answer_sources": [1]}
    assess = AsyncMock(return_value=decision)
    if stage == "review":
        assess.side_effect = TransientProviderError("Temporary gateway error")
    monkeypatch.setattr("app.agent.assess", assess)

    planner_calls = 0
    final_calls = 0

    def respond(request):
        nonlocal planner_calls, final_calls
        body = json.loads(request.content)
        if body.get("stream"):
            final_calls += 1
            assert passage in body["messages"][0]["content"]
            if stage == "final":
                return httpx.Response(502)
            delta = json.dumps({"choices": [{"delta": {"content": f"{passage} [1]"}, "finish_reason": "stop"}]})
            return httpx.Response(200, text=f"data: {delta}\n\ndata: [DONE]\n\n")
        planner_calls += 1
        if planner_calls == 1:
            calls = [tool_call("lookup", "search_knowledge", query=question)]
            if stage == "enough":
                calls.append(tool_call("unneeded", "search_knowledge", query="different topic"))
            return completion(calls=calls)
        return httpx.Response(502)

    mock_provider(monkeypatch, respond)
    chat_id = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat_id}/messages", json={
        "message": question, "kb_ids": [kb],
    })
    assert "event: done" in response.text and "event: error" not in response.text
    answer = admin_client.get(f"/api/conversations/{chat_id}").json()["messages"][-1]
    attrs = answer["attributes"]
    assert [s["document_id"] for s in attrs["sources"]] == [doc]
    assert passage in attrs["sources"][0]["content"]
    assert len([step for step in attrs["research"] if step["kind"] == "chunks"]) == 1
    assert planner_calls == (1 if stage in {"enough", "review"} else 3)
    assert assess.await_count == (2 if stage == "review" else 1)
    assert final_calls == 1
    assert "answer_review" not in attrs
    if stage == "final":
        assert attrs["answer_generation_error"] == "provider_error" and not attrs["research_complete"]
        assert "منابع بازیابی‌شده" in answer["content"]
    else:
        assert answer["content"] == f"{passage} [1]" and attrs["status"] == "complete"


def test_native_turn_uses_model_tools_with_scoped_sources_and_exact_cells(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    cfg["modules"].update(router=False, figures=False)
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    monkeypatch.setattr("app.retrieval.asset_scope", AsyncMock(return_value={}))
    kb = create_kb(client)
    manual = upload(client, kb, text="Check the PCV-700101 valve travel before commissioning.")
    table_id = csv_asset(client, kb, site="S1", applicability="site-specific")
    other_table = csv_asset(client, create_kb(client, "بایگانی شیرهای کنترل"),
                            site="S1", applicability="site-specific")
    requests = []
    review = AsyncMock(return_value={"complete": True, "answer_sources": [1], "answer_assets": [table_id]})
    monkeypatch.setattr("app.agent.assess", review)

    async def answer(provider, messages):
        prompt = messages[0]["content"]
        assert "001.20" in prompt and "before commissioning" in prompt
        assert "private fixture reasoning" not in prompt
        yield "Check the valve before commissioning [1]. "
        yield "The table value is 001.20 bar."

    monkeypatch.setattr("app.main.stream", answer)

    def respond(request):
        body = json.loads(request.content)
        assert request.url.path == "/v1/chat/completions"
        requests.append(body)
        assert body["tool_choice"] == "auto"
        assert {tool["function"]["name"] for tool in body["tools"]} == {
            "search_knowledge", "search_assets", "get_table", "get_table_value",
        }
        messages = body["messages"]
        results = {msg["tool_call_id"]: json.loads(msg["content"]) for msg in messages if msg["role"] == "tool"}
        if len(requests) == 1:
            assert messages[-1]["role"] == "user"
            return completion("پیش‌نویس خصوصی", calls=[
                tool_call("text", "search_knowledge", query="PCV-700101 valve travel"),
                tool_call("inventory", "search_assets", query="valves", kind="table"),
            ])
        if len(requests) == 2:
            assert "[1]" in results["text"]["passages"] and "before commissioning" in results["text"]["passages"]
            assert [item["reference"] for item in results["inventory"]["results"]] == [table_id]
            assert messages[-3]["tool_calls"][0]["id"] == "text"
            assert messages[-3]["reasoning_content"] == "private fixture reasoning"
            return completion(calls=[
                tool_call("outside", "get_table", table_id=other_table),
                tool_call("rows", "get_table", table_id=table_id, limit=1),
            ])
        if len(requests) == 3:
            assert results["outside"]["error"] == "unverified_reference"
            assert results["rows"]["rows"] == [["PCV-700101", "001.20", "bar"]]
            return completion(calls=[tool_call("value", "get_table_value", table_id=table_id, row_index=0, column="Value")])
        assert results["value"]["value"] == "001.20"
        return completion("پیش از راه‌اندازی، حرکت شیر را بررسی کنید [1]. مقدار درج‌شده 001.20 bar است.")

    mock_provider(monkeypatch, respond)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    response = client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Check the PCV-700101 valve travel and table value.", "kb_ids": [kb],
    })
    assert "event: done" in response.text and len(requests) == 4
    assert response.text.count("event: token") == 2
    review.assert_awaited_once()
    assert "پیش‌نویس خصوصی" not in response.text and "private fixture reasoning" not in response.text
    answer = client.get(f"/api/conversations/{conversation}").json()["messages"][-1]
    assert "001.20 bar" in answer["content"]
    assert answer["attributes"]["research_complete"] is True
    source_ids = {source["document_id"] for source in answer["attributes"]["sources"]}
    assert manual in source_ids
    assert source_ids <= {manual, table_id}
    assert [item["kind"] for item in answer["attributes"]["assets"]] == ["table", "value"]


@pytest.mark.parametrize("question,evidence", [
    ("Where is the TK-4501 tank capacity listed?", "The TK-4501 tank design capacity is listed on the nameplate."),
    ("اصول عملکردی کنترل ولو فلر رو بهم توضیح بده", "اصول عملکردی کنترل ولو فلر در این بخش شرح داده شده است."),
])
def test_native_equipment_question_uses_retrieval_when_model_skips_tools(admin_client, monkeypatch, question, evidence):
    client = admin_client
    cfg = provider_config(client)
    cfg["modules"] = {"router": False, "tables": False, "figures": False}
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    kb = create_kb(client)
    manual = upload(client, kb, text=evidence)
    mock_provider(monkeypatch, lambda request: completion("Discard this private draft."))
    classifier = AsyncMock(return_value='{"knowledge_needed":false}')
    monkeypatch.setattr("app.native_agent.complete", classifier)
    review = AsyncMock(return_value={"complete": True, "answer_sources": [1]})
    monkeypatch.setattr("app.agent.assess", review)

    async def answer(provider, messages):
        assert evidence in messages[0]["content"]
        yield "See the manual [1]."

    monkeypatch.setattr("app.main.stream", answer)
    ident = client.post("/api/conversations", json={}).json()["id"]
    response = client.post(f"/api/conversations/{ident}/messages", json={
        "message": question, "kb_ids": [kb],
    })
    assert "event: done" in response.text and "Discard this private draft" not in response.text
    classifier.assert_not_awaited()
    review.assert_awaited_once()
    reply = client.get(f"/api/conversations/{ident}").json()["messages"][-1]
    assert reply["attributes"]["sources"][0]["document_id"] == manual
    assert reply["attributes"]["research_complete"] is True


def test_flare_valve_route_prefers_process_prose_within_site_and_library(admin_client, monkeypatch):
    client = admin_client
    kb = create_kb(client)
    valve = upload(client, kb, text="Generic control valve manual", category="control-valves",
                   site="S1", applicability="site-specific")
    context = upload(client, kb, text="The flare valve regulates the offgas pressure.", category="package-units",
                     site="S1", applicability="site-specific")
    upload(client, kb, text="The flare valve regulates the offgas pressure.", category="package-units",
           site="S2", applicability="site-specific")
    upload(client, create_kb(client, "Other library"), text="Flare valve procedure", category="package-units",
           site="S1", applicability="site-specific")

    async def scoped_route(cfg, conversation, catalog, **kwargs):
        return {"files": [entry for entry in catalog["files"] if entry["catalog_id"] == valve],
                "decision": {"domain": "technical", "categories": ["control-valves"], "sites": ["S1"],
                             "equipment": [], "constraints": {"categories": {"source": source}}}}, "semantic-v5"

    monkeypatch.setattr("app.retrieval.route", scoped_route)
    question = "اصول عملکردی کنترل ولو فلر رو بهم توضیح بده"
    with DB() as db:
        user = db.scalar(select(User).where(User.role == "admin"))
        for source, prompt, preferred in [("inferred", question, [context]), ("explicit", question, [context]),
                                           ("explicit", question + " فقط در پوشه کنترل ولو بگرد", [])]:
            prompts = [{"role": "user", "content": prompt}]
            docs, scope, _ = asyncio.run(route_documents(db, user, {"modules": {"router": True}}, prompts, [kb]))
            assert {doc.id for doc in docs} == {valve, *preferred}
            assert [doc.id for doc in preferred_text_documents(docs, scope)] == preferred


def test_native_turn_keeps_attachments_available_and_bounds_tool_calls(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    cfg["modules"] = {"router": True, "tables": False, "figures": False}
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    doc = upload(client, create_kb(client), text="Keep the spare seal in its original packaging.")
    monkeypatch.setattr("app.native_agent.MAX_TOOL_ROUNDS", 1)
    route = AsyncMock(return_value=([], {}, "disabled"))
    monkeypatch.setattr("app.native_agent.route_documents", route)
    choices = []

    def respond(request):
        body = json.loads(request.content)
        assert {"search_knowledge", "read_attachments"} <= {tool["function"]["name"] for tool in body["tools"]}
        choices.append(body["tool_choice"])
        return completion(calls=[tool_call("blocked", "unknown_tool", query="seals"),
                                 tool_call("attachment", "read_attachments")])

    review = AsyncMock(return_value={"complete": True, "answer_sources": [1]})
    monkeypatch.setattr("app.agent.assess", review)

    async def answer(provider, messages):
        assert "original packaging" in messages[0]["content"]
        yield "Keep the seal in its original packaging [1]."

    monkeypatch.setattr("app.main.stream", answer)
    mock_provider(monkeypatch, respond)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    response = client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "How should I store the seal?", "knowledge": False, "attachments": [doc],
    })
    assert "event: done" in response.text
    assert choices == ["auto"]
    review.assert_awaited_once()
    route.assert_awaited_once()


def test_unsupported_native_provider_reports_error_without_switching_engines(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    mock_provider(monkeypatch, lambda request: httpx.Response(400, json={"error": "private provider detail"}))
    conversation = client.post("/api/conversations", json={}).json()["id"]
    response = client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Check the knowledge base.",
    })
    assert "event: error" in response.text and "HTTP 400" in response.text
    assert "private provider detail" not in response.text


def test_native_diagram_turn_seeds_scoped_figures_and_batches_independent_reads(monkeypatch):
    async def run():
        cfg = {"context_chars": 1000, "top_k": 5, "system_prompt": "",
               "modules": {"router": True, "tables": False, "figures": True}}
        scope = {"_trace_connections": True, "_retrieval_query": "I-1001 trip logic", "sites": ["S1"],
                 "_operating_phase": "helium circulation", "_context_procedures": ["procedure"]}
        route = AsyncMock(return_value=([], scope, "semantic-v5"))
        procedure = SimpleNamespace(id="procedure")
        readable = AsyncMock(return_value=([{"document_id": "procedure", "chunk_id": "phase",
                                           "title": "Startup", "page": None, "site": "",
                                           "text": "Helium circulation uses C-2001."}], "agent"))
        monkeypatch.setattr("app.native_agent.route_documents", route)
        monkeypatch.setattr("app.native_agent.documents_for", lambda *args, **kwargs: [procedure])
        monkeypatch.setattr("app.native_agent.search_chunks", readable)
        turn = NativeTurn(None, None, cfg, {}, [{"role": "user", "content": "Trace I-1001 in helium circulation."}],
                          True, ["kb"], None, [], [], [], ResearchTrace(lambda *_: None))
        both_started = asyncio.Event()
        started = []

        async def use_asset(name, args):
            if name == "search_assets":
                assert args == {"query": "I-1001 trip logic", "kind": "figure", "limit": 8}
                turn.knowledge_attempted = True
                return {"results": [{"reference": ref} for ref in ("F:00001", "F:00002")]}
            ref = args["figure_id"]
            started.append(ref)
            if len(started) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1)
            return {"reference": ref}

        turn.use_asset = use_asset

        async def plan(provider, messages, tools):
            if not started:
                candidates = json.loads(messages[-2]["content"])["initial_figure_candidates"]
                assert candidates["results"] == [{"reference": "F:00001"}, {"reference": "F:00002"}]
                procedure_evidence = json.loads(messages[-1]["content"])["evidence"]
                assert "Helium circulation uses C-2001." in procedure_evidence["passages"]
                return {"role": "assistant", "tool_calls": [
                    tool_call("one", "inspect_figure", figure_id="F:00001"),
                    tool_call("two", "inspect_figure", figure_id="F:00002"),
                ]}
            assert [(msg["tool_call_id"], json.loads(msg["content"])["reference"])
                    for msg in messages if msg["role"] == "tool"] == [
                ("one", "F:00001"), ("two", "F:00002"),
            ]
            return {"role": "assistant"}

        monkeypatch.setattr("app.native_agent.complete_with_tools", plan)
        turn.review = AsyncMock(return_value={"continue_search": False})
        await turn.run()
        route.assert_awaited_once()
        readable.assert_awaited_once()
        assert readable.call_args.args[2:5] == ("helium circulation", [procedure],
                                                {"domain": "technical", "sites": ["S1"]})
        turn.review.assert_awaited_once()
        assert started == ["F:00001", "F:00002"]

    asyncio.run(run())


def test_native_large_diagram_response_keeps_linked_candidates():
    cfg = {"context_chars": 1000, "modules": {"router": False, "tables": False, "figures": True}}
    turn = NativeTurn(None, None, cfg, {}, [{"role": "user", "content": "Trace I-1001."}],
                      True, None, None, [], [], [], ResearchTrace(lambda *_: None))
    turn.routed = True
    turn.search_scope = {"_trace_connections": True}
    linked = [{"reference": "F:00002", "signals": ["I1001_M3"]}]
    turn.asset_result = AsyncMock(return_value={
        "reference": "F:00001", "title": "Interlock", "page": 12, "status": "inspected",
        "reading": "I1001_M3 Trip signal", "diagram": {"inputs": {"SIGNAL": "x" * 7000}},
        "linked_candidates": linked, "equipment_identity_query": "equipment designation",
    })

    result = asyncio.run(turn.use_asset("inspect_figure", {"figure_id": "F:00001"}))

    assert result["reference"] == "F:00001"
    assert result["reading"] == "I1001_M3 Trip signal"
    assert result["linked_candidates"] == linked
    assert result["equipment_identity_query"] == "equipment designation"
    assert "diagram" not in result


def test_native_measurement_chain_follows_the_requested_setting_to_a_verified_command():
    cfg = {"context_chars": 1000, "modules": {"router": False, "tables": False, "figures": True}}
    turn = NativeTurn(None, None, cfg, {}, [
        {"role": "user", "content": "Does TT-432100 below 400 trip B-6000 via I-6000?"},
    ], True, None, None, [], [], [], ResearchTrace(lambda *_: None))
    turn.scope = {"equipment": ["TT-432100", "I-6000", "B-6000"], "_context_procedures": ["procedure"]}
    turn.session = SimpleNamespace(components={"TT-432100"})
    candidate = {
        "reference": "comparator", "title": "Field input TT432100",
        "observed_signals": ["T432100_H1", "T432100_H1_OD", "T432100_H3"],
    }

    async def inspect(call):
        ref = json.loads(call["arguments"])["figure_id"]
        if ref == "comparator":
            turn.visuals[ref] = {"diagram": {"setpoints": [
                {"signal": "T432100_H1_OD", "value": "400"},
                {"signal": "T432100_H3", "value": "760"},
            ]}}
            return {"linked_candidates": [
                {"reference": "unrelated", "command_candidate": True, "signals": ["T432100_H3"]},
                {"reference": "command", "command_candidate": True, "signals": ["T432100_H1"]},
            ]}
        assert ref == "command"
        turn.visuals[ref] = {"diagram": {
            "outputs": {"FAN_STOP": "STOP FAN", "OTHER_STOP": "STOP OTHER FAN", "RESET": "Fan trip reset"},
            "paths": [("T432100_H1", "OTHER_STOP")],
            "verified_paths": [("T432100_H1", "FAN_STOP"), ("T432100_H1", "RESET")],
        }}
        return {"reference": ref}

    turn.execute = AsyncMock(side_effect=inspect)
    turn.read_text = AsyncMock(return_value={"passages": "The FD fan is identified in the procedure."})
    messages = []
    assert asyncio.run(turn.inspect_measurement_chain({"results": [candidate]}, messages, 4)) == 1
    turn.read_text.assert_awaited_once_with(
        "search_knowledge", {"query": "FAN B-6000"},
        diagram_context=True, procedure_only=True,
    )
    assert turn.threshold_evidence == {
        "comparator": "comparator", "command": "command",
        "paths": [{"input": "T432100_H1", "output": "FAN_STOP", "label": "STOP FAN"}],
    }
    assert "The FD fan is identified" in messages[-1]["content"]


def test_native_follows_linked_command_and_reports_remaining_gap(monkeypatch):
    cfg = {"context_chars": 1000, "modules": {"router": False, "tables": False, "figures": True}}
    turn = NativeTurn(None, None, cfg, {}, [{"role": "user", "content": "Trace the drives."}],
                      True, None, None, [], [], [], ResearchTrace(lambda *_: None))
    turn.knowledge_attempted = True
    session = SimpleNamespace(diagram_sources={})
    inspections = []

    async def inspect(name, args):
        ref = args["figure_id"]
        inspections.append((ref, args.get("focus_output")))
        if ref == "F:00001" and "focus_output" not in args:
            turn.session = session
            turn.linked_command = (session, [
                {"figure_id": "F:00002"}, {"figure_id": "F:00001", "focus_output": "TRIP"},
            ])
        elif ref == "F:00002":
            turn.command_identity_query = "equipment designation drive"
        session.diagram_sources[ref] = None
        return {"reference": ref}

    lookup = AsyncMock(return_value={"passages": []})
    turn.use_asset = inspect
    turn.read_text = lookup
    turn.review = AsyncMock(return_value={"missing": "Gate polarity for DRIVE_STOP", "assets_needed": True})

    async def plan(provider, messages, tools):
        if not messages:
            return {"role": "assistant", "tool_calls": [tool_call("one", "inspect_figure", figure_id="F:00001")]}
        feedback = json.loads(messages[-1]["content"])
        assert feedback["unverified"] == "Gate polarity for DRIVE_STOP"
        assert "focus_output" in feedback["instruction"]
        return {"role": "assistant", "tool_calls": [
            tool_call("two", "inspect_figure", figure_id="F:00002", focus_output="DRIVE_STOP"),
        ]}

    monkeypatch.setattr("app.native_agent.complete_with_tools", plan)
    asyncio.run(turn.research_tools([], 5))

    assert inspections == [
        ("F:00001", None), ("F:00002", None),
        ("F:00001", "TRIP"), ("F:00002", "DRIVE_STOP"),
    ]
    lookup.assert_awaited_once_with("search_knowledge", {"query": "equipment designation drive"}, diagram_context=True)
    assert turn.review.await_count == 2
