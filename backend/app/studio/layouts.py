"""Content-driven layouts for slides, infographics and mind maps."""

import html

from .visual import (
    ACCENT_SURFACES, BODY_SIZE, CARD_PADDING, CARD_RADIUS, GAP, INK, LINE, MUTED, PALETTES,
    SECTION_SIZE, SLIDE_TEXT_WIDTH_FACTOR, SOURCE_SIZE, TITLE_SIZE, WHITE, Scene, fit, icon_colors, svg_font,
)
from .slide_count import slide_text_key, slide_title_and_subtitle
from .slide_templates import chart_strip, informational_slide, ribbon_slide, template_candidates


def words(content, fa, en):
    return fa if content.plan.language == "fa" else en


def line_text(content, line):
    prefix = words(content, "پیشنهاد · ", "Proposal · ") if line.role == "proposal" else ""
    return prefix + line.text


def limitations(content):
    notes = []
    if content.mode == "conversation":
        notes.append(words(content, "بر اساس گفت‌وگو · بدون استناد به سند", "Based on the conversation · no documentary evidence"))
    elif content.mode == "partial":
        notes.append(words(content, "چارچوب بررسی بر پایهٔ درخواست", "Review outline based on the request"))
    if content.evidence_gap == "incomplete":
        notes.append(words(content, "موارد بدون پشتوانهٔ منبع حذف شده‌اند.", "Unsupported claims were omitted."))
    elif content.evidence_gap == "limited_content":
        notes.append(words(content, "محتوای موجود برای ارائهٔ کامل کافی نبود.", "Available content was insufficient for a complete presentation."))
    if content.kind == "slides" and content.requested_slides:
        actual = len(content.plan.sections) + (not content.single_slide)
        if actual != content.requested_slides:
            notes.append(words(content, f"از {content.requested_slides} اسلاید درخواستی، {actual} اسلاید آماده شد.",
                               f"Prepared {actual} of {content.requested_slides} requested slides."))
    return " · ".join(notes)


def badge(scene, name, x, y, size, fill, color):
    scene.rect(x, y, size, size, fill, max(8, size // 4))
    scene.icon(name, x + size * .23, y + size * .23, size * .54, color)


def chart_area(scene, chart, area, accent, *, flow=False):
    if flow:
        return _flow_chart(scene, chart, area, accent)
    x, y, w, h = area
    scene.text(chart.heading, x, y, w, 48, 22 if scene.strict_text else 26, bold=True)
    bottom = y + h - 4
    first = y + 54
    row_height = (bottom - first) / len(chart.rows)
    low = min(0, *(value for _, _, value in chart.rows))
    high = max(0, *(value for _, _, value in chart.rows))
    extent = high - low or 1
    bar_x, bar_w = x + w * .24, w * .55
    label_x, value_x = (x + .80 * w, x) if scene.rtl else (x, x + .82 * w)
    origin = bar_x + bar_w * -low / extent
    for i, (label, printed, value) in enumerate(chart.rows):
        top = first + i * row_height
        scene.text(label, label_x, top, w * .20, row_height, min(18 if scene.strict_text else 21, int(row_height * .56)),
                   bold=True, middle=True)
        scene.text(printed, value_x, top, w * .18, row_height, min(17 if scene.strict_text else 20, int(row_height * .56)),
                   align="center", middle=True)
        thickness = min(28, row_height * .40)
        bar_y = top + (row_height - thickness) / 2
        bar = bar_w * value / extent
        scene.rect(bar_x, bar_y, bar_w, thickness, LINE, 4)
        if bar:
            scene.rect(min(origin, origin + bar), bar_y, abs(bar), thickness, accent, 4)
    if low < 0:
        scene.path([(origin, first), (origin, bottom)], MUTED, 2)


def _chart_flow(chart, width, rtl):
    heading = measured(chart.heading, width, 22, rtl, bold=True)
    rows = [max(46, 12 + measured(label, width * .32, 17, rtl, bold=True),
                12 + measured(value, width * .15, 17, rtl)) for label, value, _ in chart.rows]
    return heading, rows


def _flow_chart(scene, chart, area, accent):
    x, y, w, _ = area
    heading, rows = _chart_flow(chart, w, scene.rtl)
    draw_measured(scene, chart.heading, x, y, w, 22, INK, bold=True)
    top = y + heading + 8
    low = min(0, *(v for _, _, v in chart.rows))
    high = max(0, *(v for _, _, v in chart.rows))
    label_x, number_x = (x + .68 * w, x) if scene.rtl else (x, x + .85 * w)
    start = x + w * (.195 if scene.rtl else .355)
    length = w * .43
    zero = start - length * low / (high - low or 1)
    for (label, printed, value), height in zip(chart.rows, rows):
        draw_measured(scene, label, label_x, top + 5, w * .32, 17, INK, bold=True)
        draw_measured(scene, printed, number_x, top + 5, w * .15, 17, INK)
        scene.rect(start, top + height / 2 - 5, length, 10, LINE, 4)
        span = length * value / (high - low or 1)
        if span:
            scene.rect(min(zero, zero + span), top + height / 2 - 5, abs(span), 10, accent, 4)
        top += height


def _tint(color):
    return "#" + "".join(f"{round(255 * .91 + int(color[i:i + 2], 16) * .09):02X}" for i in (1, 3, 5))


_PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _slide_number(number, rtl):
    return str(number).translate(_PERSIAN_DIGITS) if rtl else str(number)


def _cover_icons(scene, content, panel_x, panel_width):
    colors = ("#91B8F3", "#74CFBC", "#C4A8F4", "#F2A4A8")
    sections = content.plan.sections[:4]
    start = panel_x + (panel_width - (len(sections) * 64 + (len(sections) - 1) * 18)) / 2
    for i, section in enumerate(sections):
        position = len(sections) - i - 1 if scene.rtl else i
        x = start + position * 82
        icon = "factory" if section.icon == "target" else section.icon
        scene.rect(x, 576, 64, 64, "#24395F", 12)
        scene.icon(icon, x + 14, 590, 36, colors[i])


def cover_details(content):
    """Use the subtitle and actual deck topics as the cover's two content items."""
    plan = content.plan
    candidates = [plan.subtitle, *(section.title for section in plan.sections)]
    proposal = words(content, "پیشنهاد · ", "Proposal · ")
    for index, section in enumerate(plan.sections):
        figure = content.figures.get(section.figure)
        chart = content.charts.get(index)
        if figure:
            candidates.append(words(content, "شکل · ", "Figure · ") + figure.title)
        elif chart:
            candidates.append(words(content, "نمودار · ", "Chart · ") + chart.heading)
        for line in section.lines:
            prefix = proposal if line.role == "proposal" else ""
            candidates.append(prefix + line.text)

    details = []
    seen = {"", slide_text_key(plan.title)}
    for text in candidates:
        key = slide_text_key(text.removeprefix(proposal))
        if key in seen:
            continue
        seen.add(key)
        details.append(text)
        if len(details) == 2:
            break
    return details


def _cover_details(scene, details, x, y, width, height, color):
    row_height = (height - 6) / 2
    for index, text in enumerate(details):
        scene.text(text, x, y + index * (row_height + 6), width, row_height, 20 if index == 0 else 18,
                   color, minimum=12, justify=True)


def cover_scene(content, details=None):
    """Render the original v3 cover for every presentation style."""
    from typing import get_args
    from .plan import CoverIcon

    plan = content.plan
    details = cover_details(content) if details is None else details
    dark, primary, _, bg, _ = PALETTES[plan.theme]
    rtl = plan.language == "fa"
    scene = Scene(1280, 720, rtl, strict_text=True, template="cover")
    hero = plan.cover_icon or (plan.sections[0].icon if plan.sections[0].icon in get_args(CoverIcon) else "factory")
    scene.rect(0, 0, 1280, 720, bg)
    panel_x = 0 if rtl else 810
    scene.rect(panel_x, 0, 470, 720, dark)
    scene.rect(456 if rtl else 810, 0, 14, 720, primary)
    scene.icon(hero, panel_x + 117, 198, 236, "#91B8F3", "#74CFBC")
    _cover_icons(scene, content, panel_x, 470)

    x, width = (548, 664) if rtl else (68, 664)
    scene.text("ATLAS / STUDIO", x, 71, width, 35, 15, primary, bold=True)
    scene.text(plan.title, x, 165, width, 240, 44, dark, bold=True, minimum=26)
    _cover_details(scene, details, x, 435, width, 145, MUTED)
    scene.text(limitations(content), x, 650, width, 58, 12, MUTED, minimum=10)
    return scene


def _slide_footer(scene, content, index, proposal_note, *, dark=False):
    status = limitations(content) if content.single_slide else ""
    note = "  /  ".join(filter(None, (status, proposal_note)))
    if content.single_slide and not note:
        return
    scene.path([(68, 643), (1212, 643)], "#546C92" if dark else LINE, 2)
    if not content.single_slide:
        width = 1144 * (index + 1) / len(content.plan.sections)
        scene.path([(1212 - width, 643), (1212, 643)] if scene.rtl else [(68, 643), (68 + width, 643)],
                   PALETTES[content.plan.theme][1], 2)
    x = 128 if scene.rtl else 68
    ink = "#D1DBEA" if dark else MUTED
    scene.text(note, x, 653, 1084, 25, 12, ink, minimum=10)
    if not content.single_slide:
        scene.text(_slide_number(index + 2, scene.rtl), 68 if scene.rtl else 1168, 651, 44, 26, 12, ink,
                   align="left" if scene.rtl else "right")


def slide_scenes(content):
    plan = content.plan
    dark, primary, soft, bg, accents = PALETTES[plan.theme]
    rtl = plan.language == "fa"
    if not content.single_slide:
        details = cover_details(content)
        yield cover_scene(content, details)

    template_usage, previous_template = {}, None
    for index, section in enumerate(plan.sections):
        scene = Scene(1280, 720, rtl, strict_text=True)
        accent = accents[index % len(accents)]
        chart = content.charts.get(index)
        figure = content.figures.get(section.figure)
        proposal_count = sum(line.role == "proposal" for line in section.lines)
        mixed = bool(proposal_count and (proposal_count < len(section.lines) or figure or chart))
        points = [line.text + (" *" if mixed and line.role == "proposal" else "")
                  for line in section.lines]
        icons = [line.icon or ("lightbulb" if line.role == "proposal" else section.icon)
                 for line in section.lines]
        note = ""
        if mixed:
            note = words(content, "* مسیر پیشنهادی برای بررسی", "* Suggested follow-up")
        elif proposal_count and content.mode != "partial":
            note = words(content, "موارد پیشنهادی برای بررسی", "Suggested follow-up items")

        title, subtitle = slide_title_and_subtitle(content, section)
        if not (figure or chart) and (
            section.layout in {"cards", "focus"}
        ):
            scene, previous_template = informational_slide(
                content, section, index, title, subtitle, points, icons, template_usage, previous_template,
            )
            scene.template = previous_template
            _slide_footer(scene, content, index, note,
                          dark=previous_template in {"hero_insight", "orbit_hub", "risk_alert"})
            yield scene
            continue
        candidates = template_candidates(content, section, index, template_usage, previous_template,
                                         chart=chart, figure=figure)
        colors = dark, accent, soft, bg, accents
        selected = None
        for candidate in candidates:
            try:
                if candidate == "ribbon_flow":
                    ribbon_slide(scene, title, subtitle, points, icons, colors, _slide_number)
                elif candidate == "kpi_strip":
                    chart_strip(scene, title, subtitle, chart, points, icons, colors)
                else:
                    selected = candidate
                    break
            except ValueError:
                scene = Scene(1280, 720, rtl, strict_text=True)
                continue
            selected = candidate
            break
        previous_template = selected or ("figure_focus" if figure or chart else
                                         "process_roadmap" if section.layout == "process" else
                                         "comparison_matrix" if section.layout == "comparison" else section.layout)
        scene.template = previous_template
        template_usage[previous_template] = template_usage.get(previous_template, 0) + 1
        if selected in {"ribbon_flow", "kpi_strip"}:
            _slide_footer(scene, content, index, note)
            yield scene
            continue
        scene.rect(0, 0, 1280, 720, bg if plan.style == "editorial" else WHITE)
        roadmap = previous_template == "process_roadmap"
        if roadmap:
            scene.rect(0, 0, 1280, 720, dark)
        elif plan.style == "technical":
            scene.rect(0, 0, 1280, 187, dark)
        elif plan.style == "editorial":
            scene.rect(1266 if rtl else 0, 0, 14, 720, accent)
        scene.path([(68, 46), (1212, 46)], primary if plan.style == "technical" else LINE, 2)
        rail_x = 1144 if rtl else 68
        scene.rect(rail_x, 43, 68, 6, accent)
        icon_color, secondary = icon_colors(section.icon)
        icon_x = 1142 if rtl else 68
        scene.ellipse(icon_x - 5, 91, 74, 74, _tint(icon_color))
        scene.icon(section.icon, icon_x + 10, 106, 44, icon_color, secondary)
        scene.text(title, 68 if rtl else 164, 68, 1048, 119, 34,
                   WHITE if roadmap or plan.style == "technical" else dark, bold=True, minimum=22, middle=True)
        if subtitle:
            scene.text(subtitle, 68, 189, 1144, 70, 18, "#D1DBEA" if roadmap else MUTED, minimum=14, justify=True)
        y = 269 if subtitle else 198
        height = 622 - y

        if figure or chart:
            dense = sum(map(len, points)) >= 330
            rail_w = 576 if dense else 388
            graph_w = 1122 - rail_w if points else 1144
            graph_x = 68 if rtl or not points else 1212 - graph_w
            scene.rect(graph_x, y, graph_w, height, _tint(accent))
            if figure:
                caption = figure.title
                caption_h = max(42, min(82, measured(caption, graph_w - 40, 15, rtl)))
                scene.image(figure.data, graph_x + 14, y + 12, graph_w - 28, height - caption_h - 28)
                scene.text(caption, graph_x + 20, y + height - caption_h - 9,
                           graph_w - 40, caption_h, 15, MUTED, minimum=11)
            else:
                chart_area(scene, chart, (graph_x + 25, y + 17, graph_w - 50, height - 27), accent)
            if points:
                rail_x = 1212 - rail_w if rtl else 68
                scene.rect(rail_x, y, rail_w, height, dark, 16)
                _slide_list(scene, points, rail_x + 12, y + 9, rail_w - 24, height - 18,
                            accent, icons=icons, on_dark=True)
        elif section.layout == "process" and len(points) >= 2:
            _timeline(scene, points, y, height, accent, WHITE if roadmap else dark, icons)
        elif section.layout == "comparison" and len(points) > 1:
            _comparison(scene, points, y, height, accent, accents[(index + 1) % len(accents)], dark, icons)
        else:
            _slide_list(scene, points, 68, y, 1144, height, accent, numbered=section.layout == "process",
                        icons=icons)
        _slide_footer(scene, content, index, note, dark=roadmap)
        yield scene


def _slide_list(scene, points, x, y, width, height, accent, *, numbered=False, icons=(), on_dark=False):
    if not points:
        return
    row = min(117, height / len(points))
    top = y + (height - row * len(points)) / 2
    maximum = 24 if width > 600 else 21
    measured_width = (width - 65) * (SLIDE_TEXT_WIDTH_FACTOR if scene.strict_text else 1)
    size = min(fit(point, measured_width, row - 8, maximum, 15, False, scene.rtl,
                   strict=scene.strict_text)[1] for point in points)
    for index, point in enumerate(points):
        if index:
            scene.path([(x, top), (x + width, top)], "#546C92" if on_dark else LINE, 2)
        marker = x + width - 38 if scene.rtl else x
        if numbered:
            scene.text(_slide_number(index + 1, scene.rtl), marker, top, 38, row, 29, accent,
                       bold=True, align="center", middle=True)
        else:
            name = icons[index] if icons else "check"
            color, secondary = ("#C4DBFF", "#B6E8DF") if on_dark else icon_colors(
                name, index if len(set(icons)) == 1 else 0,
            )
            scene.icon(name, marker + 2, top + (row - 32) / 2, 32, color, secondary)
        scene.text(point, x + (8 if scene.rtl else 57), top + 4, width - 65, row - 8, size,
                   WHITE if on_dark else INK, minimum=size, middle=True, justify=True)
        top += row


def _timeline(scene, points, y, height, accent, dark, icons):
    if len(points) > 4:
        row = height / len(points)
        marker = 1164 if scene.rtl else 116
        scene.path([(marker, y + row / 2), (marker, y + height - row / 2)], "#52688D", 4)
        for i, (point, icon) in enumerate(zip(points, icons)):
            top = y + i * row
            center = top + row / 2
            color, secondary = icon_colors(icon, i)
            scene.ellipse(marker - 23, center - 23, 46, 46, _tint(color))
            scene.icon(icon, marker - 13, center - 13, 26, color, secondary)
            scene.text(point, 68 if scene.rtl else 168, top + 6, 1044, row - 12,
                       22, dark, minimum=16, middle=True, justify=True)
        return
    gap = 26
    width = (1144 - gap * (len(points) - 1)) / len(points)
    first = 68 + width / 2
    rail = y + min(105, height * .28)
    scene.path([(first, rail), (1280 - first, rail)], _tint(accent), 6)
    for index, point in enumerate(points):
        col = len(points) - index - 1 if scene.rtl else index
        x = 68 + col * (width + gap)
        center = x + width / 2
        color, secondary = icon_colors(icons[index], index if len(set(icons)) == 1 else 0)
        scene.ellipse(center - 48, rail - 48, 96, 96, _tint(color))
        scene.icon(icons[index], center - 32, rail - 32, 64, color, secondary)
        scene.text(_slide_number(index + 1, scene.rtl), center - 20, rail + 51, 40, 30, 18,
                   "#C4DBFF" if dark == WHITE else color,
                   bold=True, align="center", middle=True)
        scene.text(point, x + 8, rail + 92, width - 16, height - (rail - y) - 102,
                   23, dark, minimum=16, justify=True)


def _comparison(scene, points, y, height, accent, secondary, dark, icons):
    width, gap = 555, 34
    rows = (len(points) + 1) // 2
    row_h = height / rows
    for col, color in enumerate((accent, secondary)):
        x = 68 + (1 - col if scene.rtl else col) * (width + gap)
        scene.rect(x, y, width, height, _tint(color), 16)
        scene.rect(x, y, width, 6, color)
    for index, point in enumerate(points):
        row, col = divmod(index, 2)
        x = 68 + (1 - col if scene.rtl else col) * (width + gap)
        top = y + row * row_h
        if row:
            scene.path([(x + 18, top), (x + width - 18, top)], LINE, 1)
        icon_color, icon_secondary = icon_colors(icons[index], index if len(set(icons)) == 1 else 0)
        icon_size = min(92, row_h - 36)
        scene.icon(icons[index], x + width - 23 - icon_size if scene.rtl else x + 23,
                   top + (row_h - icon_size) / 2, icon_size, icon_color, icon_secondary)
        scene.text(point, x + (25 if scene.rtl else 49 + icon_size), top + 13,
                   width - 74 - icon_size, row_h - 26,
                   24, dark, minimum=16, middle=True, justify=True)


def select_template(content):
    """Resolve a saved template choice from validated structure and assets."""
    plan = content.plan
    explicit = getattr(plan, f"{content.kind}_template")
    ordered = any(section.layout == "process" for section in plan.sections)
    comparison = any(section.layout == "comparison" for section in plan.sections)
    if content.kind == "mindmap":
        if explicit != "auto":
            return explicit
        if ordered:
            return "branching_journey"
        if plan.style == "technical":
            return "tree"
        return "cluster" if plan.style == "editorial" else "radial"
    if content.kind == "infographic":
        if explicit == "figure_focus" and not (content.figures or content.charts):
            return "editorial"
        if explicit in {"process", "timeline"} and not ordered:
            return "editorial"
        if explicit == "comparison" and not comparison:
            return "editorial"
        if explicit != "auto":
            return explicit
        if content.figures:
            return "figure_focus"
        if comparison:
            return "comparison"
        if ordered:
            return "timeline" if plan.style == "editorial" else "process"
        return "editorial" if plan.style == "editorial" and not content.charts else "dashboard"
    if explicit != "auto":
        return explicit
    if content.figures or content.charts or plan.style == "technical":
        return "technical"
    return "editorial" if plan.style == "editorial" or len(plan.sections) > 5 else "executive_brief"


def measured(text, width, size, rtl, *, bold=False):
    lines, _, step = fit(text, width * SLIDE_TEXT_WIDTH_FACTOR, 20000, size, size, bold, rtl, strict=True)
    return len(lines) * step


def draw_measured(scene, text, x, y, width, size, color, *, bold=False, align=None):
    height = measured(text, width, size, scene.rtl, bold=bold)
    if height:
        scene.text(text, x, y, width, height, size, color, minimum=size, bold=bold, align=align)
    return height


def _card_lines(content, section):
    for index, line in enumerate(section.lines, 1):
        prefix = f"{_slide_number(index, content.plan.language == 'fa')}. " if section.layout == "process" else ""
        yield prefix + line_text(content, line)


def _card_metrics(content, index, width, *, mindmap=False):
    section = content.plan.sections[index]
    rtl = content.plan.language == "fa"
    title_h = max(44, measured(section.title, width - 108, SECTION_SIZE, rtl, bold=True))
    lines = _card_lines(content, section)
    text_width = width - 2 * CARD_PADDING
    line_height = sum(measured(text, text_width, BODY_SIZE, rtl) + 9 for text in lines)
    figure = content.figures.get(section.figure)
    chart = content.charts.get(index)
    media = 260 if figure else 0
    if chart:
        chart_heading, chart_rows = _chart_flow(chart, text_width, rtl)
        media += chart_heading + sum(chart_rows) + 24
    if figure:
        media += measured(figure.title, text_width, SOURCE_SIZE, rtl)
    min_height = 160 if mindmap else 186
    return max(min_height, title_h + line_height + media + 83)


def _scene_card(scene, content, index, area, accent, *, fill=WHITE, dark=False):
    x, y, width, height = area
    section = content.plan.sections[index]
    paper = "#24395F" if dark else fill
    foreground, secondary = (WHITE, "#D5E1F5") if dark else (INK, MUTED)
    scene.rect(x, y, width, height, paper, CARD_RADIUS, None if dark else LINE)
    scene.rect(x + 3, y + 3, width - 6, 5, accent, 3)
    inner = width - 2 * CARD_PADDING
    start = x + CARD_PADDING
    icon_x = x + width - CARD_PADDING - 41 if scene.rtl else start
    badge(scene, section.icon, icon_x, y + 23, 41, paper if dark else WHITE,
          "#B6E8DF" if dark else accent)
    title_x = start if scene.rtl else start + 60
    title_height = draw_measured(scene, section.title, title_x, y + 23, width - 108,
                                 SECTION_SIZE, foreground, bold=True)
    cursor = y + 35 + max(44, title_height)
    figure, chart = content.figures.get(section.figure), content.charts.get(index)
    if figure:
        scene.image(figure.data, start, cursor, inner, 235)
        cursor += 243
        cursor += draw_measured(scene, figure.title, start, cursor, inner, SOURCE_SIZE, secondary)
        cursor += 17
    if chart:
        chart_area(scene, chart, (start, cursor, inner, 0), accent, flow=True)
        chart_heading, chart_rows = _chart_flow(chart, inner, scene.rtl)
        cursor += chart_heading + sum(chart_rows) + 24
    for line in _card_lines(content, section):
        cursor += draw_measured(scene, line, start, cursor, inner, BODY_SIZE, foreground) + 9


def _scene_title(scene, content, dark, accent, *, banner):
    x, width = 54, scene.width - 108
    if banner:
        scene.rect(0, 0, scene.width, banner, dark)
    color, muted = (WHITE, "#D1DBEA") if banner else (dark, MUTED)
    y = 42
    y += draw_measured(scene, content.plan.title, x, y, width, TITLE_SIZE, color, bold=True) + 8
    y += draw_measured(scene, content.plan.subtitle, x, y, width, BODY_SIZE, muted)
    rule_x = scene.width - 116 if scene.rtl else x
    scene.rect(rule_x, y + 16, 62, 4, accent, 2)


def _title_height(content, width):
    rtl = content.plan.language == "fa"
    return (96 + measured(content.plan.title, width - 108, TITLE_SIZE, rtl, bold=True)
            + measured(content.plan.subtitle, width - 108, BODY_SIZE, rtl))


def _scene_footer(scene, content, y):
    width = scene.width - 108
    scene.path([(54, y - 12), (scene.width - 54, y - 12)], LINE)
    draw_measured(scene, limitations(content), 54, y, width, SOURCE_SIZE, MUTED)


def _group_pairs(indices):
    return [indices[start:start + 2] for start in range(0, len(indices), 2)]


def infographic_scene(content):
    plan = content.plan
    dark, primary, _, bg, accents = PALETTES[plan.theme]
    rtl = plan.language == "fa"
    template = select_template(content)
    indices = list(range(len(plan.sections)))
    width = 1320 if template == "comparison" else 1120
    title_h = _title_height(content, width)
    if template == "figure_focus":
        indices.sort(key=lambda i: not (plan.sections[i].figure or i in content.charts))
        groups = [[indices[0]], *_group_pairs(indices[1:])]
    elif template == "editorial":
        groups = [[indices[0]], *_group_pairs(indices[1:-1]), *([indices[-1:]] if len(indices) > 1 else [])]
    elif template == "dashboard" and plan.sections[0].layout == "focus" and len(indices) > 2:
        groups = [[indices[0]], *_group_pairs(indices[1:])]
    elif template in {"dashboard", "comparison"}:
        groups = _group_pairs(indices)
    else:
        groups = [[index] for index in indices]

    gutter = 160 if template == "timeline" else 58
    body_width = width - 2 * gutter
    top = title_h + 28
    positions = {}
    for row, group in enumerate(groups):
        cols = 2 if template == "timeline" else len(group)
        step = (body_width - GAP * (cols - 1)) / cols
        height = max(_card_metrics(content, index, step) for index in group)
        for col, index in enumerate(group):
            visual = row % 2 if template == "timeline" else col
            x = gutter + (cols - 1 - visual if rtl else visual) * (step + GAP)
            positions[index] = (x, top, step, height)
        top += height + (36 if template in {"timeline", "process"} else GAP)
    scene = Scene(width, top + 75, rtl, strict_text=True)
    scene.rect(0, 0, width, scene.height, bg)
    _scene_title(scene, content, dark, primary, banner=title_h)
    if template == "timeline":
        scene.path([(width / 2, title_h + 33), (width / 2, top - 35)], LINE, 5)
    for index, (x, y, step, height) in positions.items():
        accent = accents[index % len(accents)]
        if template == "timeline":
            center = width / 2
            scene.ellipse(center - 12, y + 33, 24, 24, accent)
        _scene_card(scene, content, index, (x, y, step, height), accent,
                    fill=ACCENT_SURFACES[index % 4] if template in {"comparison", "process", "timeline"} else WHITE,
                    dark=template == "editorial" and index == 0 and not (index in content.charts or plan.sections[index].figure))
    _scene_footer(scene, content, top + 14)
    return scene


def mindmap_scene(content):
    plan = content.plan
    dark, primary, soft, bg, accents = PALETTES[plan.theme]
    rtl = plan.language == "fa"
    template = select_template(content)
    count = len(plan.sections)
    width = 1600
    top = _title_height(content, width)
    cols = min(count, 4) if template in {"tree", "branching_journey"} else min(count, 2)
    card_w = (width - 116 - GAP * (cols - 1)) / cols
    if template in {"radial", "cluster"} and count > 1:
        card_w = 473 if template == "radial" else 530
    if template == "branching_journey":
        cols = min(count, 3)
        card_w = (width - 116 - GAP * (cols - 1)) / cols
    heights = [_card_metrics(content, index, card_w, mindmap=True) for index in range(count)]
    root_w = 318
    root_text_width = root_w - 32
    root_h = max(105, 58 + measured(plan.title, root_text_width, 26, rtl, bold=True))
    positions = []
    cursor = top + (root_h + 64 if template in {"tree", "branching_journey"} else 24)
    for row in range(0, count, cols):
        row_h = max(heights[row:row + cols])
        for col, index in enumerate(range(row, min(row + cols, count))):
            vis = cols - 1 - col if rtl else col
            if template in {"radial", "cluster"} and count > 1:
                x = width - 58 - card_w if vis else 58
            else:
                x = 58 + vis * (card_w + GAP)
            positions.append((x, cursor, card_w, row_h))
        cursor += row_h + 48
    height = max(635, cursor + 51)
    root_x = (width - root_w) / 2
    root_y = top if template in {"tree", "branching_journey"} else (top + height - root_h - 80) / 2
    if count == 1 and template in {"radial", "cluster"}:
        x, _, w, h = positions[0]
        positions[0] = (x, top + root_h + 66, w, h)
        root_y = top
        height = max(height, top + root_h + h + 170)
    scene = Scene(width, height, rtl, strict_text=True)
    scene.rect(0, 0, width, height, bg)
    _scene_title(scene, content, dark, primary, banner=0)
    for index, (x, y, w, h) in enumerate(positions):
        accent = accents[index % 4]
        if template == "radial" and count > 1:
            right = x > root_x
            start = root_x + (root_w if right else 0)
            edge = x if right else x + w
            scene.path([(start, root_y + root_h / 2), (edge, y + h / 2)], accent, 3)
        elif template == "cluster" and count > 1:
            scene.rect(x - 10, y - 10, w + 20, h + 20, ACCENT_SURFACES[index % 4], CARD_RADIUS)
        else:
            target = x + (w / 2 if template != "branching_journey" else w - 12 if rtl else 12)
            rail_y = y - 18
            center = width / 2
            scene.path([(center, root_y + root_h), (center, rail_y), (target, rail_y), (target, y)], accent, 3)
    for index, area in enumerate(positions):
        _scene_card(scene, content, index, area, accents[index % 4],
                    fill=ACCENT_SURFACES[index % 4] if template == "branching_journey" else WHITE)
    scene.rect(root_x, root_y, root_w, root_h, dark, CARD_RADIUS)
    scene.icon(plan.sections[0].icon, width / 2 - 16, root_y + 13, 32, "#B6E8DF")
    draw_measured(scene, plan.title, root_x + 16, root_y + 49, root_text_width, 26, WHITE,
                  bold=True, align="center")
    _scene_footer(scene, content, height - 53)
    return scene


def mindmap_html(content, scene):
    plan = content.plan
    dark, primary, soft, bg, accents = PALETTES[plan.theme]
    esc = html.escape
    branches = []
    for index, section in enumerate(plan.sections):
        branches.append(
            f'<details open style="--branch:{accents[index % 4]}"><summary>{esc(section.title)}</summary><ul>'
            + "".join(f"<li>{esc(line_text(content, line))}</li>" for line in section.lines)
            + '</ul></details>'
        )
    direction = "rtl" if plan.language == "fa" else "ltr"
    labels = (
        words(content, "جست‌وجو در شاخه‌ها", "Search branches"),
        words(content, "بزرگ‌نمایی", "Zoom in"),
        words(content, "کوچک‌نمایی", "Zoom out"),
        words(content, "بازنشانی", "Reset view"),
    )
    return f"""<!doctype html>
<html lang="{plan.language}" dir="{direction}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(plan.title)}</title><style>{svg_font()}
*{{box-sizing:border-box}}body{{margin:0;background:{bg};color:{dark};font:16px Vazirmatn,Tahoma,sans-serif}}
main{{max-width:1400px;margin:auto;padding:clamp(14px,4vw,48px)}}h1{{margin:0;font-size:clamp(24px,4vw,46px)}}
p{{color:#475870;line-height:1.85}}.toolbar{{display:flex;gap:8px;flex-wrap:wrap;margin:20px 0}}
input,button{{font:inherit;border:1px solid #C7D2E0;border-radius:10px;background:#fff;color:{primary};padding:9px 13px}}
input{{flex:1;min-width:155px}}button,summary{{cursor:pointer}}:focus-visible{{outline:2px solid {primary};outline-offset:3px}}
.viewport{{overflow:auto;border:1px solid #D6E2ED;border-radius:20px;background:#fff}}#diagram{{width:100%;min-width:590px}}
#diagram svg{{width:100%;height:auto;display:block}}.branches{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr));gap:14px;margin-top:22px}}
details{{background:#fff;border-radius:14px;border:1px solid #D6E2ED;border-inline-start:5px solid var(--branch);padding:15px}}
summary{{font-weight:700;color:var(--branch)}}li{{margin:7px 0;line-height:1.7}}small{{color:#475870}}[hidden]{{display:none!important}}
</style><main><h1>{esc(plan.title)}</h1><p>{esc(plan.subtitle)}</p>
<div class="toolbar"><input id="query" type="search" aria-label="{labels[0]}" placeholder="{labels[0]}">
<button id="less" aria-label="{labels[2]}">−</button><button id="more" aria-label="{labels[1]}">+</button><button id="reset">{labels[3]}</button></div>
<div class="viewport" tabindex="0" aria-label="{esc(plan.title)}"><div id="diagram">{scene.svg(with_font=False)}</div></div>
<div class="branches">{"".join(branches)}</div><p>{esc(limitations(content))}</p></main>
<script>
const view=document.querySelector('#diagram');const query=document.querySelector('#query');
const panels=[...document.querySelectorAll('details')];let zoom=100;
function size(next){{zoom=Math.max(65,Math.min(next,200));view.style.width=zoom+'%';}}
query.addEventListener('input',()=>{{const term=query.value.trim().toLocaleLowerCase();
  panels.forEach(panel=>{{panel.hidden=!panel.textContent.toLocaleLowerCase().includes(term);if(term&&!panel.hidden)panel.open=true;}});}});
document.querySelector('#more').onclick=()=>size(zoom+15);document.querySelector('#less').onclick=()=>size(zoom-15);
document.querySelector('#reset').onclick=()=>{{size(100);query.value='';panels.forEach(panel=>{{panel.hidden=false;panel.open=true;}});}};
</script></html>""".encode("utf-8")
