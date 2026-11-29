"""Thin, optional live Gemini image extraction wrapper. Requires GEMINI_API_KEY."""

import os
from pathlib import Path

from ..keys import key as env_key
from .prompts import EXTRACTION_PROMPT
from .schemas import PrescriptionExtraction


def extract_image(path: str | Path, model: str | None = None) -> PrescriptionExtraction:
    """One structured transcription call. No medical validation implied."""
    from google import genai
    from google.genai import types

    path = Path(path)
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(path.suffix.lower())
    if mime is None:
        raise ValueError("Supported: jpg/jpeg/png/webp")
    if not env_key("GEMINI_API_KEY"):
        raise RuntimeError("Set GEMINI_API_KEY for live extraction")
    with genai.Client(
        api_key=env_key("GEMINI_API_KEY"),
        http_options=types.HttpOptions(timeout=45000),
    ) as client:
        response = client.models.generate_content(
            model=model or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
            contents=[
                types.Part.from_bytes(data=path.read_bytes(), mime_type=mime),
                EXTRACTION_PROMPT,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=PrescriptionExtraction,
                temperature=0,
            ),
        )
    if response.parsed is not None:
        if isinstance(response.parsed, PrescriptionExtraction):
            return response.parsed
        return PrescriptionExtraction.model_validate(response.parsed)
    if response.text:
        return PrescriptionExtraction.model_validate_json(response.text)
    raise RuntimeError("No structured extraction returned")
