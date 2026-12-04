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
from tests.test_v5_native import CFG, PROVIDER, csv_asset, decision, document, library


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


@pytest.mark.parametrize("timed_out", [False, True])
def test_history_survives_incomplete_draft(admin_client, monkeypatch, timed_out):
    from app.providers import ProviderError
    provider_config(admin_client)
    async def research(*args, **kwargs):
        from app.research_trace import ResearchTrace
        entries = []
        trace = ResearchTrace(lambda kind, data: entries.append((kind, data)))
        for kind in ("files", "review"):
            trace.finish(trace.start(kind, kind), "Complete")
        for entry in entries:
            yield entry
        yield "result", {"sources": [], "scope": {}, "assets": [], "routing_mode": "disabled",
                         "limitations": [], "complete": True, "evidence": {}}

    monkeypatch.setattr("app.main.native_agent_research", research)
    if timed_out:
        monkeypatch.setattr("app.main.AGENT_RESPONSE_TIMEOUT_SECONDS", 0.75)

    async def fail(provider, messages):
        yield "Unfinished draft"
        if timed_out:
            await asyncio.Event().wait()
        raise ProviderError("Model unavailable")

    monkeypatch.setattr("app.main.stream", fail)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={"message": "حالت چطوره؟"})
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
    monkeypatch.setattr("app.main.native_agent_research", research)
    monkeypatch.setattr("app.main.stream", draft)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={
        "message": "What stops both fans?",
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


def test_interrupted_visual_research_reports_unverified_evidence():
    result = {
        "complete": False, "sources": [], "limitations": ["visual inspection"],
        "evidence": agent.asset_context([], {}),
    }
    assert "نتوانستم" in agent.incomplete_visual_reply(result)
    assert agent.incomplete_visual_reply({**result, "sources": [{"number": 1}]}) is None
