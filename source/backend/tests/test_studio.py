import asyncio
import io
import json
import pytest
from unittest.mock import AsyncMock
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.enum.text import PP_ALIGN
from pypdf import PdfReader

from app.db import DB, Document as StoredDocument, StudioFile, StudioJob
from app.ingestion import process_one as ingest
from app.main import app
from app.studio.jobs import _update_progress, process_one
from app.studio.plan import Evidence, Table, make_plan, validate_plan
from app.studio.render import render
from tests.test_application import create_kb, provider_config, upload

pytestmark = pytest.mark.usefixtures("studio_enabled")

TITLE = "پایش پمپ گردش آب"
PASSAGE = "پایش تجهیز در سه نوبت بهره‌برداری انجام شد."


def plan_sections(style="briefing", theme="lagoon"):
    return {
        "title": TITLE, "subtitle": "مرور اندازه‌گیری و رسیدگی به تجهیز P-204",
        "language": "fa", "style": style, "theme": theme,
        "sections": [
            {"title": "دامنهٔ کار", "icon": "target", "layout": "focus",
             "lines": [{"text": PASSAGE, "source": "S1", "quote": PASSAGE}]},
            {"title": "مسیر پیگیری", "icon": "process", "layout": "process",
             "lines": [{"text": "نتیجهٔ بررسی در پروندهٔ تجهیز ثبت شود.", "role": "proposal"}]},
            {"title": "مقایسهٔ فشار", "icon": "chart", "layout": "chart",
             "chart": {"table": "T1", "label_column": 0, "value_column": 1, "rows": [0, 1]},
             "lines": [{"text": "فشار خروجی 999 bar بود.", "source": "S1", "quote": PASSAGE}]},
        ],
    }


def test_studio_office_and_visual_formats_preserve_exact_sources_and_template_variants(monkeypatch):
    monkeypatch.setattr("app.studio.render._soffice", lambda: None)
    source = Evidence("S1", "manual", "گزارش پایش", 2, PASSAGE)
    readings = Evidence("S2", "table", "سوابق اندازه‌گیری", 5, "Pressure (bar)")
    table = Table("T1", readings, ["Shift", "Pressure (bar)"], [["Morning", "02.10"], ["Night", "۰۲٫۳۰"]])
    outputs = {}
    for kind in ("slides", "report", "infographic", "mindmap"):
        raw = plan_sections()
        if kind == "slides":
            for section, text in zip(raw["sections"], (
                "شرایط کارکرد تجهیز از گزارش بررسی شود.",
                "سوابق بازدید برای پیگیری پیدا شود.",
                "مقدارهای جدول با شرایط کارکرد تطبیق داده شوند.",
            )):
                section["lines"].append({"text": text, "role": "proposal"})
        content = validate_plan(kind, json.dumps(raw), {"S1": source, "S2": readings},
                                {}, {"T1": table}, True)
        assert "999" not in str(content.plan)
        if kind != "mindmap":
            assert content.charts[2].rows[1] == ("Night", "۰۲٫۳۰", 2.3)
        files, warning = render(content)
        outputs[kind] = {f.name: f.data for f in files}
        assert bool(warning) == (kind == "report")

    pptx = outputs["slides"]["presentation.pptx"]
    assert len(Presentation(io.BytesIO(pptx)).slides) == 4
    with ZipFile(io.BytesIO(pptx)) as artifact:
        assert b'rtl="1"' in artifact.read("ppt/slides/slide1.xml")
        assert b"Vazirmatn" in artifact.read("ppt/slides/slide1.xml")
    word = Document(io.BytesIO(outputs["report"]["report.docx"]))
    assert TITLE in word.paragraphs[0].text
    assert word.tables[-1].rows[-1].cells[-1].text == "۰۲٫۳۰"
    assert len(PdfReader(io.BytesIO(outputs["infographic"]["infographic.pdf"])).pages) == 1
    with Image.open(io.BytesIO(outputs["infographic"]["infographic.png"])) as image:
        assert image.width == 1120 and image.height > 1000
    assert b"data:font/ttf;base64," in outputs["mindmap"]["mindmap.svg"]
    assert b"panel.textContent" in outputs["mindmap"]["mindmap.html"]
    alternate = validate_plan("infographic", json.dumps(plan_sections("technical", "copper")),
                              {"S1": source, "S2": readings}, {}, {"T1": table}, True)
    assert outputs["infographic"]["infographic.png"] != next(f.data for f in render(alternate)[0] if f.preview)


def job_event(response):
    payload = next(i for i in response.text.splitlines() if i.startswith('data: {"id"') and '"kind"' in i)
    return json.loads(payload[6:])


def approve_draft(client, endpoint):
    current = client.get(endpoint).json()
    assert current["status"] == "review"
    assert "files" not in current
    response = client.post(endpoint + "/approve", json={"version": current["draft"]["version"]})
    assert response.status_code == 200 and response.json()["phase"] == "render"
    assert asyncio.run(process_one())
    return client.get(endpoint).json()


def test_slide_recovery_produces_review_outline_when_all_claims_fail_validation():
    source = Evidence("S1", "manual", "گزارش پایش", 2, PASSAGE)
    raw = plan_sections()
    raw["sections"] = [raw["sections"][2]]
    call = AsyncMock(return_value=json.dumps(raw))
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "فقط یک اسلاید بساز"}],
                                    {"S1": source}, {}, {}, True))
    assert call.await_count == 2
    assert content.mode == "partial" and content.evidence_gap == "unsupported"
    assert content.single_slide and not content.sources
    assert len(render(content)[0]) == 2
    assert "999" not in str(content.plan)


def test_inline_source_labels_do_not_discard_grounded_slide_or_bypass_number_checks():
    source = Evidence("S1", "manual", "گزارش پایش", 2, PASSAGE)
    raw = plan_sections()
    raw["sections"] = [raw["sections"][0]]
    raw["sections"][0]["lines"] = [
        {"text": PASSAGE + marker, "source": "S1", "quote": PASSAGE}
        for marker in (" [S1]", " [ S1, S2 ]", " [S1، S2]")
    ] + [
        {"text": "فشار خروجی ۹۹۹ bar بود. [S1]", "source": "S1", "quote": PASSAGE},
        {"text": PASSAGE + " [S99]", "source": "S1", "quote": PASSAGE},
        {"text": "[S1]", "source": "S1", "quote": PASSAGE},
    ]
    other = Evidence("S2", "other", "منبع دیگر", 3, "An unrelated passage.")
    content = validate_plan("slides", json.dumps(raw), {"S1": source, "S2": other}, {}, {}, True,
                            single_slide=True)
    assert content.mode == "source" and content.evidence_gap == "incomplete"
    assert list(content.sources) == ["S1"]
    assert [line.text for line in content.plan.sections[0].lines] == [PASSAGE] * 4


def test_export_cleans_saved_draft_titles_and_text_without_removing_equipment_identifiers():
    fact = "The pump at site S1 is inspected during rounds."
    source = Evidence("S1", "manual", "Inspection manual", 2, fact)
    raw = {"title": "Equipment review", "language": "en", "sections": [{
        "title": "Inspection",
        "lines": [{"text": fact, "source": "S1", "quote": fact}],
    }]}
    content = validate_plan("report", json.dumps(raw), {"S1": source}, {}, {}, True)
    section = content.plan.sections[0]
    content.plan.title += " [S99]"
    section.title += " Source: [S2]"
    section.lines[0].text += " (sources: S1, S3)"
    files, _ = render(content)
    word = Document(io.BytesIO(files[0].data))
    assert word.core_properties.title == "Equipment review"
    body = " ".join(word.element.body.xpath(".//w:t/text()"))
    assert fact in body and "Source:" not in body and "sources:" not in body
    assert "S99" not in body and "S3" not in body and "S2" not in body
    assert list(content.sources) == ["S1"]


def test_casual_slide_request_repairs_sparse_content_into_a_substantive_deck():
    facts = [
        "The pump transfers water to the cooling circuit.",
        "The suction line receives water from the storage tank.",
        "The motor drives the pump through a flexible coupling.",
        "The discharge line supplies the heat exchanger.",
        "Bearing vibration is monitored during operation.",
        "Bearing temperature is recorded during operator rounds.",
        "The suction strainer is inspected during maintenance.",
        "The seal is checked for visible leakage.",
        "Maintenance findings are recorded in the equipment log.",
        "Abnormal observations are reviewed by the maintenance team.",
    ]
    source = Evidence("S1", "manual", "Pump manual", 2, " ".join(facts))
    full = {"title": "Pump overview", "language": "en", "sections": [
        {"title": heading, "lines": [{"text": fact + " [S1]", "source": "S1", "quote": fact}
                                    for fact in facts[index * 2:index * 2 + 2]]}
        for index, heading in enumerate(("Purpose", "Components", "Monitoring", "Inspection", "Follow-up"))
    ]}
    sparse = {**full, "sections": [{**full["sections"][0], "lines": full["sections"][0]["lines"][:1]}]}
    call = AsyncMock(side_effect=[json.dumps(sparse), json.dumps(full)])
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "یه اسلاید در مورد پمپ بساز"}],
                                    {"S1": source}, {}, {}, True))
    assert call.await_count == 2
    assert "only 1 content sections and 1 lines survived" in call.await_args.args[1][-1]["content"]
    assert not content.single_slide and not content.evidence_gap
    assert len(content.plan.sections) == 5
    deck = Presentation(io.BytesIO(render(content)[0][0].data))
    assert len(deck.slides) == 6
    for slide in deck.slides:
        assert "[S1]" not in " ".join(shape.text for shape in slide.shapes if shape.has_text_frame)
    assert "[S1]" not in deck.slides[1].notes_slide.notes_text_frame.text


@pytest.mark.parametrize("prompt", ["فقط یک اسلاید بساز", "تک‌اسلایدی بساز", "Make a single slide", "Make 1 slide"])
def test_explicit_single_slide_is_still_honored(prompt):
    raw = plan_sections()
    raw["sections"] = [raw["sections"][0]]
    raw["sections"][0]["lines"] *= 2
    call = AsyncMock(return_value=json.dumps(raw))
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": prompt}],
                                    {"S1": Evidence("S1", "manual", "Manual", 2, PASSAGE)}, {}, {}, True))
    assert content.single_slide and call.await_count == 1


def test_sparse_repair_keeps_supported_facts_and_reports_insufficient_material():
    raw = plan_sections()
    raw["sections"] = [raw["sections"][0]]
    raw["sections"][0]["lines"].append({"text": "Review the conditions of each inspection.", "role": "proposal"})
    call = AsyncMock(side_effect=[json.dumps(raw), "invalid json"])
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "درباره پمپ ارائه بساز"}],
                                    {"S1": Evidence("S1", "manual", "Manual", 2, PASSAGE)}, {}, {}, True))
    assert call.await_count == 2
    assert content.evidence_gap == "limited_content"
    assert content.plan.sections[0].lines[0].text == PASSAGE
    assert list(content.sources) == ["S1"]


@pytest.mark.parametrize("prompt", ["دو اسلاید بساز", "Make 2 slides"])
def test_requested_short_decks_do_not_trigger_expansion(prompt):
    raw = plan_sections()
    raw["sections"] = [raw["sections"][0]]
    raw["sections"][0]["lines"].append({"text": "شرایط کارکرد تجهیز بررسی شود.", "role": "proposal"})
    call = AsyncMock(return_value=json.dumps(raw))
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": prompt}],
                                    {"S1": Evidence("S1", "manual", "Manual", 2, PASSAGE)}, {}, {}, True))
    assert not content.single_slide and call.await_count == 1
    assert len(content.plan.sections) == 1 and not content.evidence_gap


def test_single_slide_gets_scoped_passages_when_native_model_skips_search(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    cfg["modules"]["router"] = False
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    monkeypatch.setattr("app.retrieval.asset_scope", AsyncMock(return_value={}))
    wanted = create_kb(client)
    upload(client, wanted, text=PASSAGE)
    upload(client, create_kb(client, "منبع دیگر"), text=PASSAGE + " منبع خارج از محدوده.")
    monkeypatch.setattr("app.native_agent.complete_with_tools", AsyncMock(return_value={"content": "Draft"}))

    async def designer(provider, messages, **kwargs):
        inputs = json.loads(messages[-1]["content"])
        assert [item["text"] for item in inputs["evidence"]] == [PASSAGE]
        plan = plan_sections()
        plan["sections"] = [plan["sections"][0]]
        plan["sections"][0]["lines"][0]["text"] += " [S1]"
        plan["sections"][0]["lines"].extend(plan_sections()["sections"][1]["lines"])
        return json.dumps(plan)

    monkeypatch.setattr("app.studio.jobs.complete", designer)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "فقط یک اسلاید درباره پایش تجهیز بساز.", "artifact": "slides",
        "kb_ids": [wanted],
    }))
    assert asyncio.run(process_one())
    endpoint = f'/api/studio/{job["id"]}'
    output = approve_draft(client, endpoint)
    assert output["status"] == "ready" and not output["warning"]
    assert [file["name"] for file in output["files"]] == ["presentation.pptx", "slide-1.png"]
    deck = Presentation(io.BytesIO(client.get(endpoint + "/files/presentation.pptx").content))
    assert len(deck.slides) == 1
    slide = deck.slides[0]
    text = " ".join(shape.text for shape in slide.shapes if shape.has_text_frame)
    assert "پیشنهاد ·" not in text and "مسیر پیشنهادی" in text
    assert "[S1]" not in text
    assert "جزئیات منابع در یادداشت اسلاید" not in text
    assert "[S1]" not in slide.notes_slide.notes_text_frame.text


def test_studio_is_opt_in_and_attachment_jobs_follow_conversation_and_owner(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)

    async def chat_stream(*args, **kwargs):
        yield "پایش را مرور می‌کنم."

    async def chat_research(*args, **kwargs):
        yield "result", {"sources": [], "assets": [], "scope": {}, "evidence": {}, "limitations": [],
                         "routing_mode": "disabled", "complete": True}

    monkeypatch.setattr("app.main.stream", chat_stream)
    monkeypatch.setattr("app.main.native_agent_research", chat_research)
    word = Document()
    word.add_paragraph(PASSAGE)
    stream = io.BytesIO()
    word.save(stream)
    attachment = client.post("/api/attachments", files={
        "file": ("گزارش پایش.docx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    })
    assert attachment.status_code == 200, attachment.text
    assert asyncio.run(ingest())
    attachment_id = attachment.json()["id"]
    conversation = client.post("/api/conversations", json={}).json()["id"]
    path = f"/api/conversations/{conversation}/messages"
    reply = client.post(path, json={"message": "مخاطب تیم بهره‌برداری است.", "knowledge": False})
    assert "event: studio" not in reply.text
    assert "event: token" in reply.text

    async def designer(provider, messages, **kwargs):
        context = json.loads(messages[1]["content"])
        assert context["conversation"][0]["content"] == "مخاطب تیم بهره‌برداری است."
        assert [s["text"] for s in context["evidence"]] == [PASSAGE]
        return json.dumps(plan_sections())

    monkeypatch.setattr("app.studio.jobs.complete", designer)
    research = AsyncMock()
    monkeypatch.setattr("app.studio.jobs.native_agent.research", research)
    monkeypatch.setattr("app.studio.jobs._staged_research", lambda *args: False)
    started = client.post(path, json={
        "message": "از سند پیوست اینفوگرافیک بساز.", "artifact": "infographic",
        "attachments": [attachment_id], "knowledge": False,
    })
    job = job_event(started)
    assert job["status"] == "queued"
    assert asyncio.run(process_one())
    research.assert_not_called()
    draft = client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["attributes"]["studio"]
    assert draft["status"] == "review" and draft["draft"]["sections"][0]["lines"][0]["source"] == "S1"
    assert approve_draft(client, f'/api/studio/{job["id"]}')["status"] == "ready"
    through_history = client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["attributes"]["studio"]
    assert through_history["status"] == "ready" and through_history["sources"][0]["label"] == "S1"
    download = f'/api/studio/{job["id"]}/files/infographic.pdf'
    assert client.get(download).content.startswith(b"%PDF")
    assert client.get(download).headers["content-disposition"].startswith("attachment")
    nonowner = client.post("/api/admin/users", json={
        "username": "operator-studio", "name": "کارشناس بهره‌برداری",
        "password": "Another-integration-password-2026",
    })
    assert nonowner.status_code == 200, nonowner.text
    with TestClient(app, base_url="http://testserver") as other:
        assert other.get(download).status_code == 401
        assert other.get("/api/studio").status_code == 401
        submission_url = f'/api/studio/{job["id"]}?include_submission=true'
        assert other.get(submission_url).status_code == 401
        login = other.post("/api/auth/login", json={
            "username": "operator-studio", "password": "Another-integration-password-2026",
        })
        assert login.status_code == 200
        assert other.get(download).status_code == 404
        assert other.get(submission_url).status_code == 404
        assert other.get(f"/api/documents/{attachment_id}/file").status_code == 404
        assert other.get("/api/studio").json() == []
        other.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert other.post("/api/studio", json={
            "message": TITLE, "artifact": "report", "attachments": [attachment_id],
        }).status_code == 404
    assert client.get("/api/studio").json() == [{
        "id": job["id"], "kind": "infographic", "prompt": "از سند پیوست اینفوگرافیک بساز.",
    }]
    assert client.delete(f"/api/conversations/{conversation}").status_code == 200
    assert client.get("/api/studio").json() == []
    with DB() as db:
        assert db.get(StudioJob, job["id"]) is None
        assert db.get(StudioFile, (job["id"], "infographic.pdf")) is None


def test_studio_disabled_blocks_direct_access_and_chat_artifacts(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    task = {"message": TITLE, "artifact": "report", "knowledge": False}
    created = client.post("/api/studio", json=task)
    assert created.status_code == 201
    job = created.json()["id"]
    chat_id = client.get("/api/conversations").json()[0]["id"]
    chat = f"/api/conversations/{chat_id}"
    before = client.get(chat).json()["messages"]

    monkeypatch.setattr("app.config.settings.studio_enabled", False)

    assert client.get("/api/auth/me").json()["studio_enabled"] is False
    assert client.get("/api/studio").status_code == 404
    assert client.get(f"/api/studio/{job}").status_code == 404
    assert client.post("/api/studio", json=task).status_code == 404
    assert client.post(f"{chat}/messages", json=task).status_code == 404
    assert client.post(f"{chat}/messages", json={"message": "", "retry_message_id": job}).status_code == 404
    assert client.get(chat).json()["messages"] == before


def test_studio_workspace_creates_a_reviewable_output_without_a_prior_chat(admin_client, monkeypatch):
    client = admin_client
    assert client.post("/api/studio", json={"message": " ", "artifact": "report"}).status_code == 422
    assert client.post("/api/studio", json={"message": TITLE, "artifact": "report"}).status_code == 409
    assert client.get("/api/conversations").json() == []
    provider_config(client)
    monkeypatch.setattr("app.studio.jobs.complete", AsyncMock(return_value=json.dumps(plan_sections())))
    response = client.post("/api/studio", json={
        "message": f"  {TITLE}  ", "artifact": "report", "knowledge": False,
    })
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["kind"] == "report" and job["status"] == "queued" and job["model_id"] == "plant-chat"
    assert client.get("/api/studio").json() == [{"id": job["id"], "kind": "report", "prompt": TITLE}]
    endpoint = f'/api/studio/{job["id"]}'
    assert client.get(endpoint + "/report-preview").status_code == 404
    monkeypatch.setattr("app.studio.render._soffice", lambda: None)
    assert asyncio.run(process_one())
    assert approve_draft(client, endpoint)["status"] == "ready"
    assert client.get(endpoint + "/files/report.docx").content.startswith(b"PK")
    assert client.get(endpoint + "/files/report.pdf").status_code == 404
    preview = client.get(endpoint + "/report-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["language"] == "fa"
    assert {"kind": "title", "text": TITLE} in preview.json()["blocks"]
    assert any(block["kind"] == "heading" for block in preview.json()["blocks"])
    with TestClient(app, base_url="http://testserver") as other:
        assert other.get(endpoint + "/report-preview").status_code == 401


def test_studio_workspace_creates_a_reviewable_output_from_a_file_with_the_default_model(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    cfg["providers"].append({**cfg["providers"][0], "id": "other-chat"})
    assert client.put("/api/admin/settings", json=cfg).status_code == 200

    filename = "گزارش پایش.txt"
    attachment = client.post("/api/attachments", files={"file": (filename, PASSAGE.encode(), "text/plain")})
    assert attachment.status_code == 200
    source_id = attachment.json()["id"]
    prompt = "فقط یک اسلاید بساز"
    payload = {
        "message": f"  {prompt}  ", "artifact": "slides", "knowledge": False,
        "model_id": "other-chat", "attachments": [source_id, source_id],
    }
    assert client.post("/api/studio", json=payload).status_code == 409
    assert client.get("/api/conversations").json() == []
    assert asyncio.run(ingest())

    async def designer(provider, messages, **kwargs):
        assert provider["id"] == "plant-chat"
        context = json.loads(messages[1]["content"])
        assert [row["text"] for row in context["evidence"]] == [PASSAGE]
        plan = plan_sections()
        plan["sections"] = plan["sections"][:1]
        return json.dumps(plan)

    monkeypatch.setattr("app.studio.jobs.complete", designer)
    response = client.post("/api/studio", json=payload)
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["kind"] == "slides" and job["status"] == "queued" and job["model_id"] == "plant-chat"
    assert job["default_model_only"]
    endpoint = f'/api/studio/{job["id"]}'
    assert "submission" not in client.get(endpoint).json()
    submission = {"prompt": prompt, "attachments": [{"id": source_id, "filename": filename}], "unavailable_attachments": 0}
    details = client.get(endpoint, params={"include_submission": "true"}).json()
    assert details["status"] == "queued" and details["submission"] == submission
    original = client.get(f"/api/documents/{source_id}/file")
    assert original.content == PASSAGE.encode() and original.headers["content-disposition"].startswith("attachment")
    assert client.get("/api/studio").json() == [{"id": job["id"], "kind": "slides", "prompt": prompt}]
    conversation, = client.get("/api/conversations").json()
    question, _ = client.get(f'/api/conversations/{conversation["id"]}').json()["messages"]
    assert question["attributes"]["attachment_files"] == [{"id": source_id, "filename": filename}]
    assert asyncio.run(process_one())
    rendered = approve_draft(client, endpoint)
    assert rendered["status"] == "ready" and rendered["sources"][0]["title"] == filename
    assert client.get(endpoint, params={"include_submission": "true"}).json()["submission"] == submission
    assert client.get(endpoint + "/files/presentation.pptx").content.startswith(b"PK")
    assert client.post(endpoint + "/retry", json={"model_id": "other-chat"}).status_code == 422
    assert client.get(endpoint).json() == rendered


def test_retry_with_authorized_knowledge_keeps_later_chat(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    cfg["providers"].append({**cfg["providers"][0], "id": "replacement-chat", "model": "qwen"})
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    kb = create_kb(client)
    research = AsyncMock(return_value=([], []))
    monkeypatch.setattr("app.studio.jobs._research", research)
    monkeypatch.setattr("app.studio.jobs._staged_research", lambda *args: False)
    compose = AsyncMock(side_effect=["invalid", "invalid", json.dumps(plan_sections()), json.dumps(plan_sections())])
    monkeypatch.setattr("app.studio.jobs.complete", compose)

    async def chat_stream(*args, **kwargs):
        yield "سوابق قابل بررسی‌اند."

    monkeypatch.setattr("app.main.stream", chat_stream)
    monkeypatch.setattr("app.native_agent.complete", AsyncMock(
        return_value='{"knowledge_needed":false,"intent":"conversation"}',
    ))
    ident = client.post("/api/conversations", json={}).json()["id"]
    path = f"/api/conversations/{ident}/messages"
    job = job_event(client.post(path, json={
        "message": "گزارش نگهداری آماده کن.", "artifact": "report", "kb_ids": [kb],
    }))
    assert asyncio.run(process_one())
    endpoint = f'/api/studio/{job["id"]}'
    failed = client.get(endpoint).json()
    assert failed["status"] == "error" and failed["model_id"] == "plant-chat"
    assert research.await_args.args[4]["kb_ids"] == [kb]
    client.post(path, json={"message": "آخرین پاسخ را مرور کن.", "knowledge": False})
    assert client.post(endpoint + "/retry", json={"model_id": "unknown"}).status_code == 422
    assert client.get(endpoint).json() == failed
    queued = client.post(endpoint + "/retry", json={"model_id": "replacement-chat"}).json()
    assert queued["status"] == "queued" and queued["model_id"] == "replacement-chat"
    with DB() as db:
        assert db.get(StudioJob, job["id"]).request["provider"] == "replacement-chat"
    assert asyncio.run(process_one())
    assert compose.await_args.args[0]["id"] == "replacement-chat"
    result = approve_draft(client, endpoint)
    assert result["status"] == "ready" and result["warning"]
    history = client.get(f"/api/conversations/{ident}").json()["messages"]
    assert len(history) == 4 and history[-1]["content"] == "سوابق قابل بررسی‌اند."
    regenerated = client.post(endpoint + "/retry")
    assert regenerated.status_code == 200 and regenerated.json()["status"] == "queued"
    assert client.post(endpoint + "/retry").status_code == 409
    assert client.get(endpoint + "/files/report.docx").status_code == 404
    with DB() as db:
        assert db.get(StudioJob, job["id"]).result == {}
        assert db.get(StudioFile, (job["id"], "report.docx")) is None
    assert asyncio.run(process_one())
    assert approve_draft(client, endpoint)["status"] == "ready"
    assert client.get(endpoint + "/files/report.docx").status_code == 200
    assert research.await_args.args[4]["kb_ids"] == [kb]
    assert client.get(f"/api/conversations/{ident}").json()["messages"] == history


def test_studio_progress_streams_real_counts_and_heartbeats_without_source_contents(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    doc = upload(client, create_kb(client), text=PASSAGE)
    monkeypatch.setattr("app.studio.jobs.HEARTBEAT_SECONDS", 0.01)
    snapshots = []

    async def research(*args, **kwargs):
        yield "activity", {"id": "1", "kind": "files", "state": "complete", "document_count": 3,
                           "title": "PRIVATE TITLE", "detail": "PRIVATE EXCERPT", "query": "PRIVATE QUERY"}
        first = client.get(endpoint).json()["progress"]
        assert first["updates"][-1]["text"] == "3 فایل برای بررسی انتخاب شد."
        assert "PRIVATE" not in json.dumps(first)
        assert not _update_progress(job["id"], "stale-lease", update={"id": "bad", "text": "PRIVATE"})
        await asyncio.sleep(0.05)
        second = client.get(endpoint).json()["progress"]
        assert second["heartbeat_at"] > first["heartbeat_at"]
        assert second["started_at"] == first["started_at"]
        assert second["updates"] == first["updates"]
        yield "activity", {"id": "2", "kind": "chunks", "state": "complete", "sources": [{}, {}]}
        snapshots.append(client.get(endpoint).json())
        yield "result", {"sources": [{"document_id": doc, "chunk_id": "chunk", "title": "Source",
                                      "page": 2, "text": PASSAGE}], "assets": []}

    async def designer(*args, **kwargs):
        snapshot = client.get(endpoint).json()
        assert snapshot["phase"] == "design"
        assert snapshot["progress"]["updates"][-1]["id"] == "design"
        plan = plan_sections()
        plan["sections"] = plan["sections"][:1]
        plan["sections"][0]["lines"].append({"text": "سوابق پایش بررسی شود.", "role": "proposal"})
        return json.dumps(plan)

    monkeypatch.setattr("app.studio.jobs.native_agent.research", research)
    monkeypatch.setattr("app.studio.jobs.complete", designer)
    ident = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{ident}/messages", json={
        "message": "یک اسلاید از پایش بساز", "artifact": "slides",
    }))
    endpoint = f'/api/studio/{job["id"]}'
    assert client.get(endpoint).json()["progress"]["updates"] == []
    assert asyncio.run(process_one())
    assert snapshots[0]["phase"] == "research"
    assert snapshots[0]["progress"]["updates"][-1]["text"] == "2 بخش مرتبط پیدا شد."
    result = client.get(endpoint).json()
    assert result["status"] == "review" and "progress" not in result
    assert approve_draft(client, endpoint)["status"] == "ready"
    assert client.get(endpoint + "/files/presentation.pptx").status_code == 200


@pytest.mark.parametrize("prompt,count", [
    ("۸ اسلاید درباره پمپ بساز", 8), ("۸ اسلایدی بساز", 8),
    ("هشت تا اسلاید بساز", 8), ("Make eight slides", 8),
    ("Make a 5-slide presentation", 5), ("سه اسلاید بساز", 3),
])
def test_explicit_slide_counts_are_checked_after_validation(prompt, count):
    from app.studio.plan import _sparse_slides

    raw = plan_sections()
    raw["sections"] = [{"title": f"Topic {index}", "lines": [
        {"text": "Review the requested topic.", "role": "proposal"},
        {"text": "Identify supporting documents.", "role": "proposal"},
    ]} for index in range(4)]
    content = validate_plan("slides", json.dumps(raw), {}, {}, {}, False)
    assert _sparse_slides(content, prompt) is (count != 5)


def test_slide_repair_never_returns_the_wrong_count_on_provider_failure():
    from app.providers import ProviderError
    from app.studio.slide_count import SlideCountError

    raw = {"title": "Review", "language": "en", "sections": [
        {"title": "Scope", "lines": [
            {"text": "Review the requested topic.", "role": "proposal"},
            {"text": "Identify supporting documents.", "role": "proposal"},
        ]},
    ]}
    call = AsyncMock(side_effect=[json.dumps(raw), ProviderError("Unavailable")])
    with pytest.raises(SlideCountError, match="8"):
        asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "Make 8 slides"}],
                              {}, {}, {}, False))
    assert call.await_count == 2
    assert "8" in call.await_args.args[1][-1]["content"]


@pytest.mark.parametrize("kind", ["report", "infographic", "mindmap"])
def test_all_formats_recover_to_an_explicit_review_outline(kind):
    raw = plan_sections()
    raw["sections"] = [raw["sections"][2]]
    call = AsyncMock(side_effect=[json.dumps(raw), "invalid json"])
    content = asyncio.run(make_plan(call, {}, kind, [{"role": "user", "content": "Review pump pressure"}],
                                    {"S1": Evidence("S1", "manual", "Manual", 2, PASSAGE)}, {}, {}, True))
    assert call.await_count == 2 and content.evidence_gap == "unsupported"
    assert content.mode == "partial" and not content.sources
    assert "999" not in str(content.plan)


def test_mindmap_keeps_all_children_and_studio_keeps_their_sources():
    from app.studio.layouts import mindmap_scene

    lines = [f"Distinct observation {index} is documented." for index in range(6)]
    source = Evidence("S1", "manual", "Inspection manual", 7, " ".join(lines))
    raw = {"title": "Inspection", "language": "en", "sections": [{
        "title": "Findings", "lines": [{"text": line, "source": "S1", "quote": line} for line in lines],
    }]}
    content = validate_plan("mindmap", json.dumps(raw), {"S1": source}, {}, {}, True)
    scene = mindmap_scene(content)
    visible = " ".join(command[1] for command in scene.commands if command[0] == "text")
    assert all(line in visible for line in lines)
    assert "[S1]" not in visible and "Inspection manual" not in visible
    assert content.sources["S1"].caption("en") == "Inspection manual · p. 7"


def test_slide_layout_overflow_is_repaired_without_silently_cutting_text():
    raw = {"title": "Review", "language": "en", "sections": [{"title": "Summary", "layout": "comparison",
           "lines": [{"text": "W" * 190, "role": "proposal"}] * 6}]}
    repaired = {**raw, "sections": [{**raw["sections"][0], "lines": [
        {"text": "Review the source before approving the change.", "role": "proposal"},
        {"text": "Record the inspection findings.", "role": "proposal"},
    ]}]}
    call = AsyncMock(side_effect=[json.dumps(raw), json.dumps(repaired)])
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "Make a single slide"}],
                                    {}, {}, {}, False))
    assert call.await_count == 2
    deck = Presentation(io.BytesIO(render(content)[0][0].data))
    text = " ".join(shape.text for shape in deck.slides[0].shapes if shape.has_text_frame)
    assert "…" not in text and "Record the inspection findings." in text


def test_semantic_icon_catalog_is_complete_colored_and_editable_in_powerpoint():
    from typing import get_args
    from app.studio.plan import Icon
    from app.studio.visual import ICONS, Scene, icon_colors
    from app.studio.render import _draw_slide

    assert set(get_args(Icon)) == set(ICONS) and len(ICONS) == 32
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    scene = Scene(1280, 720, False)
    for index, name in enumerate(ICONS):
        scene.icon(name, 25 + index % 8 * 150, 25 + index // 8 * 150, 64, *icon_colors(name))
    _draw_slide(slide, scene)
    colors = {str(shape.line.color.rgb) for shape in slide.shapes}
    assert len(colors) >= 6
    assert len(slide.shapes) < 180  # Curves stay one editable path, not hundreds of line objects.
    assert any(shape._element.xpath(".//a:custGeom") for shape in slide.shapes)
    assert not slide.shapes._spTree.xpath(".//p:pic")
    scene.raster()  # All sampled SVG geometry also supports the local preview renderer.


def test_slide_repair_prefers_requested_count_over_an_unnecessarily_larger_deck():
    section = {"title": "Review", "lines": [
        {"text": "Review the requested topic.", "role": "proposal", "icon": "search"},
        {"text": "Identify supporting documents.", "role": "proposal", "icon": "book"},
    ]}
    too_long = {"title": "Review", "language": "en", "sections": [section] * 6}
    corrected = {**too_long, "sections": [section] * 2}
    call = AsyncMock(side_effect=[json.dumps(too_long), json.dumps(corrected)])
    content = asyncio.run(make_plan(call, {}, "slides", [{"role": "user", "content": "Make three slides"}],
                                    {}, {}, {}, False))
    assert call.await_count == 2 and len(content.plan.sections) == 2
    assert not content.evidence_gap and content.requested_slides == 3


@pytest.mark.parametrize("language", ["fa", "en"])
def test_deck_styles_use_the_same_editable_v3_cover_and_preserve_full_titles(language):
    from app.studio.layouts import cover_scene

    title = ("مرور پایش و نگهداری پمپ گردش آب P-204" if language == "fa"
             else "Monitoring and maintenance of the circulating water pump P-204")
    scenes = []
    for style in ("briefing", "technical", "editorial"):
        raw = {"title": title, "language": language, "style": style, "cover_icon": "wrench",
               "sections": [{"title": "Review", "icon": "wrench", "lines": [
                   {"text": "Review the maintenance findings.", "role": "proposal", "icon": "clipboard"},
                   {"text": "Compare the findings with the previous inspection.", "role": "proposal"},
               ]}]}
        content = validate_plan("slides", json.dumps(raw), {}, {}, {}, False)
        scene = cover_scene(content)
        scenes.append(scene.commands)
        assert not any(command[0] == "image" for command in scene.commands)
        visible = " ".join(command[1] for command in scene.commands if command[0] == "text")
        assert title in visible and "…" not in visible
        deck = Presentation(io.BytesIO(render(content)[0][0].data))
        assert len(deck.slides) == 2
        assert deck.slides[0].name == "cover"
        assert title in deck.slides[0].notes_slide.notes_text_frame.text
        cover_text = " ".join(shape.text for shape in deck.slides[0].shapes if shape.has_text_frame)
        assert "Review" in cover_text and "Review the maintenance findings." in cover_text
        assert deck.slides[0].shapes._spTree.xpath(".//a:custGeom")
    assert all(scene == scenes[0] for scene in scenes)


@pytest.mark.parametrize("language", ["fa", "en"])
def test_powerpoint_body_uses_native_justified_paragraphs_and_smaller_fonts(language):
    from app.studio.layouts import slide_scenes

    text = ("پایش وضعیت تجهیز و بررسی سوابق نگهداری برای برنامه‌ریزی بازدید بعدی در پرونده ثبت شود. "
            "تیم بهره‌برداری مشاهدات را همراه با شرایط کارکرد تجهیز بررسی کند." if language == "fa" else
            "Review the equipment condition and maintenance records before planning the next inspection. "
            "Record the observations together with the equipment operating conditions for the team.")
    extra = ("سوابق بازدید قبلی و مشاهدات مربوط به تجهیز بررسی شوند." if language == "fa"
             else "Check the previous inspection record and review the observations for the equipment.")
    raw = {"title": "Inspection review", "language": language, "sections": [{
        "title": "Findings", "layout": "comparison", "lines": [
            {"text": text, "role": "proposal", "icon": "clipboard"},
            {"text": extra, "role": "proposal", "icon": "wrench"},
        ],
    }]}
    content = validate_plan("slides", json.dumps(raw), {}, {}, {}, False)
    scene = list(slide_scenes(content))[1]
    assert any(command[0] == "paragraph" and len(command[1]) > 1 for command in scene.commands)
    deck = Presentation(io.BytesIO(render(content)[0][0].data))
    slide = deck.slides[1]
    paragraphs = [p for shape in slide.shapes if shape.has_text_frame for p in shape.text_frame.paragraphs]
    justified = [p for p in paragraphs if p.alignment == PP_ALIGN.JUSTIFY]
    assert len(justified) == 2
    assert all(p._p.pPr.get("rtl") == ("1" if language == "fa" else "0") for p in justified)
    assert all(not p._p.xpath("./a:br") for p in justified)
    assert all(shape.text_frame.word_wrap for shape in slide.shapes if shape.has_text_frame
               and any(p.alignment == PP_ALIGN.JUSTIFY for p in shape.text_frame.paragraphs))
    assert max(run.font.size.pt for p in paragraphs for run in p.runs) <= 25.5
    assert all(max(run.font.size.pt for run in p.runs) <= 18 for p in justified)


@pytest.mark.parametrize("kind,count", [("report", 13), ("infographic", 7), ("mindmap", 7)])
def test_excess_sections_trigger_repair_instead_of_silent_content_loss(kind, count):
    raw = {"title": "Review", "sections": [{"title": f"Topic {index}", "lines": [
        {"text": "Review the supporting material.", "role": "proposal"},
    ]} for index in range(count)]}
    with pytest.raises(ValueError, match="consolidate the content"):
        validate_plan(kind, json.dumps(raw), {}, {}, {}, False)


def test_generic_cover_icons_fall_back_to_industrial_art_instead_of_bullseyes():
    from app.studio.layouts import cover_scene

    scenes = []
    for icon in ("target", "factory"):
        raw = {"title": "Industrial review", "sections": [{"title": "Review", "icon": icon,
               "lines": [{"text": "Review the equipment records.", "role": "proposal"}]}]}
        scenes.append(cover_scene(validate_plan("slides", json.dumps(raw), {}, {}, {}, False)).commands)
    assert scenes[0] == scenes[1]


def test_studio_revision_requires_approval_of_the_exact_version(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    monkeypatch.setattr("app.studio.render._soffice", lambda: None)

    async def designer(provider, messages, **kwargs):
        inputs = json.loads(messages[1]["content"])
        previous = inputs.get("previous_draft")
        if previous is None:
            title = "Maintenance findings"
            text = "The inspection team logged its findings."
        else:
            assert previous["title"] == "Maintenance findings"
            assert inputs["conversation"][-1]["content"] == "Focus the report on the operator rounds."
            title = "Operator rounds"
            text = "The report covers the observations recorded during operator rounds."
        return json.dumps({
            "title": title, "language": "en",
            "sections": [{"title": "Scope", "lines": [{"text": text, "role": "description"}]}],
        })

    compose = AsyncMock(side_effect=designer)
    monkeypatch.setattr("app.studio.jobs.complete", compose)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Prepare a maintenance report.", "artifact": "report", "knowledge": False,
    }))
    endpoint = f'/api/studio/{job["id"]}'
    file_url = endpoint + "/files/report.docx"
    assert client.post(endpoint + "/approve", json={"version": "not-ready"}).status_code == 409
    assert asyncio.run(process_one())
    initial = client.get(endpoint).json()
    assert initial["status"] == "review" and initial["draft"]["title"] == "Maintenance findings"
    first = initial["draft"]["version"]
    assert client.get(file_url).status_code == 404
    assert not asyncio.run(process_one())
    with DB() as db:
        assert db.get(StudioFile, (job["id"], "report.docx")) is None

    note = "Focus the report on the operator rounds."
    response = client.post(endpoint + "/revise", json={"version": first, "message": note})
    assert response.json()["status"] == "queued"
    assert client.post(endpoint + "/approve", json={"version": first}).status_code == 409
    assert asyncio.run(process_one())
    saved = client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["attributes"]["studio"]
    assert saved["status"] == "review" and saved["draft"]["title"] == "Operator rounds"
    assert saved["feedback"] == [note]
    final = saved["draft"]["version"]
    assert final != first
    assert client.get(file_url).status_code == 404
    assert client.post(endpoint + "/approve", json={"version": first}).status_code == 409
    assert client.post(endpoint + "/revise", json={"version": first, "message": "Stale edit"}).status_code == 409

    approval = {"version": final}
    assert client.post(endpoint + "/approve", json=approval).json()["phase"] == "render"
    assert client.post(endpoint + "/approve", json=approval).status_code == 200
    assert asyncio.run(process_one()) and not asyncio.run(process_one())
    word = Document(io.BytesIO(client.get(file_url).content))
    assert word.core_properties.title == saved["draft"]["title"]
    assert saved["draft"]["sections"][0]["lines"][0]["text"] in " ".join(
        word.element.body.xpath(".//w:t/text()")
    )
    assert compose.await_count == 2
    assert "draft" not in client.get(endpoint).json()


def test_draft_figure_and_render_recheck_the_source_grant(admin_client, monkeypatch):
    client = admin_client
    provider_config(client)
    monkeypatch.setattr("app.studio.jobs._staged_research", lambda *args: False)
    image = io.BytesIO()
    Image.new("RGB", (70, 40), "white").save(image, "PNG")
    upload = client.post("/api/attachments", files={"file": ("pump.png", image.getvalue(), "image/png")})
    assert upload.status_code == 200 and asyncio.run(ingest())
    attached = upload.json()["id"]
    compose = AsyncMock(return_value=json.dumps({
        "title": "Pump diagram", "sections": [{"title": "Pump components", "figure": "F1"}],
    }))
    monkeypatch.setattr("app.studio.jobs.complete", compose)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    job = job_event(client.post(f"/api/conversations/{conversation}/messages", json={
        "message": "Prepare an infographic from the pump diagram.", "artifact": "infographic",
        "knowledge": False, "attachments": [attached],
    }))
    assert asyncio.run(process_one())
    endpoint = f'/api/studio/{job["id"]}'
    current = client.get(endpoint).json()
    assert current["status"] == "review"
    draft = current["draft"]
    assert draft["sections"][0]["figure"]["id"] == "F1"
    figure = endpoint + "/draft/figures/F1?version=" + draft["version"]
    assert client.get(figure).headers["content-type"] == "image/jpeg"
    assert client.get(figure + "stale").status_code == 404
    assert client.post(endpoint + "/approve", json={"version": draft["version"]}).status_code == 200
    with DB() as db:
        db.get(StoredDocument, attached).status = "failed"
        db.commit()
    assert asyncio.run(process_one())
    assert client.get(figure).status_code == 404
    assert client.get(endpoint).json()["status"] == "error"
    assert client.get(endpoint + "/files/infographic.pdf").status_code == 404
    compose.assert_awaited_once()
