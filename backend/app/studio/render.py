"""Editable Office exports and self-contained graphical downloads."""

import io
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from docx import Document
from docx.enum.table import WD_TABLE_DIRECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.packuri import PackURI as WordURI
from docx.opc.part import Part as WordPart
from docx.oxml import OxmlElement as WordElement
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches as WordInches, Pt as WordPt, RGBColor as WordColor
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.packuri import PackURI
from pptx.opc.package import Part
from pptx.oxml.ns import qn as pptx_qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt
from pypdf import PdfReader

from ..config import settings
from ..office import soffice as _soffice
from .layouts import (
    cover_details, infographic_scene, limitations, line_text, mindmap_html, mindmap_scene,
    select_template, slide_scenes, words,
)
from .visual import ACCENT_SURFACES, FONTS, FONT_NAME, INK, MUTED, PALETTES, WHITE, icon_image
from .plan import clean_plan_text
from .slide_count import MIN_SLIDE_ITEMS, SlideItemsError, require_slide_count, underfilled_slides

log = logging.getLogger("atlas.studio.render")

MIME = {
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "svg": "image/svg+xml",
    "png": "image/png",
    "pdf": "application/pdf",
    "html": "text/html; charset=utf-8",
}
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_LTR_RUNS = re.compile(r"([\x21-\x7e]+(?: +[\x21-\x7e]+)*)")


@dataclass(frozen=True)
class Export:
    name: str
    label: str
    data: bytes
    preview: bool = False
    download: bool = True
    template: str = ""

    @property
    def mime(self):
        return MIME[self.name.rsplit(".", 1)[-1]]


def raster_bytes(image, kind="PNG"):
    output = io.BytesIO()
    image.save(output, format=kind, **({"resolution": 120} if kind == "PDF" else {}))
    return output.getvalue()


def _unit(px):
    return Inches(px / 96)


def _color(hex_color):
    return RGBColor.from_string(hex_color.removeprefix("#"))


def _slide_shape(slide, shape_type, area, fill, stroke=None):
    obj = slide.shapes.add_shape(shape_type, *map(_unit, area))
    for effect in obj._element.xpath("p:style/a:effectRef"):
        effect.set("idx", "0")
    obj.fill.solid()
    obj.fill.fore_color.rgb = _color(fill)
    if stroke:
        obj.line.color.rgb = _color(stroke)
        obj.line.width = Pt(.65)
    else:
        obj.line.fill.background()
    return obj


def _office_runs(text, rtl):
    if not rtl:
        yield text, False
        return
    for index, part in enumerate(_LTR_RUNS.split(text)):
        if not part:
            continue
        # Explicit LTR embedding keeps identifiers such as P-204 and [S2]
        # intact in Office's bidirectional paragraph layout.
        yield ("\u200e\u202a" + part + "\u202c\u200e", False) if index % 2 else (part, True)


def _draw_slide(slide, scene):
    for name, *args in scene.commands:
        if name == "rect":
            x, y, w, h, color, radius, stroke = args
            obj = _slide_shape(slide, MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
                               (x, y, w, h), color, stroke)
            if radius:
                obj.adjustments[0] = min(.5, radius / min(w, h))
        elif name == "ellipse":
            x, y, w, h, color = args
            _slide_shape(slide, MSO_SHAPE.OVAL, (x, y, w, h), color)
        elif name == "path":
            points, color, width = args
            if len(points) == 2:
                line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *map(_unit, (*points[0], *points[1])))
            else:
                # One editable freeform per icon path, rather than hundreds of
                # separate connectors for the sampled curves.
                vertices = [(x * 100, y * 100) for x, y in points]
                builder = slide.shapes.build_freeform(*vertices[0], scale=_unit(1) / 100)
                closed = all(abs(a - b) < .1 for a, b in zip(vertices[0], vertices[-1]))
                builder.add_line_segments(vertices[1:-1] if closed else vertices[1:], close=closed)
                line = builder.convert_to_shape()
                line.fill.background()
            line.line.color.rgb = _color(color)
            line.line.width = Pt(width * .75)
            line.line._get_or_add_ln().set("cap", "rnd")
            line.line._get_or_add_ln().append(OxmlElement("a:round"))
            for effect in line._element.xpath("p:style/a:effectRef"):
                effect.set("idx", "0")
        elif name == "image":
            data, x, y, w, h = args
            slide.shapes.add_picture(io.BytesIO(data), *map(_unit, (x, y, w, h)))
        elif name in {"text", "paragraph"}:
            if name == "paragraph":
                lines, x, y, w, size, color, bold, step = args
                align = "justify"
                # Hard-coded line breaks prevent PowerPoint from justifying
                # the lines. Let its paragraph engine wrap the complete prose.
                values = [" ".join(lines)]
            else:
                value, x, y, w, size, color, bold, align = args
                lines, step = [value], size * 1.39
                values = lines
            height = (len(lines) - 1) * step + size * 1.5
            frame = slide.shapes.add_textbox(*map(_unit, (x, y + size * .04, w, height))).text_frame
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
            if name == "paragraph":
                # Justified glyphs can overhang the text range in Office.
                # Keep a small inset so they stay inside their allocated area.
                frame.margin_left = frame.margin_right = Pt(4.5)
            frame.auto_size = MSO_AUTO_SIZE.NONE
            frame.vertical_anchor = MSO_ANCHOR.TOP
            frame.word_wrap = name == "paragraph"
            paragraph = frame.paragraphs[0]
            paragraph.alignment = {"left": PP_ALIGN.LEFT, "right": PP_ALIGN.RIGHT, "center": PP_ALIGN.CENTER,
                                   "justify": PP_ALIGN.JUSTIFY}[align]
            paragraph.line_spacing = Pt(step * .75)
            paragraph.space_before = paragraph.space_after = Pt(0)
            paragraph._p.get_or_add_pPr().set("rtl", "1" if scene.rtl else "0")
            for value in values:
                for text, run_rtl in _office_runs(value, scene.rtl):
                    run = paragraph.add_run()
                    run.text = text
                    run.font.name, run.font.size, run.font.bold = FONT_NAME, Pt(size * .75), bold
                    run.font.color.rgb = _color(color)
                    props = run._r.get_or_add_rPr()
                    props.set("lang", "fa-IR" if run_rtl else "en-US")
                    for script in ("a:ea", "a:cs"):
                        element = OxmlElement(script)
                        element.set("typeface", FONT_NAME)
                        props.append(element)


def _embed_presentation_font(deck):
    embedded = OxmlElement("p:embeddedFontLst")
    font = OxmlElement("p:embeddedFont")
    typeface = OxmlElement("p:font")
    typeface.set("typeface", FONT_NAME)
    font.append(typeface)
    for weight in ("Regular", "Bold"):
        name = f"Vazirmatn-{weight}.eot"
        part = Part(PackURI(f"/ppt/fonts/{weight.lower()}.fntdata"), "application/x-fontdata",
                    deck.part.package, (FONTS / name).read_bytes())
        relationship = deck.part.relate_to(part, OFFICE_REL + "font")
        entry = OxmlElement("p:" + weight.lower())
        entry.set(pptx_qn("r:id"), relationship)
        font.append(entry)
    embedded.append(font)
    deck._element.insert_element_before(embedded, "p:custShowLst", "p:photoAlbum", "p:custDataLst",
                                        "p:defaultTextStyle", "p:extLst")
    deck._element.set("embedTrueTypeFonts", "1")


def presentations(content):
    require_slide_count(len(content.plan.sections) + (not content.single_slide), content.requested_slides)
    if underfilled_slides(content) or (not content.single_slide and len(cover_details(content)) + 1 < MIN_SLIDE_ITEMS):
        raise SlideItemsError()
    deck = Presentation()
    deck.slide_width, deck.slide_height = _unit(1280), _unit(720)
    deck.core_properties.title = content.plan.title
    deck.core_properties.author = "Atlas"
    _embed_presentation_font(deck)
    previews = []
    for index, scene in enumerate(slide_scenes(content), 1):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.name = scene.template
        _draw_slide(slide, scene)
        section_index = index - (1 if content.single_slide else 2)
        section = content.plan.sections[section_index] if section_index >= 0 else None
        notes = [section.title if section else content.plan.title]
        if section:
            notes.extend(line_text(content, line) for line in section.lines)
        notes.append(limitations(content))
        slide.notes_slide.notes_text_frame.text = "\n\n".join(filter(None, notes))
        image = scene.raster()
        image.thumbnail((960, 540), Image.Resampling.LANCZOS)
        previews.append(Export(f"slide-{index}.png", f"اسلاید {index}", raster_bytes(image),
                               preview=True, download=False, template=scene.template))
    stream = io.BytesIO()
    require_slide_count(len(deck.slides), content.requested_slides)
    deck.save(stream)
    return [Export("presentation.pptx", "پاورپوینت", stream.getvalue()), *previews], ""


def _word_run(paragraph, text, size, color, rtl, *, bold=False):
    for value, run_rtl in _office_runs(text, rtl):
        run = paragraph.add_run(value)
        run.font.name = FONT_NAME
        run.font.size = WordPt(size)
        run.font.bold = bold
        run.font.color.rgb = WordColor.from_string(color.removeprefix("#"))
        run.font.rtl = run_rtl
        props = run._element.get_or_add_rPr()
        props.rFonts.set(qn("w:cs"), FONT_NAME)
        props.rFonts.set(qn("w:eastAsia"), FONT_NAME)
        for tag, val in (("w:szCs", str(round(size * 2))), ("w:bCs", "1" if bold else "0")):
            element = WordElement(tag)
            element.set(qn("w:val"), val)
            props.append(element)
        lang = WordElement("w:lang")
        lang.set(qn("w:val"), "fa-IR" if run_rtl else "en-US")
        lang.set(qn("w:bidi"), "fa-IR")
        props.append(lang)


def _direction(paragraph, rtl):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if rtl:
        bidi = WordElement("w:bidi")
        props = paragraph._p.get_or_add_pPr()
        props.insert_element_before(bidi, "w:spacing", "w:ind", "w:jc", "w:rPr")
        # In bidi paragraphs, start is the physical right margin.
        props.jc.set(qn("w:val"), "start")


def _shade(cell, color):
    shade = WordElement("w:shd")
    shade.set(qn("w:fill"), color.removeprefix("#"))
    cell._tc.get_or_add_tcPr().append(shade)


def _embed_word_font(doc):
    table = doc.part.part_related_by(OFFICE_REL + "fontTable")
    root = parse_xml(table.blob)
    face = WordElement("w:font")
    face.set(qn("w:name"), FONT_NAME)
    for weight in ("Regular", "Bold"):
        data = bytearray((FONTS / f"Vazirmatn-{weight}.ttf").read_bytes())
        key = uuid5(NAMESPACE_URL, f"https://rastikerdar.github.io/vazirmatn/v33.003/{weight}")
        # OOXML stores the first 32 bytes XORed with the reversed font key.
        reverse = key.bytes[::-1]
        for index in range(32):
            data[index] ^= reverse[index % 16]
        part = WordPart(
            WordURI(f"/word/fonts/Vazirmatn-{weight}.odttf"),
            "application/vnd.openxmlformats-officedocument.obfuscatedFont",
            bytes(data), doc.part.package,
        )
        reference = WordElement("w:embed" + weight)
        reference.set(qn("r:id"), table.relate_to(part, OFFICE_REL + "font"))
        reference.set(qn("w:fontKey"), "{" + str(key).upper() + "}")
        face.append(reference)
    root.append(face)
    from lxml import etree
    table._blob = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
    doc.settings._element.insert_element_before(WordElement("w:embedTrueTypeFonts"), "w:defaultTabStop", "w:compat")


@dataclass(frozen=True)
class ReportStyle:
    title_size: int
    heading_size: int
    body_size: float
    leading: float
    margin: float


REPORT_STYLES = {
    "executive_brief": ReportStyle(29, 17, 11.5, 1.32, .82),
    "technical": ReportStyle(25, 15, 10.5, 1.29, .80),
    "editorial": ReportStyle(34, 18, 12, 1.47, .94),
}


def _word(content):
    plan = content.plan
    dark, primary, soft, bg, accents = PALETTES[plan.theme]
    rtl = plan.language == "fa"
    template = select_template(content)
    treatment = REPORT_STYLES[template]
    doc = Document()
    doc.core_properties.language = plan.language
    doc.core_properties.title = plan.title
    doc.core_properties.author = "Atlas"
    _embed_word_font(doc)
    title_style = doc.styles["Title"].element
    for border in title_style.findall(".//" + qn("w:pBdr")):
        border.getparent().remove(border)
    page = doc.sections[0]
    compact = (len(plan.sections) <= 4 and len(content.figures) <= 1
               and sum(len(line.text) for section in plan.sections for line in section.lines) <= 1300)
    page.top_margin, page.bottom_margin = (WordInches(.72), WordInches(.65)) if compact else (WordInches(.89), WordInches(.78))
    page.left_margin = page.right_margin = WordInches(treatment.margin)
    doc.styles["Normal"].font.name = FONT_NAME
    doc.styles["Normal"].font.size = WordPt(treatment.body_size)
    head = page.header.paragraphs[0]
    _direction(head, rtl)
    _word_run(head, words(content, "اطلس   /   گزارش", "ATLAS   /   REPORT"), 10, primary, rtl, bold=True)

    def para(text, size=None, color=INK, bold=False, *, style=None, keep=False):
        paragraph = doc.add_paragraph(style=style)
        _direction(paragraph, rtl)
        lines = paragraph.paragraph_format
        lines.line_spacing = 1.13 if style == "Title" else treatment.leading
        lines.space_after = WordPt(5 if compact else 8)
        if keep:
            lines.keep_with_next = True
        _word_run(paragraph, text, size or treatment.body_size, color, rtl, bold=bold)
        return paragraph

    para(plan.title, treatment.title_size, dark, True, style="Title", keep=True)
    if plan.subtitle:
        para(plan.subtitle, 14, primary, keep=True)
    if limitations(content):
        para(limitations(content), 10, MUTED)

    for index, section in enumerate(plan.sections):
        accent = accents[index % len(accents)]
        title = doc.add_paragraph(style="Heading 1")
        _direction(title, rtl)
        title.paragraph_format.space_before = WordPt(12 if compact else 17)
        title.paragraph_format.space_after = WordPt(6 if compact else 9)
        title.paragraph_format.keep_with_next = True
        title.add_run().add_picture(io.BytesIO(icon_image(section.icon, accent, 80)), width=WordInches(.20))
        _word_run(title, "  " + section.title, treatment.heading_size, accent, rtl, bold=True)
        highlighted = bool(section.lines) and (
            (template == "executive_brief" and index == 0)
            or (template == "editorial" and index % 2 == 0)
        )
        target = doc
        if highlighted:
            callout = doc.add_table(1, 1)
            if rtl:
                callout.table_direction = WD_TABLE_DIRECTION.RTL
            target = callout.cell(0, 0)
            _shade(target, soft if template == "executive_brief" else ACCENT_SURFACES[index % 4])
        for line_index, line in enumerate(section.lines):
            prefix = words(content, "پیشنهاد · ", "Proposal · ") if line.role == "proposal" else ""
            if section.layout == "process":
                prefix = f"{line_index + 1}. " + prefix
            elif template == "technical" and len(section.lines) > 1:
                prefix = "•  " + prefix
            text = prefix + line.text
            if highlighted and line_index == 0:
                item = target.paragraphs[0]
                _direction(item, rtl)
                item.paragraph_format.space_before = WordPt(9)
                item.paragraph_format.space_after = WordPt(9)
                _word_run(item, text, 12, dark, rtl, bold=True)
            else:
                item = para(text)
            item.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        if section.figure:
            found = content.figures[section.figure]
            with Image.open(io.BytesIO(found.data)) as image:
                max_width = 4.75 if compact else 6.25
                max_height = 2.45 if compact else 4.35
                width = min(max_width, image.width / image.height * max_height)
            pic = doc.add_picture(io.BytesIO(found.data), width=WordInches(width))
            pic._inline.docPr.set("descr", found.title)
            image_paragraph = doc.paragraphs[-1]
            image_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            image_paragraph.paragraph_format.keep_with_next = True
            para(found.title, 10, MUTED, style="Caption")
        chart = content.charts.get(index)
        if chart:
            data = doc.add_table(rows=0, cols=2)
            if rtl:
                data.table_direction = WD_TABLE_DIRECTION.RTL
            data.style = "Light Shading Accent 1"
            for row_index, values in enumerate([(chart.label, chart.heading), *((a, b) for a, b, _ in chart.rows)]):
                row = data.add_row()
                if row_index == 0:
                    row._tr.get_or_add_trPr().append(WordElement("w:tblHeader"))
                for cell, value in zip(row.cells, values):
                    if row_index == 0:
                        _shade(cell, accent)
                    item = cell.paragraphs[0]
                    _direction(item, rtl)
                    _word_run(item, value, 10, WHITE if row_index == 0 else INK, rtl, bold=row_index == 0)
    footer = page.footer.paragraphs[0]
    _direction(footer, rtl)
    _word_run(footer, words(content, "اطلس  /  ", "ATLAS  /  "), 9, MUTED, rtl)
    field = WordElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


def _report_pdf(data):
    executable = _soffice()
    if not executable:
        return None
    with tempfile.TemporaryDirectory(prefix="studio-report-", dir=settings.data_dir) as directory:
        working = Path(directory)
        original = working / "report.docx"
        original.write_bytes(data)
        output = working / "report.pdf"
        try:
            result = subprocess.run(
                [executable, f"-env:UserInstallation={(working / 'profile').resolve().as_uri()}",
                 "--headless", "--convert-to", "pdf", "--outdir", directory, str(original)],
                cwd=working, capture_output=True, timeout=65, check=False,
                **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
            )
            if result.returncode != 0 or not output.is_file() or not 0 < output.stat().st_size < MAX_OUTPUT_BYTES:
                return None
            binary = output.read_bytes()
            return binary if len(PdfReader(io.BytesIO(binary)).pages) else None
        except (OSError, ValueError, subprocess.SubprocessError):
            log.info("Optional Studio report PDF conversion failed", exc_info=True)
            return None
        except Exception:
            log.info("Optional Studio report PDF validation failed", exc_info=True)
            return None


def _report_previews(pdf):
    from pypdfium2 import PdfDocument

    with PdfDocument(pdf) as doc:
        for index in range(min(2, len(doc))):
            page = doc[index]
            bitmap = page.render(scale=min(1.4, 1050 / max(page.get_size())))
            try:
                yield Export(f"page-{index + 1}.png", f"صفحهٔ {index + 1}",
                             raster_bytes(bitmap.to_pil()), preview=True, download=False)
            finally:
                bitmap.close()
                page.close()


def render(content):
    # Drafts saved before this policy can still be approved.
    content = replace(content, plan=clean_plan_text(content.plan))
    warning = ""
    if content.kind == "slides":
        files, warning = presentations(content)
    elif content.kind == "report":
        word = _word(content)
        files = [Export("report.docx", "گزارش Word", word)]
        if pdf := _report_pdf(word):
            files.append(Export("report.pdf", "PDF", pdf))
            try:
                files.extend(_report_previews(pdf))
            except Exception:
                log.info("Optional Studio report preview failed", exc_info=True)
        else:
            warning = "نسخهٔ Word آماده است. تبدیل این گزارش به PDF در دسترس نبود."
    else:
        infographic = content.kind == "infographic"
        stem = "infographic" if infographic else "mindmap"
        scene = infographic_scene(content) if infographic else mindmap_scene(content)
        image = scene.raster()
        files = [
            Export(f"{stem}.svg", "SVG قابل ویرایش", scene.svg().encode()),
            Export(f"{stem}.png", "تصویر PNG", raster_bytes(image), True),
        ]
        files.append(Export(f"{stem}.pdf", "PDF", raster_bytes(image, "PDF")))
        if not infographic:
            files.insert(0, Export("mindmap.html", "نقشهٔ تعاملی", mindmap_html(content, scene)))
    if content.kind != "slides":
        template = select_template(content)
        files = [replace(file, template=template) for file in files]
    if sum(len(file.data) for file in files) > MAX_OUTPUT_BYTES:
        raise ValueError("فایل‌های خروجی از حد مجاز حجم عبور کردند.")
    return files, warning
