"""Shared graphics for editable PowerPoint and local vector/raster previews."""

import base64
import html
import io
import json
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, features

FONTS = Path(__file__).with_name("fonts")
FONT_NAME = "Vazirmatn"
NAVY, SECONDARY_NAVY = "#172646", "#24395F"
BLUE, TEAL, AQUA, PURPLE, CORAL, WARNING = "#4267C7", "#238C84", "#5EC6B5", "#8464C8", "#E36F7A", "#F1B84B"
PAPER, PALE_BLUE, PALE_TEAL, PALE_PURPLE, PALE_CORAL = "#F4F7FC", "#EAF0FC", "#E6F3F1", "#F0ECF8", "#FBECEF"
INK, MUTED, WHITE, LINE = "#17283E", "#53647A", "#FFFFFF", "#D9E1EC"
# Saturated edges and darker icon ink retain contrast on light surfaces.
ACCENTS = ("#3157AC", "#18726B", "#6949A7", "#A63F5B")
ACCENT_SURFACES = (PALE_BLUE, PALE_TEAL, PALE_PURPLE, PALE_CORAL)
PALETTES = {
    "indigo": (NAVY, BLUE, PALE_BLUE, PAPER, ACCENTS),
    "lagoon": ("#153641", "#18726B", PALE_TEAL, PAPER, ACCENTS[1:] + ACCENTS[:1]),
    "orchid": ("#302442", "#6949A7", PALE_PURPLE, PAPER, ACCENTS[2:] + ACCENTS[:2]),
    # Older plans retain their theme identifier and use the current cool palette.
    "copper": (SECONDARY_NAVY, BLUE, PALE_BLUE, PAPER, ACCENTS),
}
CARD_RADIUS, CARD_PADDING, GAP = 20, 24, 22
TITLE_SIZE, SECTION_SIZE, BODY_SIZE, SOURCE_SIZE = 42, 28, 21, 15
HERO_ICON, CONTENT_ICON, MICRO_ICON = 132, 46, 22
# PowerPoint's shaping/kerning can be wider than Pillow's for the same font.
# Reserve this space when wrapping, while keeping the actual textbox full width.
SLIDE_TEXT_WIDTH_FACTOR = .92
RAQM = features.check("raqm")
ARABIC = re.compile(r"[\u0600-\u06ff]")

# Lucide 1.66.0 geometry, sampled from the original SVGs in 24 × 24 units.
# Bundled locally; no frontend package or network access is needed at runtime.
# ISC/MIT attribution and permission notices are in ICONS-LICENSE.txt.
ICONS = json.loads(Path(__file__).with_name("icons.json").read_text(encoding="utf-8"))
ICON_PALETTES = (
    (ACCENTS[0], ACCENTS[1]), (ACCENTS[1], ACCENTS[2]),
    (ACCENTS[2], ACCENTS[0]), (ACCENTS[3], ACCENTS[0]),
    ("#275C78", ACCENTS[1]), ("#5D4383", ACCENTS[3]),
)


def icon_colors(name, offset=0):
    return ICON_PALETTES[(list(ICONS).index(name) + offset) % len(ICON_PALETTES)]


@lru_cache(maxsize=64)
def font(size, bold=False):
    return ImageFont.truetype(str(FONTS / ("Vazirmatn-Bold.ttf" if bold else "Vazirmatn-Regular.ttf")), size)


def display(text, rtl):
    if RAQM:
        return text, {"direction": "rtl" if rtl else "ltr"}
    if ARABIC.search(text):
        from arabic_reshaper import reshape
        from bidi.algorithm import get_display

        return get_display(reshape(text), base_dir="R" if rtl else "L"), {}
    return text, {}


def fit(text, width, height, maximum, minimum, bold, rtl, *, strict=False):
    """Wrap to actual glyph widths; keep complete words when a line fills."""
    words = str(text).split()
    for size in range(maximum, minimum - 1, -1):
        face = font(size, bold)
        step = math.ceil(size * 1.39)

        def fits(line):
            shown, options = display(line, rtl)
            return face.getlength(shown, **options) <= width

        lines, line = [], ""
        for word in words:
            candidate = f"{line} {word}" if line else word
            if line and not fits(candidate):
                lines.append(line)
                line = ""
            while word and not fits(word):
                cut = next((n for n in range(len(word) - 1, 0, -1) if fits(word[:n])), 1)
                lines.append(word[:cut])
                word = word[cut:]
            line = f"{line} {word}" if line else word
        if line:
            lines.append(line)
        if len(lines) * step <= height:
            return lines, size, step
    if strict:
        raise ValueError("Text does not fit the slide layout; shorten the text or use fewer items per slide")
    cap = max(1, int(height // step))
    visible = lines[:cap]
    if visible:
        last = visible[-1]
        while last and not fits(last + "…"):
            last = last[:-1]
        visible[-1] = last + "…"
    return visible, minimum, step


def icon_image(name, color, size, secondary=None):
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    for index, points in enumerate(ICONS[name]):
        pixels = [(round(x * (size - 7) / 24 + 3), round(y * (size - 7) / 24 + 3)) for x, y in points]
        draw.line(pixels, secondary if secondary and index % 2 else color,
                  width=max(2, size // 14), joint="curve")
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


@dataclass
class Scene:
    width: int
    height: int
    rtl: bool
    commands: list = field(default_factory=list)
    strict_text: bool = False
    template: str = ""

    def rect(self, x, y, w, h, color, radius=0, stroke=None):
        self.commands.append(("rect", x, y, w, h, color, radius, stroke))

    def ellipse(self, x, y, w, h, color):
        self.commands.append(("ellipse", x, y, w, h, color))

    def path(self, points, color, width=2):
        self.commands.append(("path", points, color, width))

    def icon(self, name, x, y, size, color, secondary=None):
        for index, points in enumerate(ICONS[name]):
            self.path([(x + px * size / 24, y + py * size / 24) for px, py in points],
                      secondary if secondary and index % 2 else color, max(1.5, size / 14))

    def text(self, value, x, y, w, h, size, color=INK, *, bold=False, align=None, minimum=None, middle=False,
             justify=False):
        align = align or ("right" if self.rtl else "left")
        measured_width = w * SLIDE_TEXT_WIDTH_FACTOR if self.strict_text else w
        lines, size, step = fit(value, measured_width, h, size, minimum or max(10, int(size * .68)), bold, self.rtl,
                                strict=self.strict_text)
        if middle and lines:
            text_height = (len(lines) - 1) * step + size * 1.2
            y += max(0, (h - text_height) / 2)
        if justify and lines:
            self.commands.append(("paragraph", lines, x, y, w, size, color, bold, step))
            return
        for index, line in enumerate(lines):
            self.commands.append(("text", line, x, y + step * index, w, size, color, bold, align))

    def visual_commands(self):
        """Distribute words for previews; Office receives a real paragraph."""
        for command in self.commands:
            if command[0] != "paragraph":
                yield command
                continue
            _, lines, x, y, width, size, color, bold, step = command
            align = "right" if self.rtl else "left"
            for index, line in enumerate(lines):
                words = line.split()
                if index == len(lines) - 1 or len(words) < 2:
                    yield ("text", line, x, y + step * index, width, size, color, bold, align)
                    continue
                widths = [font(size, bold).getlength(display(word, self.rtl)[0],
                                                    **display(word, self.rtl)[1]) for word in words]
                gap = (width - sum(widths)) / (len(words) - 1)
                cursor = x + width if self.rtl else x
                for word, word_width in zip(words, widths):
                    yield ("text", word, cursor - word_width if self.rtl else cursor, y + step * index,
                           word_width, size, color, bold, align)
                    cursor += (-1 if self.rtl else 1) * (word_width + gap)

    def image(self, value, x, y, w, h):
        with Image.open(io.BytesIO(value)) as obj:
            scale = min(w / obj.width, h / obj.height)
            width, height = obj.width * scale, obj.height * scale
        self.commands.append(("image", value, x + (w - width) / 2, y + (h - height) / 2, width, height))

    def raster(self):
        canvas = Image.new("RGB", (self.width, self.height), WHITE)
        draw = ImageDraw.Draw(canvas)
        for name, *args in self.visual_commands():
            if name == "rect":
                x, y, w, h, color, radius, stroke = args
                draw.rounded_rectangle((x, y, x + w, y + h), radius, color, stroke, width=2)
            elif name == "ellipse":
                x, y, w, h, color = args
                draw.ellipse((x, y, x + w, y + h), color)
            elif name == "path":
                points, color, width = args
                draw.line(points, color, max(1, round(width)), joint="curve")
            elif name == "text":
                value, x, y, w, size, color, bold, align = args
                anchor = {"left": "lt", "center": "mt", "right": "rt"}[align]
                point = x + {"left": 0, "center": w / 2, "right": w}[align], y + int(size * .10)
                shown, options = display(value, self.rtl)
                draw.text(point, shown, color, font(size, bold), anchor=anchor, **options)
            elif name == "image":
                value, x, y, w, h = args
                with Image.open(io.BytesIO(value)) as image:
                    shot = image.convert("RGB").resize((max(1, round(w)), max(1, round(h))), Image.Resampling.LANCZOS)
                    canvas.paste(shot, (round(x), round(y)))
        return canvas

    def svg(self, with_font=True):
        nodes = []
        esc = lambda value: html.escape(value, quote=True)
        for name, *args in self.visual_commands():
            if name == "rect":
                x, y, w, h, color, radius, stroke = args
                nodes.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{color}" stroke="{stroke or "none"}"/>')
            elif name == "ellipse":
                x, y, w, h, color = args
                nodes.append(f'<ellipse cx="{x+w/2}" cy="{y+h/2}" rx="{w/2}" ry="{h/2}" fill="{color}"/>')
            elif name == "path":
                points, color, width = args
                values = " ".join(f"{x},{y}" for x, y in points)
                nodes.append(f'<polyline points="{values}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" stroke-linecap="round"/>')
            elif name == "text":
                value, x, y, w, size, color, bold, align = args
                rtl = self.rtl
                anchor = {"left": "end" if rtl else "start", "center": "middle", "right": "start" if rtl else "end"}[align]
                x += {"left": 0, "center": w / 2, "right": w}[align]
                nodes.append(f'<text x="{x}" y="{y + size * .9}" fill="{color}" font-size="{size}" font-weight="{700 if bold else 400}" text-anchor="{anchor}" direction="{"rtl" if rtl else "ltr"}" unicode-bidi="embed">{esc(value)}</text>')
            elif name == "image":
                value, x, y, w, h = args
                b64 = base64.b64encode(value).decode("ascii")
                nodes.append(f'<image x="{x}" y="{y}" width="{w}" height="{h}" href="data:image/jpeg;base64,{b64}"/>')
        style = svg_font() if with_font else ""
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" viewBox="0 0 {self.width} {self.height}">'
                f'<style>{style}text{{font-family:Vazirmatn,Tahoma,sans-serif}}</style>{"".join(nodes)}</svg>')


@lru_cache(maxsize=1)
def svg_font():
    faces = []
    for name, weight in (("Regular", 400), ("Bold", 700)):
        binary = base64.b64encode((FONTS / f"Vazirmatn-{name}.ttf").read_bytes()).decode("ascii")
        faces.append(f"@font-face{{font-family:Vazirmatn;font-weight:{weight};src:url(data:font/ttf;base64,{binary}) format('truetype')}}")
    return "".join(faces)


def source_image(path):
    with Image.open(path) as image:
        if image.width * image.height > 35_000_000:
            raise ValueError("Oversized source figure")
        image = ImageOps.exif_transpose(image)
        image.thumbnail((1900, 1500))
        rgba = image.convert("RGBA")
        clean = Image.new("RGB", rgba.size, "white")
        clean.paste(rgba, mask=rgba.getchannel("A"))
        output = io.BytesIO()
        clean.save(output, "JPEG", quality=88, optimize=True)
        return output.getvalue()
