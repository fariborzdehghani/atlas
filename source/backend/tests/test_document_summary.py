import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.db import Chunk, DB
from app.retrieval import resolve_document_references, summarize_named_documents
from tests.test_application import provider_config
from tests.test_v5_native import CFG, PROVIDER, decision, document, library, model


REFERENCE = "صورتجلسه شمارهٔ ۳۲۸"
QUESTION = f"{REFERENCE} را خلاصه کن"
TITLE = "صورتجلسه کمیته تدارکات-328.docx"
PASSAGES = ["نخست برنامهٔ خرید تصویب شد.", "سپس گزارش هزینه بررسی شد.", "در پایان مسئول پیگیری تعیین شد."]


def route_to_reference(monkeypatch):
    return model(monkeypatch, decision(domain="nontechnical", categories=[], equipment=[], scope="general",
                                      context_action="clear", intent_target="document", document_references=[REFERENCE]))


def forbid_search(monkeypatch):
    forbidden = AsyncMock(side_effect=AssertionError("The named summary should use document order"))
    monkeypatch.setattr("app.native_agent.complete_with_tools", forbidden)
    monkeypatch.setattr("app.retrieval.embed", forbidden)


def add_sections(db, kb, title, passages):
    doc = document(db, kb, title=title, filename=title, text=passages[0], domain="nontechnical",
                   category="general", equipment=[], site="", applicability="company-wide")
    for index in reversed(range(1, len(passages))):
        db.add(Chunk(document_id=doc.id, text=passages[index], ordinal=index))
    db.commit()
    return doc


def test_numbered_summary_uses_all_passages_in_order(admin_client, monkeypatch):
    kb = library(admin_client)
    cfg = provider_config(admin_client)
    cfg["top_k"] = 1
    assert admin_client.put("/api/admin/settings", json=cfg).status_code == 200
    route_to_reference(monkeypatch)
    forbid_search(monkeypatch)
    with DB() as db:
        target = add_sections(db, kb, TITLE, PASSAGES).id
        add_sections(db, kb, TITLE.replace("328", "1328"), ["صورتجلسهٔ دیگری است."])

    async def answer(provider, messages):
        system = messages[0]["content"]
        order = [system.index(item) for item in PASSAGES]
        assert order == sorted(order)
        assert "صورتجلسهٔ دیگری است" not in system
        yield "برنامهٔ خرید تصویب شد [1]. گزارش هزینه بررسی شد [2]. مسئول پیگیری تعیین شد [3]."

    monkeypatch.setattr("app.main.stream", answer)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={
        "message": QUESTION, "kb_ids": [kb],
    })
    assert "event: done" in response.text
    message = admin_client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert message["attributes"]["status"] == "complete"
    assert [source["document_id"] for source in message["attributes"]["sources"]] == [target] * 3


@pytest.mark.parametrize("ambiguous, expected", [(False, "پیدا نشد"), (True, "چند سند")])
def test_unresolved_summary_stops_after_the_route(admin_client, monkeypatch, ambiguous, expected):
    kb = library(admin_client)
    cfg = provider_config(admin_client)
    assert admin_client.put("/api/admin/settings", json=cfg).status_code == 200
    router = route_to_reference(monkeypatch)
    forbid_search(monkeypatch)
    forbidden = AsyncMock(side_effect=AssertionError("An unresolved reference cannot produce a summary"))
    monkeypatch.setattr("app.main.stream", forbidden)
    with DB() as db:
        add_sections(db, kb, TITLE.replace("328", "1328"), [f"در {REFERENCE} به این موضوع اشاره شده است."])
        if ambiguous:
            add_sections(db, kb, TITLE, ["تصویب برنامهٔ خرید."])
            add_sections(db, kb, "صورتجلسه کمیته مالی-328.docx", ["تصویب گزارش مالی."])

    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={
        "message": QUESTION, "kb_ids": [kb],
    })
    assert "event: done" in response.text
    message = admin_client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert expected in message["content"]
    assert not message["attributes"]["sources"]
    forbidden.assert_not_called()
    router.assert_awaited_once()


def test_long_summary_condenses_ordered_windows_into_citable_excerpts(admin_client, monkeypatch):
    kb = library(admin_client)
    passages = [item + " شرح جلسه و پیگیری مصوبات. " * 3 for item in PASSAGES]
    monkeypatch.setattr("app.retrieval.SUMMARY_BATCH_CHARS", 120)
    visited = []

    async def select_excerpt(provider, messages, **kwargs):
        [passage] = json.loads(messages[-1]["content"])["passages"]
        quote = passage.partition(".")[0] + "."
        visited.append(quote)
        return json.dumps({"excerpts": [{"passage": 0, "quote": quote}]})

    monkeypatch.setattr("app.retrieval.complete", select_excerpt)
    budget = 180
    with DB() as db:
        doc = add_sections(db, kb, TITLE, passages)
        scope = {"_document_summary": True, "_document_references": [REFERENCE]}
        result = asyncio.run(summarize_named_documents(db, {**CFG, "context_chars": budget}, PROVIDER,
                                                       QUESTION, [doc], scope, "semantic-v5"))
    assert visited == PASSAGES
    assert result["complete"] and [item["text"] for item in result["sources"]] == PASSAGES
    assert len({source["chunk_id"] for source in result["sources"]}) == 3
    assert sum(len(source["text"]) for source in result["sources"]) <= budget


def test_numbered_summary_of_packed_file_obeys_original_grants(admin_client):
    kb = library(admin_client)
    original_id = "doc_" + "a" * 24
    other_id = "doc_" + "b" * 24
    with DB() as db:
        doc = document(db, kb, text=PASSAGES[0], source=original_id, title="بایگانی صورتجلسات",
                       content=f"Source: {TITLE} | page 1 | {original_id}\n{PASSAGES[0]}\n"
                               f"Source: {TITLE} | page 1 | {other_id}\nیادداشت دسترسی‌محدود",
                       attributes={"catalog_entry": {"document_ids": [original_id, other_id]}})
        db.add(Chunk(document_id=doc.id, text="یادداشت دسترسی‌محدود", ordinal=1, source_document_id=other_id))
        db.commit()
        scope = {"_document_summary": True, "_document_references": [REFERENCE],
                 "_source_documents": {doc.id: [original_id]}}
        resolved = resolve_document_references(db, [doc], scope)
        result = asyncio.run(summarize_named_documents(db, CFG, PROVIDER, QUESTION, resolved, scope, "semantic-v5"))
    assert result["complete"] and [item["text"] for item in result["sources"]] == PASSAGES[:1]
