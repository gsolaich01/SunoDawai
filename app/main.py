import io
import json
import os
import secrets
import subprocess
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import (
    Cookie,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import AwareDatetime, BaseModel, Field

from .medvoice.gemini_extract import extract_image
from .medvoice.review import review_extraction
from .medvoice.schemas import ConfirmedMedicine
from . import assistant, demo, sarvam
from .assistant import Source
from .session import session
from .store import initialize, review_item, transaction
from .keys import key as env_key
from .language import localize
from .voice import ASSETS, audio_for, language_code


@asynccontextmanager
async def lifespan(app):
    initialize()
    yield


app = FastAPI(title="SunoDawai", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ASSETS), name="static")
app.include_router(assistant.router)


@app.middleware("http")
async def local_requests(request: Request, call_next):
    origin = request.headers.get("origin")
    if (
        request.method not in ("HEAD", "GET")
        and origin
        and urlsplit(origin).netloc != request.headers.get("host")
    ):
        return JSONResponse(
            {"detail": "Open the app directly to make changes."}, status_code=403
        )
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
def home(suno_session: str | None = Cookie(None)):
    response = FileResponse(ASSETS / "index.html")
    if not suno_session:
        response.set_cookie(
            "suno_session",
            secrets.token_urlsafe(32),
            httponly=True,
            samesite="strict",
            max_age=60 * 60 * 24 * 30,
        )
    return response


class Start(BaseModel):
    previous_id: str | None = None


class Edit(BaseModel):
    version: int = Field(ge=1)


Language = Literal["auto", "en", "hi", "mr", "gu", "pa", "ta", "te", "kn", "ml", "bn", "od"]


class Approval(Edit):
    # Optional, any language. Empty means: speak the stored prescription text and clarification.
    spoken: str = Field(default="", max_length=500)
    language: Language = "auto"
    scheduled: AwareDatetime
    checked: bool


class Respond(Edit):
    action: Literal["taken", "snooze"]


def utc_now():
    return datetime.now(timezone.utc)


def plan_for(db, owner):
    return db.execute("SELECT id FROM plans WHERE owner=?", (owner,)).fetchone()


def replace_plan(owner, previous_id, entries, image):
    if not entries or len(entries) > 30:
        raise HTTPException(
            422,
            "No usable list found, or the image has over 30 entries. Try one clear page.",
        )
    with transaction(True) as db:
        current = plan_for(db, owner)
        if (current["id"] if current else None) != previous_id:
            raise HTTPException(409, "The plan changed. Reload before replacing it.")
        db.execute("DELETE FROM plans WHERE owner=?", (owner,))
        db.execute(
            "INSERT INTO plans(owner,id,sample,image) VALUES(?,?,0,?)",
            (owner, secrets.token_hex(12), image),
        )
        for index, entry in enumerate(entries):
            reasons = review_extraction(entry).reasons
            db.execute(
                """INSERT INTO lines(id,owner,position,evidence,reasons,spoken)
                          VALUES(?,?,?,?,?,?)""",
                (
                    secrets.token_hex(12),
                    owner,
                    index,
                    entry.model_dump_json(),
                    json.dumps(reasons),
                    "",
                ),
            )
    return {"ok": True}


@app.get("/api/review")
def review(owner=Depends(session)):
    with transaction() as db:
        plan = plan_for(db, owner)
        items = [
            review_item(r)
            for r in db.execute(
                "SELECT * FROM lines WHERE owner=? ORDER BY position", (owner,)
            )
        ]
    for item in items:
        item["default_spoken"] = assistant.default_wording(item)
    return dict(
        plan=dict(plan) if plan else None,
        items=items,
        live_enabled=bool(env_key("GEMINI_API_KEY")),
        voice_enabled=sarvam.enabled(),
    )


@app.post("/api/demo")
def load_demo(data: Start, owner=Depends(session)):
    """The built-in fictional prescription: the whole app works with no keys and no photo."""
    return replace_plan(owner, data.previous_id, demo.demo_medicines(), demo.demo_image_jpeg())


@app.get("/api/source")
def source(owner=Depends(session)):
    with transaction() as db:
        row = db.execute(
            "SELECT image FROM plans WHERE owner=?", (owner,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "No prescription loaded.")
    return Response(row["image"], media_type="image/jpeg")


@app.post("/api/upload")
def upload(
    file: UploadFile = File(...),
    consent: bool = Form(False),
    previous_id: str | None = Form(None),
    owner=Depends(session),
):
    if not env_key("GEMINI_API_KEY"):
        raise HTTPException(
            503,
            "Gemini key not set. Photo upload needs GEMINI_API_KEY in the .env file; the demo prescription works without it.",
        )
    if not consent:
        raise HTTPException(
            422, "Confirm permission to send this de-identified image to Google."
        )
    payload = file.file.read(5 * 1024 * 1024 + 1)
    if len(payload) > 5 * 1024 * 1024:
        raise HTTPException(413, "Choose an image under 5 MB.")
    try:
        with Image.open(io.BytesIO(payload)) as img:
            if (
                img.format not in ("PNG", "JPEG", "WEBP")
                or img.width * img.height > 15_000_000
            ):
                raise ValueError()
            image = ImageOps.exif_transpose(img).convert("RGB")
            image.thumbnail((2500, 2500))
            cleaned = io.BytesIO()
            image.save(cleaned, format="JPEG", quality=90)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "Use a JPG, PNG or WebP image under 15 megapixels.")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "photo.jpg"
        path.write_bytes(cleaned.getvalue())
        try:
            result = extract_image(path)
        except Exception:
            raise HTTPException(
                502, "Gemini could not read this image. Your current plan is preserved."
            )
    return replace_plan(owner, previous_id, result.medicines, cleaned.getvalue())


def line_for(db, owner, item_id, version):
    row = db.execute(
        "SELECT * FROM lines WHERE owner=? AND id=?", (owner, item_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Entry unavailable.")
    if row["version"] != version:
        raise HTTPException(409, "This entry changed. Reload the latest plan.")
    return row


def editable(row):
    if row["taken_at"]:
        raise HTTPException(
            409, "A response has already been recorded for this occurrence."
        )


class Preview(Edit):
    spoken: str = Field(default="", max_length=500)
    language: Language = "auto"


def render_speech(spoken, language="auto"):
    try:
        return audio_for(spoken, language)
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(
            503, "Audio could not be prepared. This entry is still a draft."
        )


def wording(row, typed, language="auto"):
    """The caregiver's own words, or the stored prescription text and clarification,
    put into the chosen language (English when no language is chosen)."""
    typed = typed.strip()
    if typed:
        return typed
    line = dict(evidence=json.loads(row["evidence"]), clarification=row["clarification"])
    text = assistant.default_wording(line)
    if not text or language in ("auto", "en"):
        return text
    translated, ok = localize(text, language, assistant.protected_names([line]))
    if not ok:
        raise HTTPException(
            503, "Could not put this into the chosen language right now. Type the words or choose English."
        )
    return translated


def blocked(row):
    """Flagged by the review rules and nobody has clarified it yet."""
    return bool(json.loads(row["reasons"])) and not row["clarification"]


@app.post("/api/preview/{item_id}")
def preview_audio(item_id: str, data: Preview, owner=Depends(session)):
    with transaction() as db:
        row = line_for(db, owner, item_id, data.version)
        if row["status"] != "draft" or blocked(row):
            raise HTTPException(409, "Only a clear draft can be previewed.")
    spoken = wording(row, data.spoken, data.language)  # may call the translator: not inside the transaction
    if not spoken:
        raise HTTPException(422, "Nothing is written to speak yet. Type the words or add the clarification.")
    return Response(render_speech(spoken, data.language), media_type="audio/wav")


@app.post("/api/lines/{item_id}/approve")
def approve(item_id: str, data: Approval, owner=Depends(session)):
    with transaction() as db:
        row = line_for(db, owner, item_id, data.version)
        editable(row)
        if row["status"] != "draft" or blocked(row):
            raise HTTPException(
                409,
                "Only a clear draft can be confirmed. Add the doctor's or pharmacist's clarification first.",
            )
        evidence = json.loads(row["evidence"])
    if not data.checked:
        raise HTTPException(422, "Check the prescription and tick the confirmation.")
    spoken = wording(row, data.spoken, data.language)
    if not spoken:
        raise HTTPException(
            422, "Nothing is written to speak yet. Type the words or add the clarification."
        )
    ConfirmedMedicine(  # a clarified entry may lack a printed name or strength; the note covers it
        approved_name=evidence["raw_name"] or "(see clarification)",
        approved_strength=evidence["raw_strength"] or "(see clarification)",
        approved_instructions=spoken,
        instructions_language=language_code(spoken, data.language),
        approved_by_caregiver=True,
    )
    audio = render_speech(spoken, data.language)
    with transaction(True) as db:
        line_for(db, owner, item_id, data.version)
        db.execute(
            """UPDATE lines SET status='approved', spoken=?, scheduled=?, audio=?,
                      version=version+1 WHERE id=?""",
            (
                spoken,
                data.scheduled.astimezone(timezone.utc).isoformat(),
                audio,
                item_id,
            ),
        )
    return {"ok": True}


class Clarification(Edit):
    text: str = Field(min_length=1, max_length=500)
    source: Source
    confirmed: bool


@app.post("/api/lines/{item_id}/clarify")
def clarify(item_id: str, data: Clarification, owner=Depends(session)):
    """A person records what the doctor/pharmacist said about a flagged entry.

    The app never interprets shorthand itself: the words, who said them and when are
    stored as given, and the entry returns to draft for the normal caregiver approval.
    """
    if not data.confirmed:
        raise HTTPException(
            422, "Listen to the clarification and confirm it is exactly what was said."
        )
    with transaction(True) as db:
        row = line_for(db, owner, item_id, data.version)
        editable(row)
        needs = (
            row["status"] == "held"
            or json.loads(row["reasons"])
            or row["clarification"]  # already clarified: allow correcting it
        )
        if row["status"] not in ("draft", "held") or not needs:
            raise HTTPException(409, "This entry does not need a clarification.")
        db.execute(
            """UPDATE lines SET clarification=?, clarified_by=?, clarified_at=?, status='draft',
                      audio=NULL, snooze_until=NULL, version=version+1 WHERE id=?""",
            (
                data.text.strip(),
                data.source,
                utc_now().isoformat(),
                item_id,
            ),
        )
    return {"ok": True}


@app.post("/api/lines/{item_id}/{operation}")
def change(
    item_id: str, operation: Literal["hold", "edit"], data: Edit, owner=Depends(session)
):
    with transaction(True) as db:
        row = line_for(db, owner, item_id, data.version)
        editable(row)
        status = "held" if operation == "hold" else "draft"
        db.execute(
            "UPDATE lines SET status=?, audio=NULL, snooze_until=NULL, version=version+1 WHERE id=?",
            (status, item_id),
        )
    return {"ok": True}


@app.get("/api/patient")
def patient(owner=Depends(session)):
    with transaction() as db:
        plan = plan_for(db, owner)
        items = db.execute(
            """SELECT id,version,spoken,scheduled,snooze_until,taken_at FROM lines
                              WHERE owner=? AND status='approved' ORDER BY scheduled,position""",
            (owner,),
        ).fetchall()
    return dict(items=[dict(r) for r in items])


@app.get("/api/audio/{item_id}/{version}")
def audio(item_id: str, version: int, owner=Depends(session)):
    with transaction() as db:
        row = line_for(db, owner, item_id, version)
        if row["status"] != "approved" or not row["audio"]:
            raise HTTPException(404, "No approved audio for this entry.")
    return Response(row["audio"], media_type="audio/wav")


@app.post("/api/response/{item_id}")
def respond(item_id: str, data: Respond, owner=Depends(session)):
    now = utc_now()
    with transaction(True) as db:
        row = line_for(db, owner, item_id, data.version)
        if row["status"] != "approved":
            raise HTTPException(409, "This entry is no longer approved.")
        if row["taken_at"]:
            if data.action == "taken":
                return {"ok": True}
            raise HTTPException(409, "Already marked taken.")
        if now < datetime.fromisoformat(row["snooze_until"] or row["scheduled"]):
            raise HTTPException(409, "This occurrence is not due yet.")
        if data.action == "taken":
            db.execute(
                "UPDATE lines SET taken_at=?,snooze_until=NULL,version=version+1 WHERE id=?",
                (now.isoformat(), item_id),
            )
        else:
            db.execute(
                "UPDATE lines SET snooze_until=?,version=version+1 WHERE id=?",
                ((now + timedelta(minutes=10)).isoformat(), item_id),
            )
    return {"ok": True}
