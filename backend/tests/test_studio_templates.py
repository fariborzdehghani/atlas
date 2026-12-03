"""Regression coverage for varied compositions without losing validated content."""

import io
import json
from dataclasses import replace

import pytest
from pptx import Presentation

from app.studio.layouts import slide_scenes
from app.studio.plan import Evidence, validate_plan
from app.studio.render import render
from app.studio.slide_templates import REGISTRY, informational_slide


LEGACY_DRAFT_TEMPLATES = {
    "hero": "hero_insight",
    "columns": "mosaic",
    "bands": "spotlight",
    "split": "spotlight",
    "statement": "magazine_editorial",
}


def sample(language, count=3, template="auto"):
    points = (["وضعیت آب‌بندی پمپ در بازدید دوره‌ای بررسی می‌شود.",
               "نتایج بازرسی در پروندهٔ تجهیز ثبت می‌شود.",
               "تیم نگهداری سوابق تعمیرات تجهیز را بررسی می‌کند."] if language == "fa" else
              ["The seal condition is checked during routine rounds.",
               "Inspection findings are recorded in the equipment log.",
               "The maintenance team reviews the equipment repair records."])
    lines = (points * 2)[:count]
    source = Evidence("S1", "fixture", "Inspection manual", 7, " ".join(lines))
    raw = {"title": "مرور نگهداری تجهیز" if language == "fa" else "Equipment maintenance review",
           "language": language, "sections": [{"title": "Inspection", "template": template,
           "icon": "wrench", "lines": [{"text": text, "source": "S1", "quote": text,
                                        "icon": ("droplet", "clipboard", "wrench")[i % 3]}
                                       for i, text in enumerate(lines)]}]}
    return validate_plan("slides", json.dumps(raw), {"S1": source}, {}, {}, True)


@pytest.mark.parametrize("language", ["fa", "en"])
@pytest.mark.parametrize("requested", ["auto", "hero"])
def test_repeated_model_defaults_still_use_five_distinct_compositions(language, requested):
    content = sample(language, template=requested)
    section = content.plan.sections[0]
    content = replace(content, plan=content.plan.model_copy(update={"sections": [section] * 6}))
    usage, previous, selected = {}, None, []
    for index in range(6):
        scene, previous = informational_slide(content, section, index, section.title, "",
            [line.text for line in section.lines], [line.icon for line in section.lines], usage, previous)
        selected.append(previous)
        # Large editable icon geometry, rather than a tiny bullet decoration.
        assert max(command[3] for command in scene.commands if command[0] == "path") >= 5
    assert len(set(selected[:5])) == 5
    assert all(a != b for a, b in zip(selected, selected[1:]))
    scenes = list(slide_scenes(content))[1:]
    # Color and text changes alone do not count as a different composition.
    geometry = [tuple(command[1:5] for command in scene.commands if command[0] == "rect") for scene in scenes]
    assert len(set(geometry[:5])) == 5
    deck = Presentation(io.BytesIO(render(content)[0][0].data))
    assert len(deck.slides) == 7
    for slide in list(deck.slides)[1:]:
        visible = " ".join(shape.text for shape in slide.shapes if shape.has_text_frame).translate(
            dict.fromkeys(map(ord, "\u200e\u202a\u202c")))
        assert all(line.text in visible for line in section.lines)
        assert "[S1]" not in visible and "[S1]" not in slide.notes_slide.notes_text_frame.text
        assert not slide.shapes._spTree.xpath(".//p:pic")  # Graphics remain editable.


@pytest.mark.parametrize("language", ["fa", "en"])
@pytest.mark.parametrize("count", range(1, 7))
@pytest.mark.parametrize("template", LEGACY_DRAFT_TEMPLATES)
def test_templates_fit_complete_text_in_both_directions(language, count, template):
    content = sample(language, count, template)
    section = content.plan.sections[0]
    scene = list(slide_scenes(content))[1]
    assert section.template == LEGACY_DRAFT_TEMPLATES[template]
    assert scene.template in REGISTRY
    assert scene.template not in LEGACY_DRAFT_TEMPLATES
    text = " ".join(command[1] if command[0] == "text" else " ".join(command[1])
                    for command in scene.commands if command[0] in {"text", "paragraph"})
    assert all(line.text in text for line in section.lines) and "…" not in text
    for command in scene.commands:
        if command[0] == "paragraph":
            _, lines, x, y, width, size, _, _, step = command
            assert 0 <= x < x + width <= 1280
            assert y >= 0 and y + (len(lines) - 1) * step + size * 1.2 <= 623
            bottom = y + (len(lines) - 1) * step + size * 1.2
            # Inspect the allocated text region as well as text fit: a large
            # graphic must not occupy the same region in either direction.
            assert not any(x < px < x + width and y < py < bottom
                           for path in scene.commands if path[0] == "path" for px, py in path[1])
    assert scene.rtl == (language == "fa")


def test_ordered_process_and_comparison_are_not_reinterpreted_as_decorative_templates():
    content = sample("en")
    original = content.plan.sections[0]
    sections = [original.model_copy(update={"layout": layout, "template": "hero"})
                for layout in ("process", "comparison")]
    content = replace(content, plan=content.plan.model_copy(update={"sections": sections}))
    scenes = list(slide_scenes(content))[1:]
    process_labels = [command[1] for command in scenes[0].commands if command[0] == "text"]
    assert all(str(index) in process_labels for index in range(1, 4))
    assert not any(command[0] == "rect" and command[3] == 360 for scene in scenes for command in scene.commands)
