"""Which language a person speaks, and putting an answer into it.

Answers are built in plain English by code from stored data (assistant.py). This module
detects the person's language and translates the finished answer with Sarvam's translation
model, so nothing is left half in English. Medicine names are protected, every number must
survive, and if anything looks wrong the English original is used instead of risking a
wrong dose.
"""

import re
import unicodedata

from . import sarvam

# Languages Sarvam can both translate and speak.
SUPPORTED = ("en", "hi", "mr", "gu", "pa", "ta", "te", "kn", "ml", "bn", "od")
NAMES = {
    "en": "English", "hi": "हिन्दी", "mr": "मराठी", "gu": "ગુજરાતી", "pa": "ਪੰਜਾਬੀ",
    "ta": "தமிழ்", "te": "తెలుగు", "kn": "ಕನ್ನಡ", "ml": "മലയാളം", "bn": "বাংলা", "od": "ଓଡ଼ିଆ",
}
SCRIPTS = [
    ("hi", "ऀ", "ॿ"), ("bn", "ঀ", "৿"), ("pa", "਀", "੿"),
    ("gu", "઀", "૿"), ("od", "଀", "୿"), ("ta", "஀", "௿"),
    ("te", "ఀ", "౿"), ("kn", "ಀ", "೿"), ("ml", "ഀ", "ൿ"),
]
CHUNK = 1500  # sarvam-translate:v1 accepts 2000 characters


def short(code: str | None) -> str:
    return (code or "").split("-")[0].lower()


def guess_language(text: str) -> str | None:
    """Short language code by script (Devanagari reads as Hindi; Marathi shares it)."""
    counts: dict[str, int] = {}
    for char in text:
        for code, low, high in SCRIPTS:
            if low <= char <= high:
                counts[code] = counts.get(code, 0) + 1
        if char.isascii() and char.isalpha():
            counts["en"] = counts.get("en", 0) + 1
    return max(counts, key=counts.get) if counts else None


def detect_language(question: str, spoken_code: str | None = None) -> str:
    """The language to answer in: what the speech recogniser heard, else the text itself."""
    code = short(spoken_code)
    if code in SUPPORTED:
        return code
    guess = guess_language(question)
    if guess == "hi" and sarvam.enabled():  # Hindi and Marathi share a script: ask Sarvam
        try:
            identified = short(sarvam.identify_language(question))
            if identified in SUPPORTED:
                return identified
        except sarvam.SarvamError:
            pass
    return guess if guess in SUPPORTED else "en"


def numbers(text: str) -> list[int]:
    """Every number in the text, whatever script its digits are written in."""
    return sorted(
        int("".join(str(unicodedata.decimal(c)) for c in match))
        for match in re.findall(r"\d+", text)
    )


def chunks(text: str, limit: int = CHUNK) -> list[str]:
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?।])\s+", text):
        if current and len(current) + len(sentence) + 1 > limit:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    return parts + [current] if current else parts


def localize(text: str, language: str, names: list[str] | tuple = ()) -> tuple[str, bool]:
    """(text in the language, True) or (the English original, False) if it cannot be trusted."""
    if language == "en":
        return text, True
    if language not in SUPPORTED or not sarvam.enabled():
        return text, False
    tokens: dict[str, str] = {}
    protected = text
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        if name in protected:
            token = f"MED{len(tokens) + 1}"
            tokens[token] = name
            protected = protected.replace(name, token)
    try:
        out = " ".join(sarvam.translate(part, language) for part in chunks(protected))
    except sarvam.SarvamError:
        return text, False
    for token in tokens:  # a medicine name must come back exactly once per mention
        if out.count(token) != protected.count(token):
            return text, False
    for token, name in tokens.items():
        out = out.replace(token, name)
    if not out.strip() or numbers(out) != numbers(text):  # a changed number is a changed dose
        return text, False
    return out, True
