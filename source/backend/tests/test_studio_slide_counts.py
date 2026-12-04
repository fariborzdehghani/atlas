import asyncio
import io
import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from PIL import Image
from pptx import Presentation
from sqlalchemy import select

from app.db import DB, StudioFile
from app.providers import ProviderError
from app.studio.jobs import process_one
from app.studio.plan import Evidence, Figure, Table, make_plan, validate_plan
from app.studio.render import render
from app.studio.slide_count import MAX_SLIDES, SlideCountError, SlideItemsError, requested_slide_count
from app.studio.slide_language import requested_slide_language
from tests.test_application import provider_config
from tests.test_studio import approve_draft, job_event

pytestmark = pytest.mark.usefixtures("studio_enabled")


@pytest.mark.parametrize("prompt,count", [
    ("۸ صفحه درباره پمپ بساز", 8), ("8 صفحه بساز", 8), ("٨ صفحه می‌خواهم", 8),
    ("پاورپوینت ۸ صفحه‌ای بساز", 8), ("هشت تا اسلاید بساز", 8),
    ("۸صفحه درست کن", 8), ("هشت‌صفحه‌ای باشد", 8), ("هشت تا صفحه", 8),
    ("پاورپوینت۸صفحه‌ای بساز", 8),
    ("بیست و پنج صفحه بساز", 25), ("چهل و دو اسلاید", 42), ("صد صفحه", 100),
    ("یک صفحه", 1), ("یک اسلاید", 1), ("تک‌صفحه‌ای", 1), ("تک‌اسلایدی", 1),
    ("Make an 8-page presentation", 8), ("Make eight pages", 8), ("twenty-five slides", 25),
    ("Make one hundred pages", 100), ("Make a single page", 1),
    ("۸ صفحه بساز؛ نه، ۶ صفحه بهتر است", 6),
    ("۸ اسلاید بساز که ۱ اسلاید کاور باشد", 8),
    ("Make 8 slides including 1 slide for the cover", 8), ("۱ صفحه کاور بساز", 1),
    ("یه اسلاید درباره پمپ بساز", None), ("Review pump P-204 at 8 bar", None),
    ("گزارش صفحه ۸ را بررسی کن", None),
])
def test_page_and_slide_count_notations(prompt, count):
    assert requested_slide_count(prompt) == count


@pytest.mark.parametrize(("requests", "language"), [
    (("Make a slide about P-1501",), "fa"),
    (("یه اسلاید دربارهٔ دفترچهٔ انگلیسی پمپ بساز",), "fa"),
    (("یه اسلاید درباره P-1501 بساز، انگلیسی می‌خوام",), "en"),
    (("Make one slide in English", "shorten it"), "en"),
    (("یه اسلاید درباره پمپ بساز", "فقط انگلیسی"), "en"),
    (("Make one slide in English", "به فارسی بنویس"), "fa"),
    (("یه اسلاید بساز، به انگلیسی نباشه",), "fa"),
])
def test_slide_language_defaults_to_persian_and_honors_explicit_requests(requests, language):
    assert requested_slide_language(*requests) == language


def sample_plan(count, start=0):
    return {"title": "Equipment review", "language": "en", "cover_icon": "factory", "sections": [
        {"title": f"Topic {index}", "icon": "wrench", "lines": [
            {"text": f"Review the maintenance record for topic {index}.", "role": "proposal"},
            {"text": f"Identify the supporting material for topic {index}.", "role": "proposal"},
        ]} for index in range(start, start + count)
    ]}


@pytest.mark.parametrize("count", [1, 2, 8, 20, MAX_SLIDES])
def test_actual_powerpoint_contains_exactly_the_requested_pages_including_cover(count):
    calls = []

    async def designer(provider, messages, **kwargs):
        inputs = json.loads(messages[1]["content"])
        batch = inputs.get("batch")
        sections = batch["section_count"] if batch else max(1, count - 1)
        start = batch["first_slide"] - 2 if batch else 0
        if batch:
            assert batch["total_slides"] == count
            assert len(inputs["completed_sections"]) == start
        calls.append(sections)
        return json.dumps(sample_plan(sections, start))

    content = asyncio.run(make_plan(designer, {}, "slides", [{"role": "user", "content": f"{count} صفحه بساز"}],
                                    {}, {}, {}, False))
    assert content.requested_slides == count
    files, warning = render(content)
    assert not warning and len(Presentation(io.BytesIO(files[0].data)).slides) == count
    assert sum(calls) == max(1, count - 1)
    assert all(size <= 12 for size in calls)


def test_model_overshoot_is_rewritten_to_the_exact_count():
    call = AsyncMock(side_effect=[json.dumps(sample_plan(8)), json.dumps(sample_plan(7))])
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "۸ صفحه بساز"}],
                                    {}, {}, {}, False))
    assert call.await_count == 2 and len(content.plan.sections) == 7
    assert "exactly 7 nonempty sections AFTER evidence validation" in call.await_args.args[1][-1]["content"]
    assert len(Presentation(io.BytesIO(render(content)[0][0].data)).slides) == 8


def test_underfilled_plan_can_separate_validated_text_figures_and_charts_without_padding():
    facts = ["The valve is checked during rounds.", "The seal is inspected for leakage.",
             "The records are reviewed by maintenance.", "The motor is inspected during maintenance.",
             "The findings are recorded in the log.", "The guard is inspected for damage.",
             "The drain valve is checked for leakage.", "The coupling is inspected before startup.",
             "The operator records the measured vibration.", "The strainer is checked during rounds.",
             "The filter housing is inspected for leaks.", "The operator checks the equipment label."]
    prose = Evidence("S1", "manual", "Manual", 2, " ".join(facts))
    readings = Evidence("S2", "readings", "Readings", 3, "Shift | Pressure")
    drawing = Evidence("S3", "figure", "Drawing", 4, "")
    table = Table("T1", readings, ["Shift", "Pressure"], [["A", "2.10"], ["B", "2.30"]])
    stream = io.BytesIO()
    Image.new("RGB", (80, 60), "white").save(stream, "JPEG")
    figure = Figure("F1", drawing, stream.getvalue(), "Drawing")
    raw = {"title": "Maintenance", "language": "en", "sections": [
        {"title": "Readings", "lines": [{"text": fact, "source": "S1", "quote": fact} for fact in facts[:5]],
         "chart": {"table": "T1", "label_column": 0, "value_column": 1, "rows": [0, 1]}},
        {"title": "Inspection", "lines": [{"text": fact, "source": "S1", "quote": fact} for fact in facts[5:8]],
         "figure": "F1"},
        {"title": "Records and final checks",
         "lines": [{"text": fact, "source": "S1", "quote": fact} for fact in facts[8:]]},
    ]}
    call = AsyncMock(return_value=json.dumps(raw))
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "۸ صفحه بساز"}],
                                    {"S1": prose, "S2": readings, "S3": drawing}, {"F1": figure}, {"T1": table}, True))
    assert call.await_count == 1 and len(content.plan.sections) == 7
    assert [line.text for section in content.plan.sections for line in section.lines] == facts
    assert len(content.charts) == 1 and list(content.figures) == ["F1"]
    assert list(content.charts.values())[0].rows == [("A", "2.10", 2.1), ("B", "2.30", 2.3)]
    assert len(Presentation(io.BytesIO(render(content)[0][0].data)).slides) == 8


def test_exact_count_draft_is_repaired_when_distinct_items_are_missing():
    draft = sample_plan(1)
    draft["sections"][0]["lines"][1]["text"] = draft["sections"][0]["lines"][0]["text"].upper()
    call = AsyncMock(side_effect=[json.dumps(draft), json.dumps(sample_plan(1))])
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "Make 1 slide"}],
                                    {}, {}, {}, False))
    assert call.await_count == 2
    assert "fewer than 3 distinct visible items" in call.await_args.args[1][-1]["content"]
    deck = Presentation(io.BytesIO(render(content)[0][0].data))
    assert len(deck.slides) == 1
    slide_text = " ".join(shape.text for shape in deck.slides[0].shapes if shape.has_text_frame)
    assert "Review the maintenance record" in slide_text and "Identify the supporting material" in slide_text


def test_unsupported_items_do_not_count_toward_the_minimum():
    source = Evidence("S1", "manual", "Manual", 2, "The seal is inspected during rounds.")
    raw = sample_plan(1)
    raw["sections"][0]["lines"] = [
        {"text": source.text, "source": "S1", "quote": source.text},
        {"text": "The pressure is 999 bar.", "source": "S1", "quote": source.text},
    ]
    call = AsyncMock(return_value=json.dumps(raw))
    with pytest.raises(SlideItemsError):
        asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "Make 1 slide"}],
                              {"S1": source}, {}, {}, True))
    assert call.await_count == 2
    content = validate_plan("slides", json.dumps(raw), {"S1": source}, {}, {}, True, single_slide=True)
    with pytest.raises(SlideItemsError):
        render(content)


def test_a_count_mismatch_after_source_validation_is_not_reported_ready():
    source = Evidence("S1", "manual", "Manual", 2, "The seal is inspected during rounds.")
    raw = sample_plan(7)
    for section in raw["sections"]:
        section["lines"] = [{"text": "The seal is inspected during rounds.", "source": "S1",
                             "quote": source.text}]
    raw["sections"][-1]["lines"][0]["text"] = "The pressure is 999 bar."
    call = AsyncMock(return_value=json.dumps(raw))
    with pytest.raises(SlideCountError, match="8"):
        asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "۸ صفحه بساز"}],
                              {"S1": source}, {}, {}, True))


def test_renderer_is_a_final_guard_against_extra_or_missing_slides():
    content = validate_plan("slides", json.dumps(sample_plan(3)), {}, {}, {}, False)
    with pytest.raises(SlideCountError, match="8"):
        render(replace(content, requested_slides=8))


@pytest.mark.parametrize("count", [0, -1, MAX_SLIDES + 1])
def test_unavailable_lengths_are_explicit_errors_without_provider_calls(count):
    call = AsyncMock()
    with pytest.raises(ProviderError, match="تعداد اسلاید"):
        asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": f"{count} صفحه بساز"}],
                              {}, {}, {}, False))
    call.assert_not_awaited()


def test_api_download_and_retry_obey_the_page_count(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    call = AsyncMock(return_value=json.dumps(sample_plan(1)))
    monkeypatch.setattr("app.studio.jobs.complete", call)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "۸ صفحه به انگلیسی بساز", "artifact": "slides", "knowledge": False,
    }))
    endpoint = f'/api/studio/{job["id"]}'
    assert asyncio.run(process_one())
    assert client.get(endpoint).json()["status"] == "error"
    assert client.get(endpoint + "/files/presentation.pptx").status_code == 404
    with DB() as db:
        assert not list(db.scalars(select(StudioFile).where(StudioFile.job_id == job["id"])))
    call.return_value = json.dumps(sample_plan(7))
    assert client.post(endpoint + "/retry").status_code == 200
    assert asyncio.run(process_one())
    assert approve_draft(client, endpoint)["status"] == "ready"
    data = client.get(endpoint + "/files/presentation.pptx")
    assert data.status_code == 200 and len(Presentation(io.BytesIO(data.content)).slides) == 8


def test_count_is_preserved_when_long_conversation_input_is_budgeted(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    call = AsyncMock(return_value=json.dumps(sample_plan(7)))
    monkeypatch.setattr("app.studio.jobs.complete", call)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "بررسی نگهداری تجهیز. " * 450 + " در ۸ صفحه به انگلیسی بساز.",
        "artifact": "slides", "knowledge": False,
    }))
    assert asyncio.run(process_one())
    endpoint = f'/api/studio/{job["id"]}'
    assert approve_draft(client, endpoint)["status"] == "ready"
    data = client.get(endpoint + "/files/presentation.pptx")
    assert data.status_code == 200 and len(Presentation(io.BytesIO(data.content)).slides) == 8


def test_slide_export_repairs_english_prose_for_the_persian_default(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    localized = {
        "title": "پایش تجهیز P-1501", "language": "en",
        "sections": [{"title": "پایش تجهیز", "lines": [
            {"text": "سوابق بازرسی را بررسی کنید.", "role": "proposal"},
            {"text": "مدارک نگهداری را مشخص کنید.", "role": "proposal"},
        ]}],
    }
    call = AsyncMock(side_effect=[json.dumps(sample_plan(1)), json.dumps(localized)])
    monkeypatch.setattr("app.studio.jobs.complete", call)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Make one slide about P-1501", "artifact": "slides", "knowledge": False,
    }))
    endpoint = f'/api/studio/{job["id"]}'
    assert asyncio.run(process_one())
    draft = client.get(endpoint).json()["draft"]
    assert draft["language"] == "fa" and call.await_count == 2
    assert "Persian (Farsi)" in call.await_args.args[1][-1]["content"]
    assert approve_draft(client, endpoint)["status"] == "ready"
    deck = Presentation(io.BytesIO(client.get(endpoint + "/files/presentation.pptx").content))
    slide_text = " ".join(shape.text for shape in deck.slides[0].shapes if shape.has_text_frame)
    assert len(deck.slides) == 1 and "سوابق بازرسی را بررسی کنید" in slide_text
