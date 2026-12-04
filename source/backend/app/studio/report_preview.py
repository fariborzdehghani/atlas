"""Read a Studio Word export into a full, responsive document preview."""

from base64 import b64encode
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table


def report_preview(data):
    document = Document(BytesIO(data))
    blocks = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            rows = [[cell.text.strip() for cell in row.cells] for row in item.rows]
            if len(rows) == 1 and len(rows[0]) == 1:
                blocks.append({"kind": "callout", "text": rows[0][0]})
            elif rows:
                blocks.append({"kind": "table", "rows": rows})
            continue

        if text := item.text.strip():
            kind = {"Title": "title", "Heading1": "heading", "Caption": "caption"}.get(
                item.style.style_id, "paragraph",
            )
            blocks.append({"kind": kind, "text": text})
            continue

        # Studio writes captions as separate paragraphs and decorates headings
        # with small icons. Only standalone drawings are document figures.
        for drawing in item._p.xpath("./w:r/w:drawing/wp:inline"):
            image = drawing.find(".//" + qn("a:blip"))
            part = item.part.related_parts.get(image.get(qn("r:embed"))) if image is not None else None
            if part is None or part.content_type not in {"image/png", "image/jpeg"}:
                continue
            properties = drawing.find(qn("wp:docPr"))
            alt = properties.get("descr", "") if properties is not None else ""
            encoded = b64encode(part.blob).decode("ascii")
            blocks.append({"kind": "figure", "alt": alt, "src": f"data:{part.content_type};base64,{encoded}"})

    return {"language": document.core_properties.language or "fa", "blocks": blocks}
