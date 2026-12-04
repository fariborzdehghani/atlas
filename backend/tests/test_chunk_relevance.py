import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import httpx
from sqlalchemy import select

from app import retrieval
from app.db import Chunk, DB
from app.providers import ProviderError
from app.retrieval import relevant_chunks
from tests.test_v5_native import CFG, document, library


def candidates():
    chunks = [
        Chunk(id="a", document_id="file", source_document_id="manual", page=6,
              text="Axial inlet nozzle; upward discharge."),
        Chunk(id="b", document_id="other", source_document_id="purchase", page=2,
              text="P-3003 procurement and spare motor quantities."),
        Chunk(id="c", document_id="copy", source_document_id="manual", page=6,
              text="Axial inlet nozzle;  upward discharge."),
        Chunk(id="d", document_id="other", source_document_id="shared", page=4,
              text="Nozzle orientation requirements apply to P-3003."),
    ]
    docs = {key: SimpleNamespace(title=key) for key in ("file", "other", "copy")}
    return chunks, docs


def test_relevance_filters_chunks_and_duplicates_without_filling_top_k(monkeypatch):
    chunks, docs = candidates()
    model = AsyncMock(return_value='{"relevant_indexes":[3,0]}')
    monkeypatch.setattr("app.retrieval.pick", lambda *args: {"id": "test"})
    monkeypatch.setattr("app.retrieval.complete", model)
    ranked = [1, 0, 2, 3]
    result = asyncio.run(relevant_chunks({}, "P-3003 nozzle orientation", chunks,
                                        ranked, docs, {"equipment": ["P-3003"]}))
    assert result == [0, 3]  # Dense order remains intact; a shared source may qualify.
    assert ranked == [1, 0, 2, 3]
    payload = json.loads(model.await_args.args[1][1]["content"])
    assert [row["index"] for row in payload["chunks"]] == [1, 0, 3]
    assert payload["chunks"][1]["text"] == chunks[0].text


@pytest.mark.parametrize("selection", [[999], [True], [0, 0], "all"])
def test_relevance_rejects_invented_or_malformed_selections(monkeypatch, selection):
    chunks, docs = candidates()
    monkeypatch.setattr("app.retrieval.pick", lambda *args: {"id": "test"})
    monkeypatch.setattr("app.retrieval.complete", AsyncMock(
        return_value=json.dumps({"relevant_indexes": selection})))
    with pytest.raises(ProviderError):
        asyncio.run(relevant_chunks({}, "nozzle", chunks, [0, 1], docs, {}))


def test_no_relevant_chunks_returns_no_sources(monkeypatch):
    chunks, docs = candidates()
    monkeypatch.setattr("app.retrieval.pick", lambda *args: {"id": "test"})
    monkeypatch.setattr("app.retrieval.complete", AsyncMock(return_value='{"relevant_indexes":[]}'))
    assert asyncio.run(relevant_chunks({}, "unrelated topic", chunks, [0, 1], docs, {})) == []


@pytest.mark.parametrize("count,returned", [(11, 11), (20, 20), (35, 20)])
def test_chat_batch_fills_with_distinct_scoped_passages_before_trimming(monkeypatch, count, returned):
    docs = [object(), object()]
    passages = [dict(chunk_id=str(i), document_id="doc", page=None, text=f"Record {i}. " * 60)
                for i in range(count)]

    async def search(db, cfg, question, documents, scope, *, exclude, **kwargs):
        assert cfg["candidate_k"] >= 40
        matched = passages[:4] if len(documents) == 1 else passages
        return [s for s in matched if s["chunk_id"] not in exclude], "verified"

    monkeypatch.setattr(retrieval, "search_chunks", search)
    cfg = retrieval.chat_retrieval_config({**CFG, "top_k": 20, "candidate_k": 12})
    batch, mode = asyncio.run(retrieval.search_chat_chunks(
        None, cfg, "Find the records", docs, {}, preferred=docs[:1], allowance=1000,
    ))
    assert mode == "verified" and len(batch) == returned
    assert len({s["chunk_id"] for s in batch}) == returned
    assert sum(len(s["text"]) for s in batch) <= 1000
    assert all(s["text"] and s["context_truncated"] for s in batch)


@pytest.mark.parametrize("question,anchor,answer", [
    ("When do employees submit expenses?", "The expense policy applies to all staff.",
     "Employees must submit expense claims within ten working days."),
    ("When does the supply agreement end?", "Both parties signed the supply agreement.",
     "The supply agreement ends on 30 September 2027."),
    ("What is the first step when cleaning the filter?", "Filter cleaning: prepare the work area.",
     "Before removing the cover, isolate the filter from the process."),
])
def test_dense_search_ranks_adjacent_evidence_within_the_same_original(
    admin_client, monkeypatch, question, anchor, answer,
):
    kb = library(admin_client)
    embedding = {"id": "embeddings", "kind": "embedding", "base_url": "http://embed.invalid/v1",
                 "model": "google/gemini-embedding-2"}
    cfg = {**CFG, "providers": [*CFG["providers"], embedding], "embedding_provider_id": embedding["id"],
           "qdrant_url": "http://vectors.invalid", "hybrid": False, "candidate_k": 2, "top_k": 1}
    collection = retrieval.vector_collection(embedding)
    original_client = httpx.AsyncClient
    embeddings = AsyncMock(return_value=[[1., 0.]])
    monkeypatch.setattr(retrieval, "embed", embeddings)

    async def rank(provider, messages, **kwargs):
        payload = json.loads(messages[-1]["content"])
        assert payload["question"] == question
        candidates = {item["text"]: item["index"] for item in payload["chunks"]}
        assert candidates.keys() == {anchor, answer, "General reference from another file."}
        return json.dumps({"relevant_indexes": [candidates[answer], candidates[anchor]]})

    monkeypatch.setattr(retrieval, "complete", rank)
    with DB() as db:
        first = document(db, kb, text=answer, source="allowed", attributes={
            "vector_collection": collection, "catalog_entry": {"document_ids": ["allowed", "other"]},
        })
        first_anchor = Chunk(document_id=first.id, source_document_id="allowed", ordinal=1,
                             text=anchor, search_text=anchor)
        db.add_all([first_anchor, Chunk(document_id=first.id, source_document_id="other", ordinal=2,
                                        text="A different original.", search_text="other")])
        second = document(db, kb, text="General reference from another file.", attributes={
            "vector_collection": collection,
        })
        second_anchor = db.scalar(select(Chunk).where(Chunk.document_id == second.id))
        db.commit()

        def vectors(request):
            return httpx.Response(200, json={"result": {"points": [
                {"id": first_anchor.id, "payload": {"document_id": first.id}},
                {"id": second_anchor.id, "payload": {"document_id": second.id}},
            ]}})

        monkeypatch.setattr(retrieval.httpx, "AsyncClient", lambda **kwargs: original_client(
            transport=httpx.MockTransport(vectors), **kwargs,
        ))
        sources, _ = asyncio.run(retrieval.search_chunks(
            db, cfg, question, [first, second], {"_source_documents": {first.id: ["allowed"]}},
        ))
        assert [(row["text"], row["score_kind"], row["source_document_id"]) for row in sources] == [
            (answer, "adjacent_passage", "allowed"),
        ]
        embeddings.assert_awaited_once_with(embedding, [f"task: question answering | query: {question}"])


def test_tank_pressure_excludes_ratings_that_only_name_auxiliary_equipment(monkeypatch):
    chunks = [
        Chunk(document_id="file", text=(
            "Ambient heated vaporizer\nMaximum working pressure: 20 barg.\n"
            "Piping and connections\nMaximum working pressure: 15 barg."
        )),
        Chunk(document_id="file", text="The tank can be filled up to its permitted pressure."),
        Chunk(document_id="file", text="Closing the vaporizer bypass changes the tank pressure."),
    ]
    docs = {"file": SimpleNamespace(title="Tank Presentation for Customer")}
    model = AsyncMock(side_effect=['{"relevant_indexes":[1,2]}', '{"relevant_indexes":[0]}'])
    monkeypatch.setattr("app.retrieval.pick", lambda *args: {"id": "test"})
    monkeypatch.setattr("app.retrieval.complete", model)
    assert asyncio.run(relevant_chunks(
        {}, "tank operating pressure", chunks, [0, 1, 2], docs, {},
    )) == [1, 2]
    assert asyncio.run(relevant_chunks(
        {}, "tank vaporizer working pressure", chunks, [0], docs, {},
    )) == [0]
