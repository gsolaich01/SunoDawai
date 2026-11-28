"""Conservative shorthand detector. NEVER use this module to generate final instructions."""
import re
from dataclasses import dataclass
from enum import Enum


class ParseStatus(str, Enum):
    EXPLICIT = "explicit_literal_text"
    AMBIGUOUS = "ambiguous_do_not_expand"
    SHORTHAND = "requires_professional_clarification"
    UNRECOGNIZED = "unrecognized_requires_review"


@dataclass(frozen=True)
class ScheduleFinding:
    original: str | None
    status: ParseStatus
    hint_for_reviewer: str
    can_generate_reminder: bool = False


# Candidate meanings are displayed ONLY on the caregiver/professional review screen.
# They must never be interpreted as approved instructions or used to schedule doses.
REVIEW_HINTS = {
    "OD": "Ambiguous: may refer to once daily or the right eye. Ask pharmacist/prescriber.",
    "QD": "Error-prone abbreviation. Ask pharmacist/prescriber for full written instruction.",
    "BD": "Usually twice daily, but exact dose/time/route must be verified.",
    "BID": "Usually twice daily, but exact dose/time/route must be verified.",
    "TDS": "Usually three times daily, but exact dose/time/route must be verified.",
    "TID": "Usually three times daily, but exact dose/time/route must be verified.",
    "QID": "Usually four times daily, but exact dose/time/route must be verified.",
    "HS": "Usually bedtime; requires clarification of complete directions.",
    "SOS": "As-needed direction requires indication, limits and interval clarification.",
    "PRN": "As-needed direction requires indication, limits and interval clarification.",
    "AC": "Usually before food; verify complete administration directions.",
    "PC": "Usually after food; verify complete administration directions.",
    "OU": "Eye shorthand: ask professional to confirm route and laterality.",
    "OS": "Eye shorthand: ask professional to confirm route and laterality.",
}


def assess_shorthand(text: str | None) -> ScheduleFinding:
    if not text or not text.strip():
        return ScheduleFinding(text, ParseStatus.UNRECOGNIZED, "No instructions found")
    s = text.strip().upper()
    tokens = re.findall(r"[A-Z]+", s)
    risky = [t for t in tokens if t in REVIEW_HINTS]
    if "OD" in risky or "QD" in risky:
        return ScheduleFinding(text, ParseStatus.AMBIGUOUS, REVIEW_HINTS["OD" if "OD" in risky else "QD"])
    if risky:
        return ScheduleFinding(text, ParseStatus.SHORTHAND, " ".join(REVIEW_HINTS[t] for t in dict.fromkeys(risky)))
    if re.search(r"\b\d+\s*[-–]\s*\d+\s*[-–]\s*\d+\b", s):
        return ScheduleFinding(text, ParseStatus.SHORTHAND, "Possible morning/midday/night dose pattern; exact meaning, dose, and route need verification.")
    return ScheduleFinding(text, ParseStatus.UNRECOGNIZED, "Preserve exact text and obtain explicit approved instructions")
