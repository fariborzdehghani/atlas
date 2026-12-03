import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from PIL import Image
import pytest

from app.agent import diagram_identity_query, diagram_output_paths, incomplete_visual_reply, merge_diagram_observations
from app.modules.asset_actions import AssetSession, diagram_candidate_focus
from app.modules.figures import inspect_figure
from app.modules.asset_actions import diagram_observation


def test_portrait_figure_labels_the_rotated_copy_as_the_same_source(monkeypatch, tmp_path):
    image = tmp_path / "drawing.png"
    Image.new("RGB", (80, 120), "white").save(image)
    model = AsyncMock(return_value="A drawing of a vessel.")
    monkeypatch.setattr("app.modules.figures.complete", model)

    asyncio.run(inspect_figure(image, {}, "Find the vessel drawing."))

    content = model.await_args.args[1][1]["content"]
    assert [item["type"] for item in content] == ["text", "text", "image_url", "text", "image_url"]
    assert "One source figure" in content[1]["text"]
    assert "Rotated copy of the same source figure" in content[3]["text"]


def test_wired_image_repairs_a_prose_response_once(monkeypatch, tmp_path):
    image = tmp_path / "circuit.png"
    Image.new("RGB", (120, 80), "white").save(image)
    circuit = {"kind": "diagram", "inputs": [], "outputs": [], "paths": {}, "logic": []}
    model = AsyncMock(side_effect=[
        json.dumps({"kind": "observation", "reading": "The requested equipment is absent."}),
        json.dumps(circuit),
    ])
    monkeypatch.setattr("app.modules.figures.complete", model)
    result = asyncio.run(inspect_figure(
        image, {}, "Trace the controller to the drives", diagram=True, require_diagram=True,
    ))
    assert json.loads(result) == circuit
    assert model.await_count == 2
    assert "validation" in model.await_args.args[1][-1]["content"]


@pytest.mark.parametrize("consistent", [True, False])
def test_gate_claims_require_consistent_independent_image_readings(monkeypatch, tmp_path, consistent):
    image = tmp_path / "circuit.png"
    Image.new("RGB", (120, 80), "white").save(image)
    expression = ["&", "INPUT_A", "INPUT_B"]
    report = {"kind": "diagram", "inputs": [
        {"signal": "INPUT_A", "label": "First input"}, {"signal": "INPUT_B", "label": "Second input"},
    ], "outputs": [{"signal": "COMMAND", "label": "STOP DRIVE"}],
        "paths": {"COMMAND": ["INPUT_A", "INPUT_B"]},
        "logic": [{"signal": "COMMAND", "expression": expression}]}
    verification = {"logic": [{"signal": "COMMAND", "expression": (
        expression if consistent else ["&", ["NOT", "INPUT_A"], "INPUT_B"]
    )}]}
    model = AsyncMock(side_effect=[json.dumps(report), json.dumps(verification)])
    monkeypatch.setattr("app.modules.figures.complete", model)
    raw = asyncio.run(inspect_figure(image, {}, "Trace the drive command", diagram=True, require_diagram=True))
    graph = diagram_observation(raw, {}, native=True)
    assert graph["paths"] == [("INPUT_A", "COMMAND"), ("INPUT_B", "COMMAND")]
    assert graph["logic"] == ({"COMMAND": "&(INPUT_A, INPUT_B)"} if consistent else {})
    if not consistent:
        assert graph["uncertain_logic"] == ["COMMAND"]
    # The second read sees the image and terminal names, not the first formula.
    assert "INPUT_A" not in json.dumps(model.await_args.args[1])


@pytest.mark.parametrize("consistent", [True, False])
def test_comparator_settings_require_a_matching_independent_read(monkeypatch, tmp_path, consistent):
    image = tmp_path / "measurement.png"
    Image.new("RGB", (120, 80), "white").save(image)
    setting = {"signal": "LEVEL_HIGH", "label": "SP", "value": "42", "unit": "cm"}
    report = {"kind": "diagram", "inputs": [], "outputs": [{"signal": "LEVEL_HIGH", "label": "High level"}],
              "paths": {}, "logic": [], "setpoints": [setting]}
    verification = {"logic": [], "setpoints": [{**setting, "value": "42" if consistent else "24"}]}
    model = AsyncMock(side_effect=[json.dumps(report), json.dumps(verification)])
    monkeypatch.setattr("app.modules.figures.complete", model)
    raw = asyncio.run(inspect_figure(image, {}, "Read the high-level comparator", diagram=True, require_diagram=True))
    graph = diagram_observation(raw, {}, native=True)
    assert graph.get("setpoints", []) == ([setting] if consistent else [])
    assert "42" not in json.dumps(model.await_args.args[1][1]["content"][0])


def test_measurement_sheet_focus_includes_comparator_siblings():
    candidate = {
        "title": "Field input PT432100",
        "observed_signals": ["P432100_H1", "P432100_H1_OD", "P432100_M_OD", "PT432100A_IW", "P999999_H1_OD"],
    }
    assert diagram_candidate_focus(candidate, ["PT-432100"]) == ("P432100_H1_OD", "P432100_H1")


def test_figure_read_focuses_comparators_after_scope_validation(monkeypatch, tmp_path):
    image = tmp_path / "comparator.png"
    Image.new("RGB", (120, 80), "white").save(image)
    asset = {"kind": "figure", "title": "Field input PT432100", "document_id": "manual", "figure_metadata": {
        "visible_tags": ["P432100_H1_OD", "P432100_H1", "P432100_M_OD"],
        "visible_text": "SP",
    }}
    doc = SimpleNamespace(id="entry", attributes={})
    session = object.__new__(AssetSession)
    session.scope_equipment = ["PT-432100"]
    session.require_reference = Mock()
    session.owner = Mock(return_value=(asset, image, doc))
    session.component_check = Mock()
    session.items, session.diagram_sources = [], {}
    monkeypatch.setattr("app.modules.asset_actions.describe_figure", lambda *_: {
        "title": asset["title"], "source": "manual", "page": 4,
    })
    model = AsyncMock(return_value='{"kind":"diagram","inputs":[],"outputs":[],"paths":{},"logic":[]}')
    monkeypatch.setattr("app.modules.asset_actions.inspect_figure", model)

    asyncio.run(session.read_figure({"figure_id": "figure"}, {}, "Read the setting", diagram=True))

    session.require_reference.assert_called_once_with("figure", "figure", inspect_candidate=True)
    session.component_check.assert_called_once_with(asset)
    assert model.await_args.kwargs == {
        "diagram": True, "require_diagram": True, "comparator": True,
        "focus_signals": ("P432100_H1_OD", "P432100_H1"),
    }


def test_focused_comparator_read_needs_no_full_circuit(monkeypatch, tmp_path):
    image = tmp_path / "comparator.png"
    Image.new("RGB", (120, 80), "white").save(image)
    setting = {"signal": "P432100_H1_OD", "value": "42", "unit": "", "output_label": "Pressure high"}
    other = {**setting, "signal": "ANOTHER_OUTPUT", "value": "10"}
    first = json.dumps({"setpoints": [setting, other]})
    second = json.dumps({"setpoints": [setting, other]})
    model = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr("app.modules.figures.complete", model)
    raw = asyncio.run(inspect_figure(
        image, {}, "What happens below the threshold?", diagram=True, require_diagram=True,
        focus_signals=("P432100_H1_OD",), comparator=True,
    ))
    graph = diagram_observation(raw, {}, native=True)
    assert graph["outputs"] == {"P432100_H1_OD": "Pressure high"}
    assert graph["setpoints"] == [{"signal": "P432100_H1_OD", "label": "SP", "value": "42", "unit": ""}]
    assert not graph["paths"]
    assert model.await_count == 2
    assert all("Requested OUTPUT terminals: P432100_H1_OD" in call.args[1][1]["content"][0]["text"]
               for call in model.await_args_list)


def test_focused_drawing_does_not_claim_conflicting_paths(monkeypatch, tmp_path):
    image = tmp_path / "relay.png"
    Image.new("RGB", (120, 80), "white").save(image)
    report = {"kind": "diagram", "inputs": [{"signal": s, "label": ""} for s in ("INPUT_A", "INPUT_B")],
              "outputs": [{"signal": "COMMAND", "label": ""}], "logic": [],
              "paths": {"COMMAND": ["INPUT_A", "INPUT_B"]}}
    verification = {"paths": {"COMMAND": ["INPUT_B"]}, "logic": [], "setpoints": []}
    monkeypatch.setattr("app.modules.figures.complete", AsyncMock(side_effect=[json.dumps(report), json.dumps(verification)]))
    raw = asyncio.run(inspect_figure(
        image, {}, "Trace the command", diagram=True, require_diagram=True, focus_signals=("COMMAND",),
    ))
    graph = diagram_observation(raw, {}, native=True)
    assert graph["paths"] == [("INPUT_B", "COMMAND")]
    assert graph["uncertain_paths"] == ["COMMAND"]


def test_focused_input_checks_named_commands_before_status_copies(monkeypatch, tmp_path):
    image = tmp_path / "commands.png"
    Image.new("RGB", (120, 80), "white").save(image)
    terminals = [(f"COPY_{i}", "") for i in range(5)] + [
        ("COMMAND_A", "STOP DRIVE A"), ("COMMAND_B", "STOP DRIVE B"),
    ]
    report = {
        "kind": "diagram", "inputs": [{"signal": "TRIP_INPUT", "label": "Controller trip"}],
        "outputs": [{"signal": code, "label": label} for code, label in terminals],
        "paths": {code: ["TRIP_INPUT"] for code, _ in terminals}, "logic": [],
    }
    independent = {"paths": {code: ["TRIP_INPUT"] for code in ("COMMAND_A", "COMMAND_B")}, "logic": []}
    read = AsyncMock(side_effect=[json.dumps(report), json.dumps(independent)])
    monkeypatch.setattr("app.modules.figures.complete", read)

    raw = asyncio.run(inspect_figure(
        image, {}, "Trace the trip input to both drives", diagram=True, require_diagram=True,
        focus_signals=("TRIP_INPUT",),
    ))

    assert diagram_observation(raw, {}, native=True)["verified_paths"] == [
        ("TRIP_INPUT", "COMMAND_A"), ("TRIP_INPUT", "COMMAND_B"),
    ]
    verify_prompt = read.await_args.args[1][1]["content"][0]["text"]
    assert "COMMAND_A" in verify_prompt and "COMMAND_B" in verify_prompt and "COPY_" not in verify_prompt


def test_output_reread_resolves_uncertain_logic_without_replacing_other_branches(monkeypatch, tmp_path):
    image = tmp_path / "relay.png"
    Image.new("RGB", (120, 80), "white").save(image)
    outputs = {"COMMAND": "STOP DRIVE", "SIBLING": "STOP MOTOR"}
    paths = {"COMMAND": ["ENABLE", "TRIP"], "SIBLING": ["TRIP"]}
    report = {
        "kind": "diagram", "inputs": [{"signal": s, "label": ""} for s in ("ENABLE", "TRIP")],
        "outputs": [{"signal": s, "label": label} for s, label in outputs.items()],
        "paths": paths, "logic": [{"signal": "COMMAND", "expression": ["&", "ENABLE", "TRIP"]}],
    }
    verification = {"paths": paths, "logic": report["logic"]}
    read = AsyncMock(side_effect=[json.dumps(report), json.dumps(verification)])
    monkeypatch.setattr("app.modules.figures.complete", read)
    raw = asyncio.run(inspect_figure(
        image, {}, "Trace the drive command", diagram=True, require_diagram=True,
        focus_signals=("COMMAND",), focus_only=True,
    ))
    fresh = diagram_observation(raw, {}, native=True)
    assert fresh["outputs"] == {"COMMAND": "STOP DRIVE"}
    assert "SIBLING" not in read.await_args.args[1][1]["content"][0]["text"]

    previous = {
        "inputs": {"ENABLE": "", "TRIP": "", "UNVERIFIED": ""},
        "outputs": outputs, "paths": [
            ("TRIP", "COMMAND"), ("UNVERIFIED", "COMMAND"), ("TRIP", "SIBLING"),
        ],
        "verified_paths": [("TRIP", "COMMAND"), ("TRIP", "SIBLING")],
        "logic": {"SIBLING": "TRIP"}, "uncertain_logic": ["COMMAND"],
    }
    merged = merge_diagram_observations({"diagram": previous}, {"diagram": fresh}, focused_output="COMMAND")

    assert merged["diagram"]["logic"] == {"COMMAND": "&(ENABLE, TRIP)", "SIBLING": "TRIP"}
    assert set(merged["diagram"]["verified_paths"]) == {
        ("TRIP", "COMMAND"), ("ENABLE", "COMMAND"), ("TRIP", "SIBLING"),
    }


def test_incomplete_reply_uses_verified_settings_and_paths_only():
    result = {
        "scope": {"_trace_connections": True, "equipment": ["TT-432100", "I-6000", "I-6200"]},
        "complete": False,
        "assets": [{"kind": "figure", "reference": ref} for ref in ("F:00001", "F:00002")],
        "evidence": {"visual_inspections": [{
            "status": "inspected", "reference": "F:00001", "original_document": "manual", "diagram": {
                "outputs": {"I6000_I6200_OD": "Stop", "I6000_I6200_ALT": "Stop", "DRIVE_OD": "STOP DRIVE"},
                "verified_paths": [("I6000_TRIP", "I6000_I6200_OD"), ("I6000_TRIP", "DRIVE_OD")],
                "paths": [("I6000_TRIP", "I6000_I6200_ALT")],
                "setpoints": [
                    {"signal": "T432100_H1", "value": "400", "unit": ""},
                    {"signal": "T432100_H2", "value": "650", "unit": ""},
                ],
            },
        }, {
            "status": "inspected", "reference": "F:00002", "original_document": "manual",
            "diagram": {"logic": {"I6000_TRIP": "&(SWITCH_A, SWITCH_B)"}},
        }]},
    }
    reply = incomplete_visual_reply(result, "آیا دمای زیر ۴۰۰ اثر دارد؟")
    assert "تأیید نشد" in reply and "400" in reply and "650" not in reply
    assert "I6000_I6200_OD" in reply and "I6000_I6200_ALT" not in reply
    assert "DRIVE_OD" in reply and "STOP DRIVE" in reply
    assert "[figure:F:00001]" in reply
    assert "&(SWITCH_A, SWITCH_B)" in reply and "[figure:F:00002]" in reply


def test_command_output_does_not_expand_status_copies_or_revisit_known_inputs(monkeypatch):
    follow = Mock(return_value=[])
    monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(follow_figure_signals=follow))
    session = object.__new__(AssetSession)
    session.cfg = {}
    session.scope_equipment = ["S-3000"]
    session.diagram_sources = {"origin": ({"asset_id": "origin"}, "package")}
    session.readable_for_search = Mock(return_value=[])
    session.candidates = {"figure": set()}
    upstream = {"reference": "origin", "status": "inspected", "diagram": {
        "inputs": {}, "outputs": {"S3000_M4": "Drive trip signal"}, "paths": [],
    }}
    command = {"reference": "destination", "status": "inspected", "diagram": {
        "inputs": {"S3000_M4": "Drive trip signal"},
        "outputs": {"COMMAND": "STOP DRIVE", "STATUS": ""},
        "paths": [("S3000_M4", "COMMAND"), ("S3000_M4", "STATUS")],
    }}
    assert session.follow_diagrams([upstream, command], {"origin", "destination"}, {}) == []
    assert follow.call_args.args[0] == [({"asset_id": "origin"}, {"S3000_M4"})]


def test_trip_output_continues_to_named_receiving_interlock(monkeypatch):
    follow = Mock(return_value=[])
    monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(follow_figure_signals=follow))
    session = object.__new__(AssetSession)
    session.cfg = {}
    session.scope_equipment = ["I-1001", "I-2005"]
    session.diagram_sources = {"origin": ({"asset_id": "origin"}, "package")}
    session.readable_for_search = Mock(return_value=[])
    session.candidates = {"figure": set()}
    graph = {
        "inputs": {"I1001_TRIP": "Reformer trip"},
        "outputs": {"I1000_I2005": "", "I1000_I2005_OD": "Plant trip to compressor", "STATUS": ""},
        "paths": [("I1001_TRIP", target) for target in ("I1000_I2005", "I1000_I2005_OD", "STATUS")],
    }
    session.follow_diagrams([{"reference": "origin", "status": "inspected", "diagram": graph}], {"origin"}, {})
    assert follow.call_args.args[0] == [({"asset_id": "origin"}, {"I1001_TRIP", "I1000_I2005"})]
    assert follow.call_args.kwargs["preferred_signals"] == {"I1000_I2005"}


def test_unlabeled_leaf_commands_supply_identity_discovery_without_claiming_identity():
    upstream = {
        "reference": "origin", "status": "inspected", "original_document": "manual",
        "title": "Controller", "page": 4,
        "diagram": {"inputs": {}, "outputs": {"S3000_M4": "Drive trip signal"}, "paths": []},
    }
    outputs = {f"OUTPUT_{i}": "" for i in range(12)}
    destination = {
        "reference": "destination", "status": "inspected", "original_document": "manual",
        "title": "Supply/exhaust drives", "page": 9,
        "diagram": {
            "inputs": {"S3000_M4": "Drive trip signal", "LOCAL_A": "First switch", "LOCAL_B": "Second switch"},
            "outputs": outputs,
            "paths": [(signal, output) for i, output in enumerate(outputs)
                      for signal in ("S3000_M4", "LOCAL_A" if i < 6 else "LOCAL_B")],
        },
    }
    scope = {"equipment": ["S-3000", "F-9001", "F-9002"]}
    paths = diagram_output_paths(scope, {"origin": upstream, "destination": destination})
    assert len(paths) == 2
    assert [path["other_inputs"] for path in paths] == [["First switch"], ["Second switch"]]
    assert all(path["equipment"] == [] and path["output_label"] == "" for path in paths)
    assert diagram_identity_query(scope, paths) == (
        "equipment designation Supply/exhaust drives S-3000 F-9001 F-9002"
    )
