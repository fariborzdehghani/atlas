import asyncio
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pptx import Presentation

from app.studio.jobs import process_one
from app.studio.research import CONTEXT_LIMIT, CONTEXT_RESERVE, Research, Topic, budgeted_completion
from app.providers import ProviderError
from tests.test_application import create_kb, provider_config, upload
from tests.test_studio import approve_draft, job_event

pytestmark = pytest.mark.usefixtures("studio_enabled")


def test_extraction_retries_when_no_finding_preserves_its_printed_numbers():
    original = "The specified operating temperature is 111,4 °C."
    returned = {"passage": 1, "excerpt": 1, "topics": [0], "statement": "P-1501 operates at 111.4 °C."}
    repair = {**returned, "statement": "The operating temperature is 111,4 °C."}
    call = AsyncMock(side_effect=[
        json.dumps({"findings": [returned]}), json.dumps({"findings": [repair]}),
    ])
    research = Research(None, None, {}, {}, call, {"kind": "slides"}, [
        {"role": "user", "content": "Make a slide about P-1501."},
    ], [], AsyncMock())
    research.topics = [Topic(title="Operating conditions", query="P-1501 operating conditions")]
    asyncio.run(research.extract([{
        "chunk_id": "source", "document_id": "manual", "title": "Test report",
        "page": 2, "text": original,
    }], [0]))

    assert call.await_count == 2
    assert [finding.statement for finding in research.findings.values()] == [repair["statement"]]
    assert research.issues["rejected finding"] == 1


def test_persian_slide_extraction_rewrites_english_source_prose():
    source = "The specified operating temperature is 111,4 °C."
    english = {"passage": 1, "excerpt": 1, "topics": [0], "statement": source, "heading": "Operating temperature"}
    persian = {**english, "statement": "دمای کارکرد تعیین‌شده 111,4 درجه سانتی‌گراد است."}
    call = AsyncMock(side_effect=[json.dumps({"findings": [item]}) for item in (english, persian)])
    research = Research(None, None, {}, {}, call, {"kind": "slides"}, [
        {"role": "user", "content": "یه اسلاید درباره پمپ بساز"},
    ], [], AsyncMock(), slide_language="fa")
    research.topics = [Topic(title="دمای کارکرد", query="pump operating temperature")]
    asyncio.run(research.extract([{
        "chunk_id": "source", "document_id": "manual", "title": "Test report",
        "page": 2, "text": source,
    }], [0]))
    finding, = research.findings.values()
    assert call.await_count == 2 and finding.statement == persian["statement"]
    assert not finding.heading and finding.source.text == source


@pytest.mark.parametrize(("subject", "aspects", "count", "repair"), [
    ("Pump P-1501", ("Purpose", "Specifications", "Installation", "Operation", "Monitoring", "Maintenance"),
     8, None),
    ("Records retention", ("Record ownership", "Archiving", "Disposal"), 5, "fresh"),
    ("Quality review", ("Preparation", "Review", "Approval"), 5, "slow"),
])
def test_researched_deck_uses_evidence_beyond_first_pages(admin_client, monkeypatch, subject, aspects, count, repair):
    client = admin_client
    provider_config(client)
    kb = create_kb(client)
    doc_id = upload(client, kb, text="Research source fixture")
    queries = []
    prompt_sizes = []
    supplied = {}
    read_pages = []
    drafts = []
    active_searches = peak_searches = 0
    forged = "This statement is absent from all sources."

    async def route(db, user, cfg, history, kb_ids):
        from app.auth import documents_for
        assert kb_ids == [kb]
        return documents_for(db, user, kb_ids, document_ids={doc_id}), {
            "_retrieval_query": subject, "_source_documents": {doc_id: ["original"]},
        }, "test"

    async def search(db, cfg, question, docs, scope, *, query, exclude, continuation, review_relevance=True):
        nonlocal active_searches, peak_searches
        assert [doc.id for doc in docs] == [doc_id]
        assert scope["_source_documents"] == {doc_id: ["original"]}
        assert continuation and subject in query
        assert not review_relevance  # Extraction reviews relevance once, against the authorized passages.
        active_searches += 1
        peak_searches = max(peak_searches, active_searches)
        await asyncio.sleep(0)
        active_searches -= 1
        aspect = next(a for a in aspects if a in query)
        queries.append(aspect)
        number = queries.count(aspect)
        if number > 2:
            return [], "test"
        ordinal = aspects.index(aspect) * 2 + number
        key = f"chunk-{ordinal}"
        if number == 2:
            assert f"chunk-{ordinal - 1}" in exclude
        fact_count = (14 if repair else 1) if number == 1 else 16
        facts = [f"{aspect} uses a documented review step {ordinal}{i}." for i in range(fact_count)]
        # The supported facts appear beyond the first window of each passage.
        # Across topics the original passages exceed even the full model budget.
        body = "Additional material for the request. " * 4500 + "\n".join(facts)
        read_pages.append(body)
        supplied.update({fact: aspect for fact in facts})
        return [{
            "chunk_id": key, "document_id": doc_id, "source_document_id": "original",
            "title": "Reference", "text": body[:3000], "content": body, "page": ordinal,
        }], "test"

    async def model(provider, messages, *, max_tokens, **options):
        prompt_sizes.append(sum(24 + len(message["content"].encode("utf-8")) for message in messages) + max_tokens)
        inputs = json.loads(messages[1]["content"])
        if "format" in inputs:
            result = {"topics": [{"title": aspect, "query": aspect, "follow_up": f"{aspect} reference guide"}
                                 for aspect in aspects]}
        elif "passages" in inputs:
            facts = [
                {"passage": row["number"], "statement": fact, "topics": [aspects.index(aspect)],
                 **({"excerpt": index} if fact == excerpt else {"quote": fact})}
                for row in inputs["passages"] for index, excerpt in enumerate(row["excerpts"], 1)
                for fact, aspect in supplied.items() if fact in excerpt
            ]
            result = {"findings": [*facts, {"passage": 1, "quote": forged, "statement": forged, "topics": [0]}]}
        elif "findings" in inputs:
            assert all(item["statement"] != forged for item in inputs["findings"])
            if repair == "fresh" and len(queries) == len(aspects):
                return '{"slides":[{"title":"Unknown finding","findings":["E999"]}]}'
            pools = [[item["id"] for item in inputs["findings"] if index in item["topics"]]
                     for index in range(len(aspects))]
            slots = []
            for index in range(count - 1):
                topic = index % len(aspects)
                candidates = [pools[topic].pop() for _ in range(2)]
                slots.append({"title": f"{aspects[topic]} review {index + 1}", "findings": candidates, "topic": topic})
            result = {"slides": slots}
        else:
            evidence = {row["id"]: row["text"] for row in inputs["evidence"]}
            drafts.append(set(evidence))
            if repair == "slow":
                await asyncio.sleep(5)
            ready = repair != "fresh" or len(queries) > len(aspects)
            result = {"title": subject, "language": "en", "subtitle": "Documented reference and review",
                      "sections": [
                          {"title": slide["title"],
                           "lines": [{"text": evidence[key], "source": key}
                                     for key in (slide["findings"] if ready else slide["findings"][:2])]}
                          for slide in inputs["assigned_slides"]
                      ]}
        return json.dumps(result)

    monkeypatch.setattr("app.studio.research.route_documents", route)
    monkeypatch.setattr("app.studio.research.search_chunks", search)
    monkeypatch.setattr("app.studio.jobs.complete", model)
    if repair == "slow":
        monkeypatch.setattr("app.studio.research.DECK_DESIGN_SECONDS", 0.2)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": f"Make {count} slides about {subject} in English", "artifact": "slides", "kb_ids": [kb],
    }))
    endpoint = f'/api/studio/{job["id"]}'
    assert asyncio.run(process_one())
    result = client.get(endpoint).json()
    assert result["status"] == "review", result
    assert result["slide_count"] == count
    assert len(result["draft"]["sections"]) == count - 1
    assert all(len(section["lines"]) >= 5 and all(line["source"] for line in section["lines"])
               for section in result["draft"]["sections"])
    points = [line["source"] for section in result["draft"]["sections"] for line in section["lines"]]
    assert len(set(points)) == len(points)
    assert sum(len(page.split()) for page in read_pages) > CONTEXT_LIMIT
    assert max(prompt_sizes) + CONTEXT_RESERVE < CONTEXT_LIMIT
    assert 1 < peak_searches <= 3
    if repair == "slow":
        assert len(queries) == len(aspects)
        assert not result.get("error")
    else:
        assert len(queries) > len(aspects)
    if repair == "fresh":
        assert drafts[-1] - drafts[0]
    result = approve_draft(client, endpoint)
    assert result["slide_count"] == count
    assert sum(file["preview"] for file in result["files"]) == count
    deck = Presentation(io.BytesIO(client.get(endpoint + "/files/presentation.pptx").content))
    assert len(deck.slides) == count
    for slide in list(deck.slides)[1:]:
        visible = " ".join(shape.text for shape in slide.shapes if shape.has_text_frame)
        assert visible.count("documented review step") >= 5


def test_model_context_ceiling_includes_response_and_framing():
    async def unused(*args, **kwargs):
        pytest.fail("An oversized prompt was sent to the provider")

    messages = [{"role": "user", "content": "ا" * 28_000}]
    with pytest.raises(ProviderError):
        asyncio.run(budgeted_completion(unused, {}, messages, json_mode=True, max_tokens=5000))


def test_agent_report_research_recovers_an_uncovered_topic(admin_client, monkeypatch):
    from app.auth import documents_for

    client = admin_client
    provider_config(client)
    kb = create_kb(client)
    doc_id = upload(client, kb, text="Service policy")
    statement = "The request owner records the approval before renewing access."
    searches = []

    async def route(db, user, cfg, history, kb_ids):
        return documents_for(db, user, kb_ids, document_ids={doc_id}), {}, "test"

    async def search(db, cfg, question, docs, scope, *, query, exclude, continuation):
        searches.append(query)
        return [{
            "chunk_id": f"chunk-{len(searches)}", "document_id": doc_id,
            "title": "Service policy", "page": len(searches),
            "text": "The early passage concerns an unrelated policy." if len(searches) == 1 else statement,
        }], "test"

    async def model(provider, messages, **options):
        inputs = json.loads(messages[1]["content"])
        if "format" in inputs:
            assert inputs["format"] == "report"
            return json.dumps({"topics": [{"title": "Renewal approval", "query": "service access renewal"}]})
        if "passages" in inputs:
            if len(searches) == 1:
                return '{"findings":[]}'
            return json.dumps({"findings": [{"passage": 1, "excerpt": 1, "statement": statement, "topics": [0]}]})
        source = inputs["evidence"][0]
        assert source["text"] == statement
        return json.dumps({"title": "Access renewal", "language": "en", "sections": [
            {"title": "Approval", "lines": [{"text": statement, "quote": statement, "source": source["id"]}]},
        ]})

    monkeypatch.setattr("app.studio.research.route_documents", route)
    monkeypatch.setattr("app.studio.research.search_chunks", search)
    monkeypatch.setattr("app.studio.research.asset_actions", AsyncMock(return_value={}))
    monkeypatch.setattr("app.studio.jobs.complete", model)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Write a report about access renewal", "artifact": "report", "mode": "agent", "kb_ids": [kb],
    }))
    endpoint = f'/api/studio/{job["id"]}'
    assert asyncio.run(process_one())
    result = client.get(endpoint).json()
    assert result["status"] == "review", result
    assert len(searches) == 2
    assert result["draft"]["sections"][0]["lines"][0]["source"]
    assert not result.get("coverage_gaps")


def test_studio_exposes_source_gaps_without_approving_an_empty_deck(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    monkeypatch.setattr("app.studio.research.route_documents", AsyncMock(return_value=([], {}, "test")))
    monkeypatch.setattr("app.studio.jobs.complete", AsyncMock(return_value=json.dumps({
        "topics": [{"title": "Calibration records", "query": "calibration records"}],
    })))
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Make four slides about calibration records in English", "artifact": "slides",
    }))
    endpoint = f'/api/studio/{job["id"]}'
    assert asyncio.run(process_one())
    result = client.get(endpoint).json()
    assert result["status"] == "error"
    assert result["coverage_gaps"] == ["Calibration records"]
    assert client.post(endpoint + "/approve", json={"version": "v1"}).status_code == 409
    assert client.get(endpoint + "/files/presentation.pptx").status_code == 404


def test_studio_reads_attachable_evidence_when_library_scope_is_unresolved(monkeypatch):
    attached = SimpleNamespace(id="authorized-attachment", title="Risk procedure")
    route = AsyncMock(return_value=([], {"blocked_scope": True}, "semantic-v5"))
    monkeypatch.setattr("app.studio.research.route_documents", route)
    read = AsyncMock()
    research = Research(None, None, {}, {}, None, {"knowledge": True, "kind": "slides", "kb_ids": None},
                        [{"role": "user", "content": "Summarize this document in ten slides."}],
                        [attached], None)
    monkeypatch.setattr(research, "read_attachments", read)

    async def collect():
        await research.route()
        await research.collect([0])

    asyncio.run(collect())
    assert research.documents == []
    read.assert_awaited_once_with([0])
