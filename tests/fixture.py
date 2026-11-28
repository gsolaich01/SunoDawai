"""Fictional test data. Each line matches tests/fixtures/prescription.png (not shipped in the app)."""

import io
import os
from pathlib import Path
from unittest.mock import patch

from app.medvoice.schemas import ExtractedMedicine, PrescriptionExtraction

IMAGE = Path(__file__).parent / "fixtures" / "prescription.png"

SAMPLE_HINDI = "नमूना ए, दस मिलीग्राम। आज सुबह आठ बजे नाश्ते के बाद एक गोली लें।"


def sample_lines():
    shared = dict(raw_route=None, raw_duration="Today only", unclear_fields=[])
    return [
        ExtractedMedicine(
            **shared,
            raw_line="Sample A · 10 mg. One tablet after breakfast at 08:00 today.",
            raw_name="Sample A",
            raw_strength="10 mg",
            raw_dose="One tablet",
            raw_schedule="08:00 today",
            raw_food="after breakfast",
            legibility="clear",
            box=dict(ymin=365, xmin=58, ymax=538, xmax=946),
        ),
        ExtractedMedicine(
            raw_line="Sample B · [?] mg. Directions: [?]",
            raw_name="Sample B",
            raw_strength=None,
            raw_dose=None,
            raw_schedule=None,
            raw_food=None,
            raw_route=None,
            raw_duration=None,
            legibility="uncertain",
            unclear_fields=["strength", "schedule"],
            box=dict(ymin=575, xmin=58, ymax=744, xmax=946),
        ),
    ]


def upload_sample(client, previous_id=None):
    """Upload the fixture image through the real endpoint, with Gemini extraction mocked."""
    data = {"consent": True}
    if previous_id:
        data["previous_id"] = previous_id
    with (
        patch.dict(os.environ, GEMINI_API_KEY="test"),
        patch(
            "app.main.extract_image",
            return_value=PrescriptionExtraction(medicines=sample_lines()),
        ),
    ):
        return client.post(
            "/api/upload",
            data=data,
            files={"file": ("rx.png", io.BytesIO(IMAGE.read_bytes()), "image/png")},
        )
