"""Pydantic extraction contract: OCR evidence, never medical interpretation."""
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

# A field that is simply absent from the prescription is null and NOT listed in
# unclear_fields. A field that is present but cannot be read reliably is listed.
UnclearField = Literal[
    "name", "strength", "dose", "schedule", "food", "duration", "route", "instructions"
]


class Legibility(str, Enum):
    clear = "clear"
    uncertain = "uncertain"
    unreadable = "unreadable"


class CropBox(BaseModel):
    """Gemini visual bounding box [ymin,xmin,ymax,xmax], normalized 0..1000."""
    ymin: int = Field(ge=0, le=1000)
    xmin: int = Field(ge=0, le=1000)
    ymax: int = Field(ge=0, le=1000)
    xmax: int = Field(ge=0, le=1000)

    @model_validator(mode="after")
    def validate_order(self):
        if self.ymax <= self.ymin or self.xmax <= self.xmin:
            raise ValueError("Invalid bounding box")
        return self


class ExtractedMedicine(BaseModel):
    raw_line: str = Field(description="Verbatim full visible medicine line, as best as legible")
    raw_name: str | None = Field(description="Visible name exactly as printed; null if not readable")
    raw_strength: str | None = Field(description="Strength as printed, e.g. 650 mg; do not infer")
    raw_dose: str | None = Field(description="Dose text as written, e.g. '1 tab' or '5 mL'")
    raw_schedule: str | None = Field(description="Frequency/timing codes verbatim; never expand")
    raw_food: str | None = Field(description="Food directions verbatim; never infer")
    raw_duration: str | None = Field(description="Duration verbatim; never infer")
    raw_route: str | None = Field(description="Route text verbatim; null if missing")
    raw_instructions: str | None = Field(
        default=None,
        description="Any other written directions verbatim, in the original script; null if none",
    )
    box: CropBox | None = Field(description="Approximate medicine line coordinates, or null")
    legibility: Legibility
    unclear_fields: list[UnclearField] = Field(
        description="Fields that ARE written but cannot be read reliably, or conflict. Never list absent fields."
    )


class PrescriptionExtraction(BaseModel):
    medicines: list[ExtractedMedicine]
    extraction_notes: list[str] = Field(default_factory=list)


class ReviewDecision(str, Enum):
    needs_caregiver = "needs_caregiver"
    needs_pharmacist_or_prescriber = "needs_pharmacist_or_prescriber"
    ready_for_caregiver_review = "ready_for_caregiver_review"


class ReviewResult(BaseModel):
    decision: ReviewDecision
    reasons: list[str]


class ConfirmedMedicine(BaseModel):
    """A separately reviewed entry. Not derived from extraction merely by fuzzy matching."""
    approved_name: str
    approved_strength: str
    approved_instructions: str = Field(description="Exact patient-language directions, reviewed by caregiver")
    instructions_language: str = Field(description="BCP-47 language of approved_instructions")
    approved_by_caregiver: bool
    outstanding_clinical_questions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def safe_to_speak(self):
        if not self.approved_by_caregiver:
            raise ValueError("Caregiver must confirm first")
        if self.outstanding_clinical_questions:
            raise ValueError("Unresolved clinical questions must be clarified before patient audio")
        if not all([self.approved_name.strip(), self.approved_strength.strip(), self.approved_instructions.strip()]):
            raise ValueError("Name, strength and instructions are required")
        return self
