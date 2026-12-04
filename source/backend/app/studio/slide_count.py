"""Explicit presentation length is a contract, including its cover."""

import re

from ..providers import ProviderError

MAX_SLIDES = 100
SLIDE_BATCH_SIZE = 12
MIN_SLIDE_ITEMS = 3
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_FA_SMALL = ("", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه", "ده", "یازده",
             "دوازده", "سیزده", "چهارده", "پانزده", "شانزده", "هفده", "هجده", "نوزده")
_EN_SMALL = ("", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
             "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_FA_TENS = ("", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود")
_EN_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_WORDS = {"صد": 100, "one hundred": 100}
for _number in range(1, 100):
    _ten, _one = divmod(_number, 10)
    _fa = _FA_SMALL[_number] if _number < 20 else _FA_TENS[_ten] + (" و " + _FA_SMALL[_one] if _one else "")
    _en = _EN_SMALL[_number] if _number < 20 else _EN_TENS[_ten] + (" " + _EN_SMALL[_one] if _one else "")
    _WORDS[_fa] = _WORDS[_en] = _number
    _WORDS[_en.replace(" ", "-")] = _number

_COUNT = re.compile(
    r"(?<![\w.])([+-]?\d+|" + "|".join(re.escape(word) for word in sorted(_WORDS, key=len, reverse=True))
    + r")[\s-]*(?:تا\s*)?(?:اسلاید(?:ی)?|صفحه(?:\s?ای)?|صفحات|slides?|pages?)(?!\w)", re.I,
)
_SINGLE = re.compile(
    r"(?<!\w)(?:(?:فقط|تنها|دقیقاً|دقیقا)\s+یه\s*(?:اسلاید|صفحه)|"
    r"تک[\s-]*(?:اسلاید|صفحه)(?:\s?ای|ی)?)(?!\w)|"
    r"\b(?:(?:only|exactly)\s+a|(?:a\s+)?single)[ -]+(?:slide|page)\b", re.I,
)
_COVER_AFTER = re.compile(r"^\s*(?:(?:برای|مخصوص|for|the)\s+)*(?:کاور|جلد|عنوان|cover|title)\b", re.I)
_COVER_BEFORE = re.compile(r"(?:کاور|جلد|cover|title)\W*$", re.I)


def requested_slide_count(request):
    # ZWNJ, Persian/Arabic numerals, and adjectival forms such as ۸ صفحه‌ای
    # describe the same total. Keep the last explicit count when it is revised.
    normalized = " ".join(request.translate(_DIGITS).replace("\u200c", " ").split())
    normalized = re.sub(r"(?<=[\u0600-\u06ff])(?=[+-]?\d)", " ", normalized)
    matches = []
    def add(match, count):
        cover = bool(_COVER_AFTER.search(normalized[match.end():])
                     or _COVER_BEFORE.search(normalized[:match.start()]))
        matches.append((match.start(), count, cover))
    for match in _SINGLE.finditer(normalized):
        add(match, 1)
    for match in _COUNT.finditer(normalized):
        printed = match[1].lower()
        count = _WORDS.get(printed)
        if count is None:
            count = int(printed) if len(printed) <= 4 else MAX_SLIDES + 1
        add(match, count)
    candidates = [match for match in matches if not match[2]] or matches
    return max(candidates)[1] if candidates else None


def validate_slide_count(count):
    if count is not None and not 1 <= count <= MAX_SLIDES:
        raise ProviderError(f"تعداد اسلاید باید بین ۱ و {MAX_SLIDES} باشد.")


class SlideCountError(ProviderError):
    def __init__(self, requested):
        super().__init__(f"ساخت ارائه با دقیقاً {requested} اسلاید کامل نشد. "
                         "دوباره تلاش کنید یا محتوای بیشتری در اختیار سیستم بگذارید.")


class SlideItemsError(ProviderError):
    def __init__(self):
        super().__init__("هر اسلاید باید دست‌کم سه مورد متمایز از عنوان یا محتوا داشته باشد. "
                         "محتوای بیشتری بدهید یا اسلایدهای کمتری درخواست کنید.")


def slide_text_key(value):
    return " ".join(value.split()).casefold()


def slide_title_and_subtitle(content, section):
    if not content.single_slide:
        return section.title, ""
    title, subtitle = content.plan.title, content.plan.subtitle.strip()
    if slide_text_key(title) == slide_text_key(subtitle):
        subtitle = ""
    return title, subtitle


def underfilled_slides(content):
    """Count visible content, independently of visual decoration and line wrapping."""
    underfilled = []
    for index, section in enumerate(content.plan.sections):
        title, subtitle = slide_title_and_subtitle(content, section)
        items = {slide_text_key(value) for value in (title, subtitle, *(line.text for line in section.lines))}
        items.discard("")
        visual = section.figure in content.figures or index in content.charts
        if len(items) + visual < MIN_SLIDE_ITEMS:
            underfilled.append(index + (1 if content.single_slide else 2))
    return underfilled


def require_slide_count(actual, requested):
    if requested is not None and actual != requested:
        raise SlideCountError(requested)
