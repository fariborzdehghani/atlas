import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import DB, User
from app.domain.gateway.routing import extract_tags
from app.ingestion import split_text
from app.modules.router import named_file, source_references
from app.research_trace import number_final_sources, public_source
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


@pytest.mark.parametrize("filename,reference", [
    ("Minutes/Minutes of the safety committee-317.docx", "Minutes 317"),
    ("Minutes/Minutes of the safety committee-317.docx", "Minutes #317"),
    ("Policies/Policy for travel and expenses 42.pdf", "Policy 42"),
    ("Policies/Policy for travel and expenses 42.pdf", "Policy No. 42"),
    ("بایگانی/صورتجلسه کمیته تدارکات-328.docx", "صورتجلسه ۳۲۸"),
    ("بایگانی/صورتجلسه کمیته تدارکات-328.docx", "صورتجلسه شمارهٔ ۳۲۸"),
    ("بایگانی/صورتجلسه کمیته تدارکات-328.docx", "صورتجلسه شمارۀ ٣٢٨"),
])
def test_numbered_document_reference_allows_words_between_title_and_number(filename, reference):
    assert named_file({"filename": filename}, reference)
    assert not named_file({"filename": "Other/Appendix " + reference.split()[-1] + ".docx"}, reference)
    assert not named_file({"filename": filename.replace(".", "1.")}, reference)
    assert not named_file({"filename": filename.replace(".", "-1.")}, reference)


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
    final = number_final_sources(result)
    assert [(s["chunk_id"], s["number"]) for s in final["sources"]] == [("a", 1), ("b", 2)]
    assert final["indexed_drawing"] == {"source": 2, "reference": "F:00420"}
    assert final["procedure_check"]["applicability"][0]["source"] == 1
    assert final["operating_phase_evidence"]["passages"] == [2]
    assert result["sources"][0]["number"] == 7
    assert public_source({"number": 2, "text": "row\n" * 800, "excerpt": "row"})["content"] == "row\n" * 800
