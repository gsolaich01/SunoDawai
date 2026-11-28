"""Voice-first questions about the patient's own prescription.

Rule: nothing about a medicine is spoken unless it is (a) a field extracted from the
patient's prescription, quoted verbatim, or (b) a note a person confirmed, quoted verbatim
with who said it. The language model only MAPS the question to ids and a question type
(`map_question`); `compose_answer` is plain code. Anything else becomes a saved question
for the doctor, never a generated answer.
"""

import base64
import json
import logging
import re
import secrets
import subprocess
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import sarvam
from .medvoice import glossary
from .medvoice.prompts import QUESTION_MAP_PROMPT
from .session import session
from .store import transaction
from .language import detect_language, localize
from .voice import audio_for

router = APIRouter(prefix="/api")
log = logging.getLogger("uvicorn.error")

QuestionType = Literal["how_to_take", "when", "dose", "food", "duration", "other"]
TimeOfDay = Literal["morning", "afternoon", "evening", "night", "none"]
Source = Literal["doctor", "pharmacist", "caregiver"]
SOURCE_HI = {"doctor": "डॉक्टर", "pharmacist": "फार्मासिस्ट", "caregiver": "देखभाल करने वाले"}
MAX_AUDIO = 3 * 1024 * 1024


class QuestionMap(BaseModel):
    """The ONLY thing the language model may produce: ids and a category, no prose."""

    model_config = ConfigDict(extra="forbid")
    medicine_ids: list[str]
    question_type: QuestionType
    time_of_day: TimeOfDay
    note_ids: list[str]


# ---------- mapping the question (LLM first, keywords as fallback) ----------

TYPE_WORDS = [
    ("how_to_take", r"कैसे|तरीके|तरीक़े|\bhow\b(?! (?:much|many|long|often))"),
    ("duration", r"कितने दिन|दिनों|कब तक|how long|duration"),
    ("when", r"कितनी बार|कितने बार|how often|कब|\bwhen\b|बजे|समय|\btime\b"),
    ("dose", r"कितनी|कितना|कितने|\bdose\b|dosage|खुराक|मात्रा|how much|how many"),
    ("food", r"खाने|खाना|खाली पेट|भोजन|नाश्ते|\bfood\b|\bmeal\b|dinner|lunch|breakfast|empty stomach"),
]

def keyword_map(question: str, medicines: list[dict]) -> QuestionMap:
    q = question.casefold()
    ids = [
        m["id"]
        for m in medicines
        if len((m["name"] or "").strip()) >= 3 and m["name"].casefold() in q
    ]
    kinds = {kind for kind, pattern in TYPE_WORDS if re.search(pattern, q)}
    tod = next((t for t in ("morning", "afternoon", "evening", "night") if re.search(SLOT_WORDS[t], q)), "none")
    if tod != "none":
        kinds.add("when")
    kind = "how_to_take" if len(kinds) > 1 else next(iter(kinds), "other")
    return QuestionMap(medicine_ids=ids, question_type=kind, time_of_day=tod, note_ids=[])


def map_question(question: str, medicines: list[dict], notes: list[dict]) -> QuestionMap:
    for _attempt in range(2 if sarvam.enabled() else 0):
        try:
            payload = dict(
                question=question,
                medicines=[
                    dict(id=m["id"], name=m["name"], strength=m["strength"]) for m in medicines
                ],
                notes=[dict(id=n["id"], medicine_id=n["line_id"], text=n["text"]) for n in notes],
            )
            mapped = QuestionMap.model_validate(
                sarvam.classify(
                    QUESTION_MAP_PROMPT,
                    json.dumps(payload, ensure_ascii=False),
                    QuestionMap.model_json_schema(),
                )
            )
            known_m = {m["id"] for m in medicines}
            known_n = {n["id"] for n in notes}
            # An id the patient does not have means the model went off-script: discard it all.
            if set(mapped.medicine_ids) <= known_m and set(mapped.note_ids) <= known_n:
                return mapped
        except (sarvam.SarvamError, ValidationError):
            pass
    return keyword_map(question, medicines)


# ---------- composing the answer (plain code, verbatim stored text only) ----------

FIELDS = {
    "dose": ("dose", "raw_dose"),
    "schedule": ("timing", "raw_schedule"),
    "food": ("how to take it with food", "raw_food"),
    "route": ("way of taking it", "raw_route"),
    "duration": ("number of days", "raw_duration"),
    "instructions": ("other instructions", "raw_instructions"),
}
WANTED = {
    "how_to_take": ["dose", "schedule", "food", "route", "instructions", "duration"],
    "when": ["schedule"],
    "dose": ["dose"],
    "food": ["food"],
    "duration": ["duration"],
    "other": [],
}
ASK_PROFESSIONAL = "Please ask your doctor or pharmacist."
UNCHECKED = "Please note: this was read directly from the prescription and no one has checked it yet."
GLOSSARY_NOTE = "Common medical terms such as BD and OD have been explained in plain words."
AMBIGUOUS_HI = {
    "OD": "OD is not clear here: it could mean once a day or the right eye.",
    "QD": "QD is not clear.",
    "OU": "OU is not clear (it is used for eyes).",
    "OS": "OS is not clear (it is used for eyes).",
}
PATTERN = glossary.PATTERN
SLOT = {"morning": 0, "afternoon": 1, "evening": 2, "night": 2}
SLOT_HI = ["in the morning", "in the afternoon", "at night"]


def written(evidence: dict, field: str, key: str):
    """('unclear' | 'missing' | 'ok', value) for one prescription field."""
    if field in evidence.get("unclear_fields", []):
        return "unclear", None
    value = (evidence.get(key) or "").strip()
    return ("ok", value) if value else ("missing", None)


def oral(line: dict) -> bool:
    evidence = line["evidence"]
    form = glossary.detect_form(evidence.get("raw_name"), evidence.get("raw_dose"))
    return glossary.is_oral(form, evidence.get("raw_route"))


def plain(text: str, line: dict) -> str:
    """Stored words with common terms spelled out (Tab. -> Tablet, BD -> twice a day)."""
    return glossary.expand(text, oral(line))


def ambiguity(line: dict) -> list[str]:
    """Plain notes for terms whose meaning is genuinely unclear (never guessed)."""
    evidence = line["evidence"]
    text = " ".join(
        v for f in ("schedule", "food", "route")
        for state, v in [written(evidence, f, FIELDS[f][1])] if state == "ok"
    )
    return [AMBIGUOUS_HI[t] for t in glossary.unresolved(text, oral(line))]


def uses_glossary(line: dict) -> bool:
    """True if speaking this entry turned a standard term (BD, 1-0-1...) into plain words."""
    if line.get("clarification"):
        return False
    evidence = line["evidence"]
    return any(
        glossary.has_abbreviation(v, oral(line))
        for f in FIELDS
        for state, v in [written(evidence, f, FIELDS[f][1])] if state == "ok"
    )


def default_wording(line: dict) -> str:
    """What is spoken when the caregiver types nothing.

    The clear prescription fields (common terms spelled out by the fixed glossary) plus the
    clarification, joined by full stops. Genuinely ambiguous terms are left out. Code
    assembles it; no model writes it.
    """
    parts = [title(line)] if written(line["evidence"], "name", "raw_name")[0] == "ok" else []
    body = instruction(line, ("dose", "schedule", "food", "route", "duration", "instructions"))
    if body:
        parts.append(body)
    return ". ".join(parts)


def title_parts(line: dict) -> tuple[str, str]:
    """('Tablet', 'zerodol-P 10 mg'): the form word is translated, the name never is."""
    evidence = line["evidence"]
    state, name = written(evidence, "name", "raw_name")
    if state != "ok":
        return "This medicine (name unclear)", ""
    strength = written(evidence, "strength", "raw_strength")[1]
    shown = glossary.display_name(name)
    match = glossary.FORM_PREFIX.match(name)
    form, bare = (shown[: len(shown) - len(name[match.end():].strip())].strip(), name[match.end():].strip()) if match else ("", name)
    return form, f"{bare} {strength}" if strength else bare


def title(line: dict) -> str:
    form, name = title_parts(line)
    return f"{form} {name}".strip()


def protected_names(lines: list[dict]) -> list[str]:
    return [name for _, name in (title_parts(ln) for ln in lines) if name]


class Answer(BaseModel):
    text: str
    answered: bool
    ask_doctor: bool = False  # the question could not be answered from stored data
    line_id: str | None = None


SLOT_NAME = {"morning": "In the morning", "afternoon": "In the afternoon", "evening": "In the evening", "night": "At night"}
SLOT_FOR = {"morning": "the morning", "afternoon": "the afternoon", "evening": "the evening", "night": "the night"}
SLOT_WORDS = {  # words that place a stored instruction in the day (en, hi, gu, mr, pa)
    "morning": r"सुबह|सवेरे|सकाळी|સવારે|ਸਵੇਰੇ|காலை|ఉదయం|ಬೆಳಿಗ್ಗೆ|രാവിലെ|সকাল|ସକାଳ|subah|savere|\bmorning\b|breakfast|नाश्ते|नाश्ता|नास्ता|न्याहारी|નાસ્તો|காலை உணவு",
    "afternoon": r"दोपहर|दुपारी|બપોરે|ਦੁਪਹਿਰ|மதியம்|మధ్యాహ్నం|ಮಧ್ಯಾಹ್ನ|ഉച്ചയ്ക്ക്|দুপুর|dopahar|\bafternoon\b|\blunch\b",
    "evening": r"शाम|संध्याकाळी|સાંજે|ਸ਼ਾਮ|மாலை|సాయంత్రం|ಸಂಜೆ|വൈകുന്നേരം|বিকেল|সন্ধ্যা|ସନ୍ଧ୍ୟା|shaam|\bevening\b|\bdinner\b|\bsupper\b",
    "night": r"रात|रात्री|રાત્રે|ਰਾਤ|இரவு|రాత్రి|ರಾತ್ರಿ|രാത്രി|রাত|ରାତି|raat|\bnight\b|bedtime|\bdinner\b|\bsupper\b|सोते समय",
}
CLOCK = re.compile(r"(?<!\d)(\d{1,2})\s*[:.]\s*(\d{2})\s*(am|pm)?|(?<!\d)(\d{1,2})\s*(am|pm)", re.I)


def end(text: str) -> str:
    text = text.strip()
    return text if text[-1:] in "।.!?" else text + "."


def clock_slots(text: str) -> set[str]:
    slots = set()
    for m in CLOCK.finditer(text):
        hour = int(m.group(1) or m.group(4))
        meridiem = (m.group(3) or m.group(5) or "").lower()
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        if hour > 23:
            continue
        slots.add("morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 16 else "evening" if 16 <= hour < 20 else "night")
    return slots


def slots_in(text: str) -> set[str]:
    """Parts of the day a stored instruction mentions. Fixed word lists, clock times and x-y-z counts."""
    slots = {name for name, words in SLOT_WORDS.items() if re.search(words, text, re.I)}
    slots |= clock_slots(text)
    m = PATTERN.search(text)
    if m:
        for index, count in enumerate(m.groups()):
            if int(count):
                slots |= ({"morning"}, {"afternoon"}, {"evening", "night"})[index]
    if re.search(r"(?<![A-Za-z])HS(?![A-Za-z])", text, re.I):
        slots.add("night")
    return slots


def slot_source(line: dict) -> str:
    """The text that says WHEN: the clarification if there is one, otherwise the written fields."""
    if line.get("clarification"):
        return line["clarification"]
    evidence = line["evidence"]
    values = (written(evidence, f, FIELDS[f][1]) for f in ("schedule", "food", "instructions"))
    return " ".join(v for state, v in values if state == "ok")


def instruction(line: dict, fields) -> str:
    """The confirmed instruction in plain words: the clarification, else the clear written
    fields. Ambiguous terms are never spoken."""
    if line.get("clarification"):
        return plain(line["clarification"].strip(), line)
    evidence = line["evidence"]
    parts = []
    for field in fields:
        state, value = written(evidence, field, FIELDS[field][1])
        if state == "ok" and not glossary.unresolved(value, oral(line)):
            parts.append(plain(value, line))
    return ", ".join(parts)


def describe(line: dict, kind: str, notes: list[dict], note_ids: set[str]):
    """Plain sentences for one medicine, and whether anything was found for the patient."""
    name = title(line)
    if line["status"] == "held":
        return [f"{name}: there is no confirmed information yet. {ASK_PROFESSIONAL}"], False
    evidence = line["evidence"]
    sentences, found = [], False
    if kind != "other":
        fields = WANTED[kind]
        body = instruction(line, fields)
        unclear_terms = [] if line.get("clarification") else ambiguity(line)
        if body or unclear_terms:
            sentences.append(f"{name}: {end(body)}" if body else f"{name}.")
            if unclear_terms:
                sentences += unclear_terms + [ASK_PROFESSIONAL]
            found = True
        unclear = [FIELDS[f][0] for f in fields if written(evidence, f, FIELDS[f][1])[0] == "unclear"]
        if unclear and not line.get("clarification"):
            sentences.append(f"{name}: the {', '.join(unclear)} could not be read. {ASK_PROFESSIONAL}")
    for note in notes:
        if note["line_id"] == line["id"] and (kind == "how_to_take" or note["id"] in note_ids):
            sentences.append(f"{name}: {end(note['text'])}")
            found = True
    return sentences, found


def by_time_of_day(lines: list[dict], tod: str):
    """Only the medicines whose stored instruction falls in that part of the day."""
    inside, unknown = [], []
    for line in lines:
        name, source = title(line), slot_source(line)
        if line["status"] == "held":
            unknown.append(name)
            continue
        slots = slots_in(source)
        everything = ("dose", "schedule", "food", "instructions")
        if tod in slots:
            m = None if line.get("clarification") else PATTERN.search(source)
            if m and int(m.group(SLOT[tod] + 1)):  # a 1-0-1 style count: say it for this slot
                rest = instruction(line, ("food", "instructions"))
                body = f"{m.group(SLOT[tod] + 1)} {SLOT_HI[SLOT[tod]]}" + (f", {rest}" if rest else "")
            else:
                body = instruction(line, everything)
            inside.append(f"{name}: {end(body)}" if body else f"{name}.")
        elif not slots:
            body = instruction(line, everything)
            body = body.rstrip("।.! ")
            unknown.append(f"{name} ({body})" if body else name)
    sentences = (
        [f"{SLOT_NAME[tod]} you need to take these medicines:"] + inside
        if inside
        else [f"There is no medicine for {SLOT_FOR[tod]}."]
    )
    if unknown:
        sentences.append("The time is not stated for: " + ", ".join(unknown) + ". " + ASK_PROFESSIONAL)
    return sentences, True


def compose_answer(lines: list[dict], notes: list[dict], mapped: QuestionMap) -> Answer:
    if not lines:
        return Answer(text="There is no prescription yet. Please add a photo of it first.", answered=False)
    targets = [ln for ln in lines if ln["id"] in mapped.medicine_ids]
    if not targets and (len(lines) == 1 or mapped.time_of_day != "none"):
        targets = lines
    if not targets:
        names = "; ".join(title(ln) for ln in lines)
        return Answer(
            text=f"Which medicine are you asking about? Your prescription has: {names}.", answered=False
        )
    note_ids = set(mapped.note_ids)
    unchecked = any(ln["status"] != "approved" for ln in targets)
    if mapped.time_of_day != "none" and mapped.question_type != "other":
        sentences, found = by_time_of_day(targets, mapped.time_of_day)
    else:
        sentences, found = [], False
        for line in targets:
            part, hit = describe(line, mapped.question_type, notes, note_ids)
            sentences += part
            found = found or hit
    if not found:
        sentences = [
            "I do not have this information, so I cannot answer it.",
            ASK_PROFESSIONAL,
            "When you get their answer, you can add it here by speaking.",
        ]
    else:
        if any(uses_glossary(ln) for ln in targets):
            sentences.append(GLOSSARY_NOTE)
        if unchecked:
            sentences.append(UNCHECKED)
    return Answer(
        text=" ".join(sentences),
        answered=found,
        ask_doctor=not found,
        line_id=targets[0]["id"] if len(targets) == 1 else None,
    )


def speakable(text: str, limit: int = 2400) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit]
    ends = [head.rfind(mark) for mark in (". ", "। ", "! ", "? ")]
    cut = max(ends)
    return head[: cut + 1] if cut > 0 else head  # the full text is always on screen


# ---------- storage ----------


def load(owner: str):
    with transaction() as db:
        lines = [
            dict(
                id=r["id"],
                status=r["status"],
                evidence=json.loads(r["evidence"]),
                clarification=r["clarification"],
                clarified_by=r["clarified_by"],
                clarified_at=r["clarified_at"],
            )
            for r in db.execute("SELECT * FROM lines WHERE owner=? ORDER BY position", (owner,))
        ]
        notes = [
            dict(r)
            for r in db.execute("SELECT * FROM notes WHERE owner=? ORDER BY created_at", (owner,))
        ]
    return lines, notes


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_question(owner: str, text: str, line_id: str | None):
    with transaction(True) as db:
        duplicate = db.execute(
            "SELECT 1 FROM questions WHERE owner=? AND text=? AND answered=0 AND line_id IS ?",
            (owner, text, line_id),
        ).fetchone()
        if not duplicate:
            db.execute(
                "INSERT INTO questions(id,owner,line_id,text,created_at) VALUES(?,?,?,?,?)",
                (secrets.token_hex(12), owner, line_id, text, now_iso()),
            )


# ---------- HTTP ----------


class Ask(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    language: str | None = None  # what speech recognition heard, e.g. "hi-IN"; else detected


class Reply(BaseModel):
    transcript: str
    answer: str
    answered: bool
    audio_b64: str | None
    language: str  # the language of `answer` and its audio
    translated: bool  # False: the person's language was not available, so this is English


def speak(text: str, language: str) -> str | None:
    try:
        return base64.b64encode(audio_for(speakable(text), language)).decode()
    except (subprocess.SubprocessError, OSError):
        return None  # the screen still shows the text


def respond(owner: str, question: str, spoken_language: str | None = None) -> Reply:
    lines, notes = load(owner)
    medicines = [
        dict(
            id=ln["id"],
            name=ln["evidence"].get("raw_name"),
            strength=ln["evidence"].get("raw_strength"),
        )
        for ln in lines
    ]
    mapped = map_question(question, medicines, notes)
    answer = compose_answer(lines, notes, mapped)
    if answer.ask_doctor:
        save_question(owner, question, answer.line_id)
    wanted = detect_language(question, spoken_language)
    text, translated = localize(answer.text, wanted, protected_names(lines))
    spoken_in = wanted if translated else "en"
    return Reply(
        transcript=question,
        answer=text,
        answered=answer.answered,
        audio_b64=speak(text, spoken_in),
        language=spoken_in,
        translated=translated,
    )


def hear(audio: UploadFile) -> tuple[str, str | None]:
    """(transcript, language the person spoke in)."""
    if not sarvam.enabled():
        raise HTTPException(
            503, "Voice needs SARVAM_API_KEY. You can type your question instead."
        )
    payload = audio.file.read(MAX_AUDIO + 1)
    if len(payload) > MAX_AUDIO:
        raise HTTPException(413, "That recording is too long. Please speak for under 25 seconds.")
    if not payload:
        raise HTTPException(422, "No sound was recorded. Please try again.")
    try:
        transcript, spoken = sarvam.transcribe(
            payload, audio.filename or "voice.webm", audio.content_type or "audio/webm"
        )
    except sarvam.SarvamError as exc:
        log.warning("speech-to-text failed: %s", exc)
        raise HTTPException(502, f"Could not understand the recording ({str(exc)[:160]}). Please try again or type.")
    if not transcript:
        raise HTTPException(422, "I could not hear that clearly. Please speak again.")
    return transcript[:500], spoken


@router.post("/ask", response_model=Reply)
def ask_text(data: Ask, owner=Depends(session)):
    return respond(owner, data.text.strip(), data.language)


@router.post("/ask/voice", response_model=Reply)
def ask_voice(audio: UploadFile = File(...), owner=Depends(session)):
    transcript, spoken = hear(audio)
    return respond(owner, transcript, spoken)


class Transcript(BaseModel):
    transcript: str
    language_code: str | None = None


@router.post("/transcribe", response_model=Transcript)
@router.post("/notes/transcribe", response_model=Transcript)
def transcribe_note(audio: UploadFile = File(...), owner=Depends(session)):
    transcript, spoken = hear(audio)
    return Transcript(transcript=transcript, language_code=spoken)


class Preview(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@router.post("/notes/preview")
def preview_note(data: Preview, owner=Depends(session)):
    """Read the note back before it is saved, exactly as typed or transcribed."""
    try:
        return Response(audio_for(data.text.strip()), media_type="audio/wav")
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(503, "Could not play this back. Read the text on screen instead.")


class NewNote(BaseModel):
    line_id: str
    text: str = Field(min_length=1, max_length=500)
    source: Source
    confirmed: bool
    question_id: str | None = None


@router.post("/notes")
def add_note(data: NewNote, owner=Depends(session)):
    if not data.confirmed:
        raise HTTPException(422, "Listen to the note and confirm it is exactly what was said.")
    with transaction(True) as db:
        if not db.execute(
            "SELECT 1 FROM lines WHERE owner=? AND id=?", (owner, data.line_id)
        ).fetchone():
            raise HTTPException(404, "That medicine is not in your prescription.")
        note_id = secrets.token_hex(12)
        db.execute(
            "INSERT INTO notes(id,owner,line_id,text,source,created_at) VALUES(?,?,?,?,?,?)",
            (note_id, owner, data.line_id, data.text.strip(), data.source, now_iso()),
        )
        if data.question_id:
            db.execute(
                "UPDATE questions SET answered=1, line_id=COALESCE(line_id, ?) WHERE owner=? AND id=?",
                (data.line_id, owner, data.question_id),
            )
    return {"ok": True, "id": note_id}


@router.get("/assistant")
def overview(owner=Depends(session)):
    lines, notes = load(owner)
    with transaction() as db:
        questions = [
            dict(r)
            for r in db.execute(
                "SELECT id,line_id,text,created_at,answered FROM questions WHERE owner=? ORDER BY created_at",
                (owner,),
            )
        ]
    return dict(
        voice_enabled=sarvam.enabled(),
        medicines=[dict(id=ln["id"], title=title(ln)) for ln in lines],
        questions=questions,
        notes=[dict(n, source_hi=SOURCE_HI[n["source"]]) for n in notes],
    )
