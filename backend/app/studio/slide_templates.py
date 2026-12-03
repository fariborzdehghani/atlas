"""Distinct editable compositions for informational slides, selected across a deck.

Template selection changes geometry only. It never creates a process, comparison,
metric, or relationship that was absent from the validated content.
"""

import re
from dataclasses import dataclass

from .visual import AQUA, LINE, MUTED, PALETTES, WARNING, WHITE, Scene, icon_colors


def _tint(color):
    return "#" + "".join(f"{round(255 * .90 + int(color[i:i + 2], 16) * .10):02X}" for i in (1, 3, 5))


def _heading(scene, title, subtitle, dark, accent, *, background=WHITE):
    scene.rect(0, 0, 1280, 720, background)
    scene.rect(1144 if scene.rtl else 68, 44, 68, 6, accent)
    scene.text(title, 68, 68, 1144, 119, 38, dark, bold=True, minimum=24, middle=True)
    if subtitle:
        scene.text(subtitle, 68, 187, 1144, 64, 19, "#D1DBEA" if dark == WHITE else MUTED, minimum=15, justify=True)
    return (264, 358) if subtitle else (208, 414)


def _rows(scene, points, icons, x, y, width, height, accent, *, color=None, maximum=25, marker_colors=None):
    if not points:
        return
    row = height / len(points)
    for index, (point, icon) in enumerate(zip(points, icons)):
        top = y + index * row
        size = min(58, row * .58)
        if row < 36:
            raise ValueError('Insufficient room for evidence rows')
        marker = x + width - size if scene.rtl else x
        if index:
            scene.path([(x, top), (x + width, top)], LINE, 1)
        primary, secondary = marker_colors or icon_colors(icon, index)
        scene.icon(icon, marker, top + (row - size) / 2, size, primary, secondary)
        scene.text(point, x if scene.rtl else x + size + 24, top + 8,
                   width - size - 24, row - 16, maximum, color or PALETTES["indigo"][0],
                   minimum=17, middle=True, justify=True)


def _card(scene, area, value, icon, color, *, dark=None, size=22):
    x, y, w, h = area
    scene.rect(x, y, w, h, dark or _tint(color), 16)
    scene.rect(x, y, w, 5, color)
    marker = min(88 if dark and h > 250 else 56, h * .29)
    ix = x + w - 18 - marker if scene.rtl else x + 18
    scene.icon(icon, ix, y + 16, marker, WHITE if dark else color)
    scene.text(value, x + 18, y + marker + 26, w - 36, h - marker - 36, size,
               WHITE if dark else PALETTES["indigo"][0], minimum=15, middle=True)


def _columns_at(scene, count, x=68, width=1144, gap=20):
    w = (width - gap * (count - 1)) / count
    for i in range(count):
        yield x + (count - 1 - i if scene.rtl else i) * (w + gap), w


def _card_grid(scene, area, points, icons, accents, *, columns, dark=None, size=20):
    x, y, width, height = area
    rows = (len(points) + columns - 1) // columns
    gap = 12
    row_h = (height - (rows - 1) * gap) / rows
    positions = list(_columns_at(scene, columns, x, width, gap))
    for i, point in enumerate(points):
        row, col = divmod(i, columns)
        left, card_w = positions[col]
        _card(scene, (left, y + row * (row_h + gap), card_w, row_h), point, icons[i],
              accents[i % len(accents)], dark=dark, size=size)


def _hero_insight(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, _, accents = colors
    y, h = _heading(scene, title, subtitle, WHITE, AQUA, background=dark)
    art_x = 68 if scene.rtl else 900
    scene.rect(art_x, y, 312, h, "#24395F", 22)
    scene.rect(art_x, y, 312, 7, AQUA)
    scene.icon(hero, art_x + 82, y + (h - 148) / 2, 148, "#C4DBFF", AQUA)
    x = 416 if scene.rtl else 68
    lead_height = h * (.31 if len(points) > 4 else .45)
    scene.text(points[0], x, y + 10, 796, lead_height, 34, WHITE, bold=True, minimum=22, middle=True)
    if len(points) == 1:
        return
    top = y + lead_height + 18
    _card_grid(scene, (x, top, 796, y + h - top), points[1:], icons[1:], accents,
               columns=min(3, len(points) - 1), dark="#24395F")


def _mosaic(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, bg, accents = colors
    y, h = _heading(scene, title, subtitle, dark, accent, background=bg)
    x, side = (697, 68) if scene.rtl else (68, 605)
    _card(scene, (x, y, 515, h), points[0], icons[0], accents[0], dark=dark, size=33)
    _card_grid(scene, (side, y, 607, h), points[1:], icons[1:], accents[1:] + accents[:1],
               columns=2 if len(points) > 3 else 1)


def _spotlight(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, bg, _ = colors
    scene.rect(0, 0, 1280, 720, bg)
    panel = 320 if len(points) > 4 else 410
    side = 1280 - panel if scene.rtl else 0
    scene.rect(side, 0, panel, 636, dark)
    scene.rect(side, 0, panel, 8, AQUA)
    scene.text(title, side + 30, 68, panel - 60, 212, 36, WHITE, bold=True, minimum=23, middle=True)
    scene.icon(hero, side + (panel - 176) / 2, 346, 176, "#C4DBFF", AQUA)
    x = 68 if scene.rtl else panel + 70
    width = 1142 - panel
    y, h = 68, 552
    if subtitle:
        scene.text(subtitle, x, y, width, 101, 20, MUTED, minimum=15)
        y, h = 180, 440
    _rows(scene, points, icons, x, y, width, h, accent, color=dark)


def _orbit(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, _, accents = colors
    y, h = _heading(scene, title, subtitle, WHITE, AQUA, background=dark)
    centers = [(275, y + h * .27), (1005, y + h * .27),
               (275, y + h * .75), (1005, y + h * .75)]
    if scene.rtl:
        centers = [(1280 - x, yy) for x, yy in centers]
    center = (640, y + h / 2)
    for x, yy in centers[:len(points)]:
        scene.path([center, (x, yy)], "#8199BE", 2)
    scene.ellipse(554, center[1] - 86, 172, 172, "#334B75")
    scene.icon(hero, 587, center[1] - 53, 106, WHITE, AQUA)
    for i, (x, yy) in enumerate(centers[:len(points)]):
        _card(scene, (x - 182, yy - 62, 364, 124), points[i], icons[i], accents[i], dark="#24395F")


def _board(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, bg, accents = colors
    y, h = _heading(scene, title, subtitle, dark, accent, background=bg)
    cols = min(3, len(points))
    rows = (len(points) + cols - 1) // cols
    row_h = (h - 16 * (rows - 1)) / rows
    positions = list(_columns_at(scene, cols))
    for i, value in enumerate(points):
        row, col = divmod(i, cols)
        x, w = positions[col]
        _card(scene, (x, y + row * (row_h + 16), w, row_h), value, icons[i], accents[i % 4])


def _risk(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, _, _ = colors
    y, h = _heading(scene, title, subtitle, WHITE, WARNING, background=dark)
    art_x = 90 if scene.rtl else 955
    scene.ellipse(art_x, y + (h - 220) / 2, 220, 220, "#3A3356")
    scene.icon("warning", art_x + 45, y + (h - 130) / 2, 130, WARNING)
    _rows(scene, points, icons, 356 if scene.rtl else 68, y, 818, h, accent, color=WHITE,
          marker_colors=("#C4DBFF", AQUA))


def _audit(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, bg, _ = colors
    y, h = _heading(scene, title, subtitle, dark, accent, background=bg)
    side = 68 if scene.rtl else 946
    scene.rect(side, y, 266, h, dark, 20)
    scene.icon("clipboard", side + 67, y + (h - 132) / 2, 132, "#C4DBFF", AQUA)
    x = 355 if scene.rtl else 68
    scene.rect(x, y, 858, h, WHITE, 18, LINE)
    _rows(scene, points, icons, x + 24, y + 7, 810, h - 14, accent, maximum=24)


def _editorial(scene, title, subtitle, points, icons, hero, colors):
    dark, accent, _, bg, _ = colors
    scene.rect(0, 0, 1280, 720, bg)
    art = 68 if scene.rtl else 783
    x = 532 if scene.rtl else 68
    scene.rect(art, 68, 429, 280, dark, 20)
    scene.icon(hero, art + 145, 115, 140, "#C4DBFF", AQUA)
    scene.text(title, x, 68, 680, 154, 42, dark, bold=True, minimum=25)
    scene.text(subtitle, x, 228, 680, 100, 21, MUTED, minimum=15)
    scene.rect(68, 365, 1144, 88, _tint(accent), 16)
    scene.text(points[0], 90, 371, 1100, 77, 29, dark, bold=True, minimum=18, middle=True)
    if len(points) <= 4:
        _rows(scene, points[1:], icons[1:], 68, 459, 1144, 162, accent, maximum=20)
    else:
        split = len(points) // 2
        for (left, width), start, end in zip(_columns_at(scene, 2), (1, split + 1), (split + 1, len(points))):
            _rows(scene, points[start:end], icons[start:end], left, 459, width, 162, accent, maximum=20)


@dataclass(frozen=True)
class SlideTemplate:
    layouts: tuple[str, ...]
    minimum: int = 1
    maximum: int = 6
    icon: str | None = None


INFO = ("focus", "cards")
REGISTRY = {
    "hero_insight": SlideTemplate(INFO),
    "kpi_strip": SlideTemplate(("chart", "cards", "focus"), 0),
    "mosaic": SlideTemplate(INFO, 2),
    "spotlight": SlideTemplate(INFO),
    "process_roadmap": SlideTemplate(("process",), 2),
    "comparison_matrix": SlideTemplate(("comparison",), 2),
    "figure_focus": SlideTemplate(("figure", "chart"), 0),
    "orbit_hub": SlideTemplate(INFO, 2, 4),
    "ribbon_flow": SlideTemplate(("process",), 2),
    "action_plan_board": SlideTemplate(INFO, 2, icon="clipboard"),
    "risk_alert": SlideTemplate(INFO, icon="warning"),
    "checklist_audit": SlideTemplate(INFO, 2, icon="clipboard"),
    "magazine_editorial": SlideTemplate(INFO),
}

_DRAW = {
    "hero_insight": _hero_insight, "mosaic": _mosaic, "spotlight": _spotlight,
    "orbit_hub": _orbit, "action_plan_board": _board, "risk_alert": _risk,
    "checklist_audit": _audit, "magazine_editorial": _editorial,
}


def grounded_metric_lines(section):
    return [line for line in section.lines
            if line.source and line.role != "proposal" and re.search(r"(?<!\w)\d+(?:[.,٫]\d+)?(?!\w)", line.text)]


def template_candidates(content, section, index, usage, previous, *, chart=None, figure=None):
    layout = "figure" if figure else "chart" if chart else section.layout
    count = len(section.lines)
    dense = sum(len(line.text) for line in section.lines) > 370
    preferred = {"briefing": "mosaic", "technical": "spotlight",
                 "editorial": "magazine_editorial"}[content.plan.style]
    if index == 0 and section.template == "auto":
        preferred = "hero_insight"
    if layout == "process":
        preferred = "ribbon_flow" if content.plan.style == "editorial" else "process_roadmap"
    if layout == "chart":
        preferred = "kpi_strip" if content.plan.style == "briefing" else "figure_focus"
    if layout == "figure":
        preferred = "figure_focus"
    if (dense or count > 4) and layout in INFO:
        preferred = "spotlight"
    explicit = section.template if section.template != "auto" else preferred
    candidates = []
    for name, template in REGISTRY.items():
        if layout not in template.layouts or not template.minimum <= count <= template.maximum:
            continue
        if template.icon and section.template != name and template.icon != section.icon:
            continue
        if name == "kpi_strip" and not (
            chart and 3 <= len(chart.rows) <= 5
            or not chart and 3 <= len(grounded_metric_lines(section)) <= 5
        ):
            continue
        candidates.append(name)
    return sorted(candidates, key=lambda name: (
        name == previous, usage.get(name, 0),
        name != explicit,
        name in {"action_plan_board", "checklist_audit", "risk_alert"},
    ))


def informational_slide(content, section, index, title, subtitle, points, icons, usage, previous):
    """Choose the first compatible composition that fits every line."""
    candidates = template_candidates(content, section, index, usage, previous)
    dark, _, soft, bg, accents = PALETTES[content.plan.theme]
    colors = (dark, accents[index % len(accents)], soft, bg, accents)
    last_error = None
    for name in candidates:
        scene = Scene(1280, 720, content.plan.language == "fa", strict_text=True)
        try:
            if name == "kpi_strip":
                metric_ids = {id(line) for line in grounded_metric_lines(section)}
                metrics = [i for i, line in enumerate(section.lines) if id(line) in metric_ids]
                _kpis(scene, title, subtitle, [points[i] for i in metrics],
                      [icons[i] for i in metrics], [point for i, point in enumerate(points) if i not in metrics],
                      [icon for i, icon in enumerate(icons) if i not in metrics], colors)
            else:
                _DRAW[name](scene, title, subtitle, points, icons, section.icon, colors)
        except ValueError as error:
            last_error = error
            continue
        usage[name] = usage.get(name, 0) + 1
        return scene, name
    raise last_error or ValueError("No compatible informational slide composition")


def _kpis(scene, title, subtitle, metrics, icons, points, supporting_icons, colors, note=""):
    dark, accent, soft, bg, accents = colors
    y, h = _heading(scene, title, subtitle, dark, accent, background=bg)
    strip = h * (.56 if points else .80)
    for i, (x, width) in enumerate(_columns_at(scene, len(metrics), gap=14)):
        _card(scene, (x, y, width, strip), metrics[i], icons[i], accents[i % 4], size=25)
    if note:
        scene.text(note, 68, y + strip + 4, 1144, 28, 15, MUTED, minimum=12)
    if points:
        top = y + strip + (32 if note else 10)
        scene.rect(68, top, 1144, y + h - top, soft, 14)
        _rows(scene, points, supporting_icons, 90, top, 1100, y + h - top,
              accent, maximum=22)


def chart_strip(scene, title, subtitle, chart, points, icons, colors):
    metrics = [f"{label} · {printed}" for label, printed, _ in chart.rows]
    _kpis(scene, title, subtitle, metrics, ["gauge"] * len(metrics), points, icons, colors,
          chart.heading)


def ribbon_slide(scene, title, subtitle, points, icons, colors, number):
    dark, accent, _, bg, accents = colors
    y, h = _heading(scene, title, subtitle, dark, accent, background=bg)
    direction = -1 if scene.rtl else 1
    for i, (x, w) in enumerate(_columns_at(scene, len(points), gap=38)):
        color = accents[i % 4]
        scene.rect(x, y + 42, w, h - 55, _tint(color), 18)
        scene.rect(x, y + 42, w, 7, color)
        scene.icon(icons[i], x + 16, y + 62, 49, color)
        scene.text(number(i + 1, scene.rtl), x + w - 56, y + 65, 40, 42, 23,
                   color, bold=True, align="center")
        scene.text(points[i], x + 17, y + 125, w - 34, h - 150, 23, dark, minimum=15)
        if i < len(points) - 1:
            edge = x - 31 if scene.rtl else x + w + 31
            mid = y + h * .52
            scene.path([(edge - direction * 23, mid), (edge, mid)], color, 3)
            scene.path([(edge - direction * 8, mid - 8), (edge, mid),
                        (edge - direction * 8, mid + 8)], color, 3)
