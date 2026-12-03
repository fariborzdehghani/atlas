import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app import answer_evidence as answers
from app.db import DB, User
from app.domain.gateway.routing import extract_tags
from app.ingestion import split_text
from app.modules.router import named_file, source_references
from app.providers import OutputLengthLimit
from app.quantity_review import comparable_passages
from app.research_trace import public_source
from app.retrieval import named_source_limitation, resolve_document_references, route_documents, structured_passage
from tests.test_v5_native import CFG, decision, document, library, model


def test_document_code_at_script_boundary_and_title_spacing():
    entry = {"title": "روش آزمون ی مرجعQMS-RD-024.docx"}
    assert named_file(entry, "QMS-RD-024")
    assert named_file(entry, "روش آزمون مرجع")
    assert not named_file(entry, "QMS-RD-02")
    title = {"title": "دستورالعمل نگهداری تجهیزات انبار مرکزی"}
    assert named_file(title, "دستورالعمل انبار مرکزی")
    assert not named_file(title, "دستورالعمل مرکزی")
    assert not named_file(title, "راهنمای انبار مرکزی")


def test_equipment_source_descriptions_preserve_independent_locators_and_quoted_titles():
    scope = {"equipment": ["P-6020"]}
    refs = ["seal manual for P-6020", "seal manual", "certificate 001/47.03 for P-6020", "Calibration Manual"]
    ids, topics = source_references(refs, scope, [], 'Compare the seal manuals with "Calibration Manual".')
    assert ids == ["001/47.03", "Calibration Manual"]
    assert topics == ["seal manual for P-6020", "seal manual"]
    assert source_references(["seal manual"], scope, [{"title": "Original seal manual"}], "seal manual") == (["seal manual"], [])


def test_existing_and_new_chunks_keep_rows_and_section_context():
    body = "# Limits\nItem | Limit | Unit\n\nBlue | 3 | kg\n\nRed | 8 | g"
    doc = SimpleNamespace(content=body, attributes={})
    chunk = SimpleNamespace(text="Red | 8 | g", source_document_id="", page=None)
    assert structured_passage(doc, chunk) == "Item | Limit | Unit\nRed | 8 | g"
    chunk.text = "Blue | 3 | kg Red | 8 | g"
    assert structured_passage(doc, chunk).splitlines()[-1] == "Red | 8 | g"
    assert list(split_text(body)) == [body]
    doc.content = "# Scope\n\nOnly when idle.\n\nRead the indicator."
    chunk.text = "Only when idle. Read the indicator."
    assert structured_passage(doc, chunk) == "# Scope\nOnly when idle.\n\nRead the indicator."
    chunk.page = 3
    assert structured_passage(doc, chunk) == "Only when idle.\n\nRead the indicator."
    chunk.source_document_id = "other-page"
    assert structured_passage(doc, chunk) == chunk.text
    doc.content = "# A\nFirst | Unit\nBlue | mm\n# B\nSecond | Unit\nBlue | mm"
    chunk.page, chunk.source_document_id, chunk.text = None, "", "Blue | mm"
    assert structured_passage(doc, chunk) == chunk.text


def test_named_instruction_uses_accessible_title_and_preserves_equipment(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        user = db.scalar(select(User))
        target = document(db, kb, title="Records QA-MET-14", domain="nontechnical",
                          category="general", equipment=[], site="", applicability="company-wide")
        document(db, kb, title="Instrument records", category="transmitters")
        model(monkeypatch, decision(domain="technical", categories=["transmitters"],
              equipment=[], scope="unresolved", context_action="clear", intent_target="document",
              document_references=["QA-MET-14"], retrieval_query="instrument range definition"))
        docs, scope, _ = asyncio.run(route_documents(db, user, CFG, [
            {"role": "user", "content": "According to QA-MET-14, how is instrument range defined?"}
        ], kb_ids=[kb]))
        assert [d.id for d in docs] == [target.id] and not scope["blocked_scope"]
        assert extract_tags("In ACME-OP-12345 compare P-4310 A/B to V-8301") == ["P-4310 A", "P-4310 B", "V-8301"]


def test_certificate_content_locator_keeps_original_grants(admin_client):
    kb = library(admin_client)
    with DB() as db:
        tagged = document(db, kb, text="Certificate 430/83.02", source="permitted",
                          attributes={"catalog_entry": {"document_ids": ["permitted", "restricted"]}})
        other = document(db, kb, text="Certificate 430/83.02", source="restricted",
                         attributes={"catalog_entry": {"document_ids": ["restricted"]}})
        scope = {"_document_references": ["430/83.02"], "_source_documents": {
            tagged.id: ["permitted"], other.id: [],
        }}
        assert resolve_document_references(db, [other, tagged], scope) == [tagged]
        assert scope["_source_documents"][tagged.id] == ["permitted"]
        assert len(scope["_reference_chunks"]) == 1
        scope["_document_references"] = ["does not exist"]
        assert resolve_document_references(db, [other, tagged], scope) == []
        assert scope["unlocated_references"] == ["does not exist"]
        missing = named_source_limitation(scope)
        scope["_document_references"] = ["430/83.0"]
        assert resolve_document_references(db, [tagged], scope) == []
        assert scope["unlocated_references"] == ["430/83.0"]
        scope["unlocated_references"] = []
        assert len({missing, named_source_limitation(scope), named_source_limitation(scope, ["chunk search"])}) == 3


def test_original_title_is_resolved_without_granting_adjacent_source(admin_client):
    kb = library(admin_client)
    left, right = ("doc_" + ch * 24 for ch in "ab")
    with DB() as db:
        packed = document(db, kb, source=left, text="3 kg", attributes={"catalog_entry": {"document_ids": [left, right]}},
                          content=f"Source: QA-42 Rev A | page 2 | {left}\n3 kg\nSource: QA-42 Rev B | page 3 | {right}\n8 kg")
        scope = {"_document_references": ["QA-42 Rev A"], "_source_documents": {packed.id: [left, right]}}
        assert resolve_document_references(db, [packed], scope) == [packed]
        assert scope["_source_documents"][packed.id] == [left]
        scope["_document_references"] = ["QA-42 Rev B"]
        assert resolve_document_references(db, [packed], scope) == []


def test_final_numbering_remaps_other_uses_of_same_source():
    result = {"sources": [{"number": 7, "chunk_id": "a"}, {"number": 12, "chunk_id": "b"}],
              "indexed_drawing": {"source": 12, "reference": "F:00420"},
              "procedure_check": {"applicability": [{"source": 7, "quote": "only when idle"}]},
              "operating_phase_evidence": {"passages": [12, 14]}}
    final = answers.number_final_sources(result)
    assert [(s["chunk_id"], s["number"]) for s in final["sources"]] == [("a", 1), ("b", 2)]
    assert final["indexed_drawing"] == {"source": 2, "reference": "F:00420"}
    assert final["procedure_check"]["applicability"][0]["source"] == 1
    assert final["operating_phase_evidence"]["passages"] == [2]
    assert result["sources"][0]["number"] == 7
    assert public_source({"number": 2, "text": "row\n" * 800, "excerpt": "row"})["content"] == "row\n" * 800


def test_comparison_hints_keep_the_printed_context_and_respect_unit_dimensions():
    rows = [{"number": 1, "text": "Listed: 3/8 in. Exception: maximum 8 mm. Pressure: 8 MPa. Time: 40 min."},
            {"number": 2, "text": "Setpoint 30 °C or 86 °F. Error range 1,002 mm. Rate: 6 mm/s."}]
    first, second = comparable_passages(rows, {1, 2})
    assert first["unit_comparisons"] == {"3/8 in.": "9.525 mm", "8 mm": "8 mm"}
    assert second["unit_comparisons"] == {"30 °C": "30 °C", "86 °F": "30 °C"}
    assert first["excerpts"] == [rows[0]["text"]]
    assert comparable_passages(rows, set()) == []


def test_comparison_hints_preserve_mixed_fractions_and_persian_units():
    text = "Notes: -1 1/2 inches, −۱\t۱/۲ اینچ, ۳۸٫۱ میلی‌متر. Unclear: 3-1/2 in., 1e-3 mm, ۱٬۰۰۰ mm."
    hints = comparable_passages([{"number": 1, "text": text}], {1})
    assert hints[0]["unit_comparisons"] == {
        "-1 1/2 inches": "-38.1 mm", "−۱\t۱/۲ اینچ": "-38.1 mm", "۳۸٫۱ میلی‌متر": "38.1 mm",
    }


def test_equivalent_units_and_conflicting_limits_reach_the_quantitative_reviewer(monkeypatch):
    results = iter([["Two translations give different maximum weights."], [], []])
    seen = []
    async def verify(provider, messages, **kwargs):
        seen.append(messages)
        issues = next(results)
        return json.dumps({"supported": not issues, "issues": issues})

    drafts = iter(["The limit is 2 kg [1].", "The readings conflict: 2 kg and 3000 g [1]."])
    async def stream(provider, messages):
        yield next(drafts)

    async def run():
        src = {"number": 1, "text": "Version A: 2 kg maximum. Version B: 3000 g maximum.",
               "site": "", "title": "Limits", "page": 7}
        attrs = {}
        text = "".join([p async for p in answers.checked_answer(stream, {}, [{"role": "user", "content": "Limit?"}],
                                                                 [src], [], {}, attrs)])
        return text, attrs
    monkeypatch.setattr(answers, "complete", verify)
    assert asyncio.run(run()) == ("The readings conflict: 2 kg and 3000 g [1].", {"answer_review": "corrected"})
    assert json.loads(seen[0][1]["content"])["cited_measurements"][0]["unit_comparisons"]["2 kg"] == "2000 g"


@pytest.mark.parametrize("second_quote", ["Version B: 3000 g", "Version B: 3500 g"])
def test_unresolved_comparison_surfaces_only_exact_quoted_alternatives(monkeypatch, second_quote):
    source = {"number": 1, "site": "", "page": 2, "title": "Limits",
              "text": "Version A: 2 kg maximum. Version B: 3000 g maximum."}
    verdict = {"supported": False, "issues": ["The two limits differ."], "readings": [
        {"source": 1, "quote": "Version A: 2 kg"}, {"source": 1, "quote": second_quote},
        {"source": 9, "quote": "Version B: 3000 g"},
    ]}
    monkeypatch.setattr(answers, "complete", AsyncMock(return_value=json.dumps(verdict)))

    async def stream(provider, messages):
        yield "The limit is 2 kg [1]."

    async def read():
        attributes = {}
        parts = [s async for s in answers.checked_answer(stream, {}, [{"role": "user", "content": "Limit?"}],
                                                          [source], [], {}, attributes)]
        assert attributes["answer_review"] == "unsupported"
        return "".join(parts)
    text = asyncio.run(read())
    if second_quote in source["text"]:
        assert second_quote in text and "Version A: 2 kg" in text and text.count("[1]") == 2
    else:
        assert text == answers.UNSUPPORTED_ANSWER


@pytest.mark.parametrize("first,verdicts", [
    ("10 kg is allowed [1]", [("false", ["The upper bound is 3 kg, not 10 kg."]), ("true", [])]),
    ("3 kg [7]", [("true", [])]),
])
def test_incorrect_draft_or_citation_is_replaced_before_delivery(monkeypatch, first, verdicts):
    model_review = AsyncMock(side_effect=[json.dumps({"supported": value == "true", "issues": issues})
                                          for value, issues in verdicts])
    monkeypatch.setattr(answers, "complete", model_review)
    drafts = iter([first, "3 kg [۱]"])

    async def stream(provider, messages):
        yield next(drafts)

    async def read():
        attributes = {}
        source = {"number": 1, "site": "", "page": 2, "title": "Limits", "text": "Blue: maximum 3 kg."}
        text = [part async for part in answers.checked_answer(stream, {}, [{"role": "user", "content": "Limit?"}],
                                                               [source], [], {}, attributes)]
        return "".join(text), attributes
    assert asyncio.run(read()) == ("3 kg [1]", {"answer_review": "corrected"})


@pytest.mark.parametrize("second_truncated", [True, False])
def test_source_backed_stream_retries_a_length_limit_without_releasing_partial_text(monkeypatch, second_truncated):
    source = {"number": 1, "title": "Inventory", "page": 3, "site": "", "text": "Quantity: 4."}
    calls = []

    async def stream(provider, messages):
        calls.append(messages)
        if len(calls) == 1 or second_truncated:
            yield "Incomplete discarded draft"
            raise OutputLengthLimit()
        yield "4 [1]"

    monkeypatch.setattr(answers, "complete", AsyncMock(return_value='{"supported":true,"issues":[]}'))

    async def read():
        attributes = {}
        messages = [{"role": "system", "content": "Use the evidence."}, {"role": "user", "content": "How many?"}]
        result = "".join([p async for p in answers.checked_answer(stream, {}, messages, [source], [], {}, attributes)])
        return result, attributes["answer_review"]

    result, review = asyncio.run(read())
    assert len(calls) == 2 and "short answer" in calls[1][0]["content"]
    assert "Incomplete discarded draft" not in result
    assert review == ("length_limited" if second_truncated else "corrected")
    if not second_truncated:
        assert result == "4 [1]"
