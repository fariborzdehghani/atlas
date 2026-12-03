"""Resolve slide language from the user's instructions, independently of evidence."""

import re

_NAMED_LANGUAGE = re.compile(
    r"\b(?:in|(?:translate|switch|change)\s+(?:it\s+)?to)\s+(english|persian|farsi)\b"
    r"|\b(?:want|prefer)\s+(english|persian|farsi)\b"
    r"|\b(english|persian|farsi)[ -]+(?:version|slides|deck|presentation|please)\b"
    r"|(?:به\s*(?:(?:زبان|صورت)\s*)?)(انگلیسی|فارسی)(?!\w)"
    r"|(?<!\w)(انگلیسی|فارسی)\s+(?:می\s*(?:خواهم|خوام)|باش(?:د|ه)|کن|بساز|لطفا)(?!\w)",
    re.I,
)
_ENGLISH = {"english", "انگلیسی"}
_LANGUAGES = _ENGLISH | {"persian", "farsi", "فارسی"}
_PERSIAN_LETTER = re.compile(r"[\u0621-\u063a\u0641-\u064aپچژگکی]")
_LATIN_WORD = re.compile(r"\b(?=[A-Za-z]*[a-z])[A-Za-z]{2,}\b|\b[A-Z]{2,}\s+[A-Z]{2,}\b")
_MEASUREMENT = re.compile(r"^[+−-]?\s*\d[\d.,٫٬/\s–-]*\s*[A-Za-z°%³²/]{0,12}$")


def requested_slide_language(*requests):
    language = "fa"
    for request in requests:
        text = " ".join(request.casefold().replace("\u200c", " ").split())
        standalone = re.sub(r"^(?:only|فقط)\s+|\s+only$", "", text.strip(" !?.؟"))
        if standalone in _LANGUAGES:
            language = "en" if standalone in _ENGLISH else "fa"
        for match in _NAMED_LANGUAGE.finditer(text):
            before, after = text[:match.start()].rstrip(), text[match.end():].lstrip()
            if re.search(r"(?:\bnot|\bnever|نه|بدون)\s*$", before) or re.match(r"نباش|نمی\s*خوا|نکن", after):
                continue
            name = next(group for group in match.groups() if group)
            language = "en" if name in _ENGLISH else "fa"
    return language


def slide_language_instruction(language):
    if not language:
        return ""
    name = "Persian (Farsi)" if language == "fa" else "English"
    return (
        f" Output language is {name}. Write all authored titles, headings, subtitles and body text "
        f"in {name}, regardless of the language of the sources or search queries. Preserve exact "
        "equipment tags, acronyms, proper names, units and original source quotes."
    )


def slide_text_matches(text, language):
    if not language:
        return True
    for phrase in text.split(" · "):
        persian = bool(_PERSIAN_LETTER.search(phrase))
        if language == "fa" and not persian and _LATIN_WORD.search(phrase) and not _MEASUREMENT.fullmatch(phrase.strip()):
            return False
        if language == "en" and persian:
            return False
    return True
