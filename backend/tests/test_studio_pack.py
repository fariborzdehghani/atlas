"""Studio gallery coverage using the production validation and export paths."""

import io
import json
from dataclasses import replace

import pytest
from docx import Document
from PIL import Image, ImageDraw
from pptx import Presentation
from pypdf import PdfReader

from app.studio.layouts import infographic_scene, mindmap_scene, select_template, slide_scenes
from app.studio.plan import Evidence, Figure, Table, validate_plan
from app.studio.render import render
from app.studio.report_preview import report_preview
from app.studio.slide_templates import REGISTRY, template_candidates

SLIDES = tuple(REGISTRY)
MINDMAPS = ("radial", "tree", "cluster", "branching_journey")
INFOGRAPHICS = ("dashboard", "timeline", "comparison", "process", "figure_focus", "editorial")
REPORTS = ("executive_brief", "technical", "editorial")


def example(language, kind, templates):
    rtl = language == "fa"
    title = "مرور برنامهٔ نگهداری تجهیزات" if rtl else "Equipment maintenance review"
    labels = (("بازرسی دوره‌ای", "ثبت مشاهدات", "بازبینی سوابق", "پیگیری اقدام") if rtl
              else ("Routine inspection", "Record observations", "Review the log", "Follow up"))
    facts = (("آب‌بندی پمپ در بازدید دوره‌ای بررسی می‌شود.",
              "نتایج بازدید با شناسهٔ تجهیز در پرونده ثبت می‌شود.",
              "تیم نگهداری سوابق تعمیر را قبل از بازدید بررسی می‌کند.",
              "مشاهدات همراه با شرایط کارکرد تجهیز ثبت می‌شوند.") if rtl else
             ("Inspect the pump seal during routine rounds.",
              "Record observations with the equipment identifier.",
              "Review maintenance records before each inspection.",
              "Record the operating conditions with the findings."))
    source = Evidence("S1", "maintenance", "دفترچهٔ نگهداری" if rtl else "Maintenance manual",
                      7, " ".join(facts))
    chart_source = Evidence("S2", "log", "دفتر ثبت بازرسی" if rtl else "Inspection log", 4, "8 12 6")
    table = Table("T1", chart_source, ["دوره", "تعداد بازدید"] if rtl else ["Period", "Number of visits"],
                  [[labels[i], n] for i, n in enumerate(("8", "12", "6"))])
    drawing = io.BytesIO()
    canvas = Image.new("RGB", (600, 290), "#EAF0FC")
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((70, 92, 530, 230), 32, fill="#F4F7FC", outline="#24395F", width=4)
    draw.line([(20, 155), (150, 155), (230, 104), (375, 104), (455, 155), (580, 155)],
              fill="#4267C7", width=7)
    for center in (185, 300, 415):
        draw.ellipse((center - 30, 130, center + 30, 190), fill="#E6F3F1", outline="#238C84", width=4)
    canvas.save(drawing, format="PNG")
    figure = Figure("F1", source, drawing.getvalue(), "شماتیک پمپ" if rtl else "Pump schematic")

    def section(index, label, template, *, line_count=3):
        seq = tuple(facts[(index + j) % len(facts)] for j in range(line_count))
        return {"title": label, "template": template if kind == "slides" else "auto",
                "icon": ("wrench", "clipboard", "settings", "check")[index % 4],
                "lines": [{"text": fact, "quote": fact, "source": "S1",
                           "icon": ("droplet", "clipboard", "wrench", "check")[j % 4]}
                          for j, fact in enumerate(seq)]}

    if kind == "slides":
        sections = [section(i, labels[i % len(labels)], template) for i, template in enumerate(templates)]
        for item, template in zip(sections, templates):
            if template in {"process_roadmap", "ribbon_flow"}:
                item["layout"] = "process"
            elif template == "comparison_matrix":
                item["layout"] = "comparison"
            elif template == "figure_focus":
                item["figure"] = "F1"
            elif template == "kpi_strip":
                item["chart"] = dict(table="T1", label_column=0, value_column=1, rows=[0, 1, 2])
    else:
        selected, = templates
        sections = [section(i, label, "auto") for i, label in enumerate(labels)]
        if selected in {"timeline", "process", "branching_journey"}:
            sections[0]["layout"] = "process"
        if selected == "comparison":
            sections[0]["layout"] = "comparison"
        if kind in {"infographic", "report"} and selected not in {"process", "timeline"}:
            sections[2]["chart"] = dict(table="T1", label_column=0, value_column=1, rows=[0, 1, 2])
            if kind == "report" or selected == "figure_focus":
                sections[1]["figure"] = "F1"
    payload = {"title": title, "subtitle": "برنامهٔ بازدید و ثبت سوابق" if rtl else "Inspection and record keeping",
               "theme": "indigo", "cover_icon": "layers", "language": language, "sections": sections}
    if kind != "slides":
        payload[f"{kind}_template"] = templates[0]
    return validate_plan(kind, json.dumps(payload), {"S1": source, "S2": chart_source},
                         {"F1": figure}, {"T1": table}, True)


def visible(scene):
    return " ".join(command[1] if command[0] == "text" else " ".join(command[1])
                    for command in scene.commands if command[0] in {"text", "paragraph"})


@pytest.mark.parametrize("language", ["fa", "en"])
def test_all_v3_compositions_export_a_full_editable_gallery(language):
    content = example(language, "slides", SLIDES)
    scenes = list(slide_scenes(content))
    assert len(scenes) == 14
    files, warning = render(content)
    deck = Presentation(io.BytesIO(files[0].data))
    assert len(deck.slides) == len(scenes) and not warning
    fingerprints = set()
    for index, (section, template) in enumerate(zip(content.plan.sections, SLIDES)):
        chart = content.charts.get(index)
        figure = content.figures.get(section.figure)
        assert template_candidates(content, section, index, {}, None, chart=chart, figure=figure)[0] == template
        scene = scenes[index + 1]
        slide = deck.slides[index + 1]
        assert slide.name == scene.template == files[index + 2].template == template
        assert all(line.text in visible(scene) for line in section.lines)
        assert "[S1]" not in slide.notes_slide.notes_text_frame.text
        assert any(shape.has_text_frame for shape in slide.shapes)
        assert bool(slide.shapes._spTree.xpath(".//p:pic")) == bool(figure)
        fingerprints.add(tuple((item[0], *item[1:5]) for item in scene.commands if item[0] in {"rect", "ellipse"}))
        assert scene.raster().size == (1280, 720)
    assert len(fingerprints) == len(SLIDES)


@pytest.mark.parametrize("language", ["fa", "en"])
@pytest.mark.parametrize(("kind", "template"), [
    *(("mindmap", name) for name in MINDMAPS),
    *(("infographic", name) for name in INFOGRAPHICS),
    *(("report", name) for name in REPORTS),
])
def test_output_template_preserves_evidence_and_export_format(language, kind, template):
    content = example(language, kind, (template,))
    assert select_template(content) == template
    outputs, _ = render(content)
    assert {file.template for file in outputs} == {template}
    files = {f.name: f.data for f in outputs}
    if kind == "report":
        report = Document(io.BytesIO(files["report.docx"]))
        assert report.inline_shapes
        assert any(len(table.columns) == 2 for table in report.tables)
        assert report.sections[0].footer.paragraphs[0]._p.xpath(".//w:fldSimple")
        body = "\n".join("".join(p.xpath(".//w:t/text()")) for p in report.element.body.xpath(".//w:p"))
        office_marks = dict.fromkeys(map(ord, "\u200e\u202a\u202c"))
        body = body.translate(office_marks)
        assert "[S1]" not in body and "[S2]" not in body
        assert all(line.text in body for section in content.plan.sections for line in section.lines)
        preview = report_preview(files["report.docx"])
        assert preview["language"] == language
        assert [block["text"] for block in preview["blocks"] if block["kind"] == "heading"] == [
            section.title for section in content.plan.sections
        ]
        figure, = [block for block in preview["blocks"] if block["kind"] == "figure"]
        assert figure["src"].startswith("data:image/png;base64,") and figure["alt"]
        table, = [block for block in preview["blocks"] if block["kind"] == "table"]
        assert table["rows"][-1][-1].translate(office_marks) == "6"
        return
    scene = (mindmap_scene if kind == "mindmap" else infographic_scene)(content)
    assert all(line.text in visible(scene) for section in content.plan.sections for line in section.lines)
    assert "[S1]" not in visible(scene) and "[S2]" not in visible(scene)
    with Image.open(io.BytesIO(files[f"{kind}.png"])) as png:
        assert png.size == (scene.width, scene.height)
    assert len(PdfReader(io.BytesIO(files[f"{kind}.pdf"])).pages) == 1
    assert files[f"{kind}.svg"].startswith(b"<svg")
    assert b"[S1]" not in files[f"{kind}.svg"] and b"[S2]" not in files[f"{kind}.svg"]
    if kind == "mindmap":
        assert scene.svg(with_font=False).encode() in files["mindmap.html"]
        assert b"[S1]" not in files["mindmap.html"] and b"[S2]" not in files["mindmap.html"]


@pytest.mark.parametrize(("kind", "template"), [
    ("mindmap", "branching_journey"), ("infographic", "figure_focus"), ("report", "technical"),
])
def test_auto_uses_validated_content_deterministically(kind, template):
    content = example("en", kind, (template,))
    auto = replace(content, plan=content.plan.model_copy(update={f"{kind}_template": "auto"}))
    assert [select_template(auto) for _ in range(3)] == [template] * 3


@pytest.mark.parametrize("language", ["fa", "en"])
def test_gallery_is_the_default_for_dense_slides(language):
    content = example(language, "slides", ("hero_insight", "mosaic", "spotlight", "magazine_editorial"))
    sections = []
    for section in content.plan.sections:
        extra = [line.model_copy(update={"text": f"{line.text} · {index + 1}"})
                 for index, line in enumerate(section.lines)]
        sections.append(section.model_copy(update={"lines": [*section.lines, *extra], "template": "auto"}))
    content = replace(content, plan=content.plan.model_copy(update={"sections": sections}))
    scenes = list(slide_scenes(content))[1:]
    assert all(scene.template in SLIDES for scene in scenes)
    assert len({scene.template for scene in scenes}) >= 2
    for section, scene in zip(sections, scenes, strict=True):
        assert all(line.text in visible(scene) for line in section.lines)
