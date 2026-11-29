"""Every fixed English phrase the answer builder can say, for the built-in translation table.

`required_phrases()` is the single source of truth: scripts/generate_phrases.py translates
exactly these into app/phrases.json, and a test fails if the table is ever missing one.
"""

from . import assistant
from .medvoice import glossary

# Words people write in clarifications and prescriptions that the glossary leaves as written.
STORED_TEXT = [
    "daily", "after breakfast and dinner", "after breakfast", "before breakfast", "after lunch",
    "before lunch", "after dinner", "before dinner", "after meals", "before meals",
    "on an empty stomach", "with water", "at night", "in the morning", "in the afternoon",
    "in the evening",
]


def required_phrases() -> list[str]:
    phrases = [
        assistant.ASK_PROFESSIONAL, assistant.UNCHECKED, assistant.GLOSSARY_NOTE,
        *assistant.AMBIGUOUS_HI.values(), assistant.NOT_STATED, assistant.NO_INFO,
        assistant.NAME_UNCLEAR, assistant.NO_PRESCRIPTION, assistant.WHICH_MEDICINE,
        assistant.DONT_KNOW, assistant.ADD_ANSWER,
    ]
    for tod in ("morning", "afternoon", "evening", "night"):
        phrases += [assistant.lead(tod), assistant.none_for(tod)]
    phrases += [assistant.could_not_read(label) for label, _ in assistant.FIELDS.values()]
    phrases += [assistant.could_not_read("strength")]
    phrases += sorted(set(glossary.FORM_NAMES.values()))
    phrases += sorted(set(glossary.FREQUENCY.values()))
    for when in glossary.SLOT_LABEL:
        phrases += [f"1 dose {when}", f"{{n}} doses {when}"]
    phrases += [" and "]
    for unit in ("day", "week", "month"):
        phrases += [f"for 1 {unit}", f"for {{n}} {unit}s", f"1 {unit}", f"{{n}} {unit}s"]
    for unit in ("tablet", "capsule", "teaspoon", "tablespoon", "drop"):
        phrases += [f"1 {unit}", f"{{n}} {unit}s"]
    phrases += ["{n} ml"] + STORED_TEXT
    return list(dict.fromkeys(phrases))
