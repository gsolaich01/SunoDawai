"""Fixed glossary of common prescription terms, so patients hear plain words, not BD / OD / Syp.

Deterministic tables only: no model decides what a term means. A term with a standard
meaning in context is expanded. A term that is genuinely ambiguous (OD on an eye product, QD,
OU, OS) is NOT expanded and still needs a person to clarify it.
"""

import re

FORM_NAMES = {
    "tab": "Tablet", "tabs": "Tablet", "tablet": "Tablet", "tablets": "Tablet",
    "cap": "Capsule", "caps": "Capsule", "capsule": "Capsule", "capsules": "Capsule",
    "syp": "Syrup", "syr": "Syrup", "syrup": "Syrup",
    "susp": "Suspension", "suspension": "Suspension",
    "inj": "Injection", "injection": "Injection",
    "oint": "Ointment", "ointment": "Ointment",
    "cream": "Cream", "gel": "Gel", "lotion": "Lotion",
    "drop": "Drops", "drops": "Drops", "gtt": "Drops",
    "sachet": "Sachet", "inhaler": "Inhaler", "powder": "Powder",
}
ORAL = {"Tablet", "Capsule", "Syrup", "Suspension", "Sachet", "Powder"}
EYE_EAR = re.compile(r"\b(eye|ear|nasal|nose|ophth|optic|otic)\b|आँख|आंख|कान|नाक", re.I)
FORM_PREFIX = re.compile(
    r"^\s*(" + "|".join(sorted(FORM_NAMES, key=len, reverse=True)) + r")\b\.?\s*", re.I
)

FREQUENCY = {
    "OD": "once a day",
    "BD": "twice a day", "BID": "twice a day",
    "TDS": "three times a day", "TID": "three times a day",
    "QID": "four times a day",
    "HS": "at bedtime",
    "SOS": "when needed", "PRN": "when needed",
    "STAT": "immediately",
    "AC": "before food",
    "PC": "after food",
}
ALWAYS_AMBIGUOUS = {"QD", "OU", "OS"}
TOKEN = re.compile(
    r"(?<![A-Za-z])(" + "|".join(list(FREQUENCY) + sorted(ALWAYS_AMBIGUOUS)) + r")(?![A-Za-z])", re.I
)
PATTERN = re.compile(r"(?<!\d)(\d)\s*[-–]\s*(\d)\s*[-–]\s*(\d)(?!\d)")
SLOT_LABEL = ("in the morning", "in the afternoon", "at night")
LOOSE_FORM = re.compile(r"\b(tabs?|caps?|syp|syr)\b\.?", re.I)
LOOSE_FORM_WORD = {"tab": "tablet", "tabs": "tablets", "cap": "capsule", "caps": "capsules", "syp": "syrup", "syr": "syrup"}
DURATION = re.compile(r"(?:(x|×|for)\s*)?(\d+)\s*(days?|d|weeks?|wks?|w|months?)\b", re.I)
DURATION_WORD = {"d": "days", "w": "weeks", "m": "months"}
SPOON = re.compile(r"(?<![\d.])(\d+)\s*(tsp|tbsp)\b\.?", re.I)
SPOON_WORD = {"tsp": "teaspoon", "tbsp": "tablespoon"}


def dose_phrase(count: str, when: str) -> str:
    """'1 dose in the morning' / '2 doses at night': never a bare number, never a clock time."""
    return f"{count} dose {when}" if int(count) == 1 else f"{count} doses {when}"


def detect_form(name: str | None, dose: str | None = None) -> str | None:
    match = FORM_PREFIX.match(name or "")
    if match:
        return FORM_NAMES[match.group(1).lower()]
    text = (dose or "").lower()
    if re.search(r"\btabs?\b|\btablets?\b", text):
        return "Tablet"
    if re.search(r"\bcaps?\b|\bcapsules?\b", text):
        return "Capsule"
    if re.search(r"\btsp\b|spoon", text):
        return "Syrup"
    return None


def is_oral(form: str | None, route: str | None = None) -> bool:
    return form in ORAL and not EYE_EAR.search(route or "")


def display_name(name: str) -> str:
    """'Tab. ceroxim 250mg' -> 'Tablet ceroxim 250mg'."""
    match = FORM_PREFIX.match(name)
    if not match:
        return name
    return f"{FORM_NAMES[match.group(1).lower()]} {name[match.end():]}".strip()


def unresolved(text: str, oral: bool) -> list[str]:
    """Terms in this text whose meaning is genuinely unclear (so they are never spoken)."""
    found = []
    for match in TOKEN.finditer(text or ""):
        token = match.group(1).upper()
        if (token in ALWAYS_AMBIGUOUS or (token == "OD" and not oral)) and token not in found:
            found.append(token)
    return found


def has_abbreviation(text: str, oral: bool) -> bool:
    """True if this text contains a term that expand() turns into plain words."""
    if PATTERN.search(text or ""):
        return True
    return any(
        (t := m.group(1).upper()) in FREQUENCY and (t != "OD" or oral)
        for m in TOKEN.finditer(text or "")
    )


def expand(text: str, oral: bool) -> str:
    """Plain-language version of the text. Ambiguous terms are left exactly as written."""

    def term(match):
        token = match.group(1).upper()
        return FREQUENCY[token] if token in FREQUENCY and (token != "OD" or oral) else match.group(0)

    def count(match):
        parts = [dose_phrase(n, SLOT_LABEL[i]) for i, n in enumerate(match.groups()) if int(n)]
        return " and ".join(parts) if parts else match.group(0)

    def duration(match):
        lead, number, unit = match.group(1), match.group(2), match.group(3).lower()
        if not lead and match.group(0).strip() != text.strip():
            return match.group(0)  # "after 3 days" in a sentence: leave it alone
        word = DURATION_WORD[unit[0]]
        word = word[:-1] if int(number) == 1 else word  # "1 day", "2 days"
        return (f"for {number} " if lead else f"{number} ") + word

    out = TOKEN.sub(term, text)
    out = PATTERN.sub(count, out)
    out = DURATION.sub(duration, out)
    out = SPOON.sub(lambda m: f"{m.group(1)} {SPOON_WORD[m.group(2).lower()]}" + ("" if m.group(1) == "1" else "s"), out)
    return LOOSE_FORM.sub(lambda m: LOOSE_FORM_WORD[m.group(1).lower()], out)
