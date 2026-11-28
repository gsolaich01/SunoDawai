from .schemas import ExtractedMedicine, ReviewResult, ReviewDecision, ConfirmedMedicine
from .abbreviations import REVIEW_HINTS
from .glossary import detect_form, is_oral, unresolved


def review_extraction(m: ExtractedMedicine) -> ReviewResult:
    reasons = []
    if m.unclear_fields:
        reasons.append("Written but not clearly legible: " + ", ".join(m.unclear_fields))
    elif m.legibility.value != "clear":
        reasons.append("Prescription line is not clearly legible")
    for field in ("name", "strength", "dose", "schedule"):
        if not getattr(m, "raw_" + field) and field not in m.unclear_fields:
            reasons.append(f"Not written on the prescription: {field}; do not infer")
    # Standard shorthand (BD, TDS, AC, 1-0-1...) is expanded by the glossary, not blocked.
    # Only genuinely ambiguous terms (OD on an eye product or unknown form, QD, OU, OS) need a person.
    oral = is_oral(detect_form(m.raw_name, m.raw_dose), m.raw_route)
    text = " ".join(x for x in [m.raw_schedule, m.raw_food, m.raw_route] if x)
    reasons += [REVIEW_HINTS[token] for token in unresolved(text, oral)]
    if reasons:
        return ReviewResult(decision=ReviewDecision.needs_pharmacist_or_prescriber, reasons=reasons)
    return ReviewResult(decision=ReviewDecision.ready_for_caregiver_review, reasons=[])


def make_patient_utterance(m: ConfirmedMedicine) -> str:
    """Speak verbatim caregiver-approved wording, not model-generated medical advice.

    The UI/TTS must request audio in m.instructions_language without automatic translation.
    """
    return f"{m.approved_name}. {m.approved_strength}. {m.approved_instructions}"
