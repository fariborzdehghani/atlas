"""Store the approved Studio content separately from generated files."""

from dataclasses import asdict
from hashlib import sha256

from ..modules.figures import figure_file
from ..modules.registry import asset_owner
from ..providers import ProviderError
from .layouts import cover_details
from .plan import Chart, Evidence, Figure, Plan, StudioContent
from .visual import source_image


def freeze(content, version):
    return {
        "version": version,
        "plan": content.plan.model_dump(mode="json"),
        "sources": {key: {**asdict(source), "text": ""} for key, source in content.sources.items()},
        "figures": {key: {"title": figure.title, "reference": figure.reference,
                          "source": figure.source.ident, "digest": sha256(figure.data).hexdigest()}
                    for key, figure in content.figures.items()},
        "charts": {str(key): {**asdict(chart), "source": chart.source.ident}
                   for key, chart in content.charts.items()},
        "mode": content.mode,
        "evidence_gap": content.evidence_gap,
        "single_slide": content.single_slide,
        "requested_slides": content.requested_slides,
    }


def _content(kind, snapshot, figures=None):
    sources = {key: Evidence(**entry) for key, entry in snapshot["sources"].items()}
    if figures is None:
        figures = {key: Figure(key, sources[entry["source"]], b"", entry["title"], entry["reference"])
                   for key, entry in snapshot["figures"].items()}
    charts = {int(key): Chart(**{**entry, "source": sources[entry["source"]]})
              for key, entry in snapshot["charts"].items()}
    return StudioContent(kind, Plan.model_validate(snapshot["plan"]), sources, figures, charts,
                         snapshot["mode"], snapshot["evidence_gap"], snapshot["single_slide"],
                         snapshot["requested_slides"])


def references(content, section, chart=None):
    ids = [line.source for line in section.lines if line.source]
    if section.figure:
        ids.append(content.figures[section.figure].source.ident)
    if chart:
        ids.append(chart.source.ident)
    return [
        f"[{ident}] {content.sources[ident].caption(content.plan.language)}"
        for ident in dict.fromkeys(ids)
    ]


def public_draft(kind, snapshot):
    content = _content(kind, snapshot)
    plan = content.plan
    sections = []
    for index, section in enumerate(plan.sections):
        chart = content.charts.get(index)
        figure = content.figures.get(section.figure)
        sections.append({
            "title": plan.title if content.single_slide else section.title,
            "lines": [{"text": line.text, "role": line.role, "source": line.source} for line in section.lines],
            "references": references(content, section, chart),
            **({"figure": {"id": figure.ident, "title": figure.title}} if figure else {}),
            **({"chart": {"label": chart.label, "heading": chart.heading,
                          "rows": [[label, value] for label, value, _ in chart.rows]}} if chart else {}),
        })
    cover = cover_details(content) if kind == "slides" and not content.single_slide else []
    return {
        "version": snapshot["version"], "title": plan.title, "subtitle": plan.subtitle,
        "language": plan.language, "cover": cover, "sections": sections,
    }


def read_figure(db, user, cfg, snapshot, figure_id):
    entry = snapshot["figures"][figure_id]
    evidence = Evidence(**snapshot["sources"][entry["source"]])
    try:
        _, path, _ = figure_file(db, user, cfg, entry["reference"], {evidence.document_id})
        data = source_image(path)
        if sha256(data).hexdigest() != entry["digest"]:
            raise ValueError("Reviewed source figure changed")
    except (KeyError, ValueError, OSError, PermissionError) as error:
        raise ProviderError("تصویر منبع تغییر کرده یا در دسترس نیست. پیش‌نویس را دوباره آماده کنید.") from error
    return Figure(figure_id, evidence, data, entry["title"], entry["reference"])


def load_for_render(db, user, cfg, kind, snapshot):
    for chart in snapshot["charts"].values():
        if ref := chart.get("reference"):
            source = snapshot["sources"][chart["source"]]
            try:
                asset_owner(db, user, cfg, ref, {source["document_id"]})
            except (KeyError, ValueError, OSError, PermissionError) as error:
                raise ProviderError("جدول منبع در دسترس نیست. پیش‌نویس را دوباره آماده کنید.") from error
    figures = {key: read_figure(db, user, cfg, snapshot, key) for key in snapshot["figures"]}
    return _content(kind, snapshot, figures)
