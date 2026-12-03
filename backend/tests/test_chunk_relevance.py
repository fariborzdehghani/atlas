import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.db import Chunk
from app.providers import ProviderError
from app.retrieval import relevant_chunks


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
