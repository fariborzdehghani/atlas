"""Arithmetic context for reviewing measurements printed in different units."""
import re
from collections import defaultdict


# (base unit, multiplier, offset). These values help compare readings and
# never replace the text, identify a property, or establish a permitted limit.
UNITS = {}
for base, choices in {
    "mm": [(1, "mm millimeter millimeters millimetre millimetres"), (10, "cm"),
           (1000, "m meter meters metre metres"), (25.4, 'in. inch inches ″'), (304.8, "ft feet foot")],
    "g": [(1, "g gram grams"), (0.001, "mg"), (1000, "kg"), (453.59237, "lb lbs")],
    "s": [(1, "s sec seconds"), (60, "min minutes"), (3600, "h hr hours")],
    "Pa": [(1, "Pa"), (1000, "kPa"), (1_000_000, "MPa"), (100, "mbar"), (100_000, "bar")],
    "°C": [(1, "°C")],
}.items():
    for scale, names in choices:
        for name in names.split():
            UNITS[name] = (base, scale, 0)
UNITS["°F"] = ("°C", 5 / 9, -32)
for alias, symbol in {
    "میلی‌متر": "mm", "میلی متر": "mm", "سانتی‌متر": "cm", "سانتی متر": "cm",
    "متر": "m", "اینچ": "inch", "فوت": "ft", "گرم": "g", "کیلوگرم": "kg",
    "میلی‌گرم": "mg", "پوند": "lb", "ثانیه": "s", "دقیقه": "min", "ساعت": "h",
    "پاسکال": "Pa", "کیلوپاسکال": "kPa", "مگاپاسکال": "MPa",
    "درجه سلسیوس": "°C", "درجه سانتی‌گراد": "°C", "درجه فارنهایت": "°F",
}.items():
    UNITS[alias] = UNITS[symbol]

UNIT_PATTERN = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))
MEASURE = re.compile(
    r"(?<![\w/.,٬+−-])([+−-]?(?:(?:\d{1,12}[ \t]+)?\d{1,12}/\d{1,12}|\d{1,12}(?:[.,٫]\d{1,12})?))"
    r"[ \t\u00a0]*(" + UNIT_PATTERN + r")(?![\w/²³^]|\s*/|\([ga]\))"
)


def comparable_passages(sources, cited):
    results = []
    for s in sources:
        if s["number"] not in cited:
            continue
        text = s["text"]
        groups = defaultdict(list)
        for m in MEASURE.finditer(text):
            if re.fullmatch(r"[+−-]?[1-9]\d*,\d{3}", m[1]):
                continue  # Could be a thousands separator or a decimal comma.
            number = m[1].replace("−", "-").replace("٫", ".").replace(",", ".")
            if "/" in number:
                whole, _, fraction = " ".join(number.lstrip("+-").split()).rpartition(" ")
                numerator, denominator = fraction.split("/")
                if not int(denominator):
                    continue
                magnitude = int(whole or 0) + int(numerator) / int(denominator)
                amount = -magnitude if number.startswith("-") else magnitude
            else:
                amount = float(number)
            base, scale, offset = UNITS[m[2]]
            value = (amount + offset) * scale
            groups[base].append((scale, offset, m[0], f"{value:.8g} {base}", m.span()))
        readings, ranges = {}, []
        for entries in groups.values():
            if len({(scale, offset) for scale, offset, *_ in entries}) < 2:
                continue
            for _, _, printed, converted, (start, end) in entries[:40]:
                readings[printed] = converted
                ranges.append((max(0, start - 150), min(len(text), end + 180)))
        if readings:
            merged = []
            for start, end in sorted(ranges):
                if merged and start <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], end)
                else:
                    merged.append([start, end])
            results.append({"source": s["number"], "unit_comparisons": readings,
                            "excerpts": [text[a:b] for a, b in merged][:8]})
    return results
