"""Built-in fictional prescription for the key-free demo. Every name and value is invented.

The image is drawn by scripts/make_demo_image.py from the same table, so the "View source"
crops line up with the rows. The structured data below is what a good photo reading would give.
"""

import io
from pathlib import Path

from PIL import Image

from .medvoice.schemas import CropBox, ExtractedMedicine

IMAGE = Path(__file__).parent / "static" / "demo-prescription.png"
WIDTH, HEIGHT = 1000, 1400
FIRST_ROW, ROW_STEP, ROW_HEIGHT = 470, 130, 80

# (printed line, fields). A row whose strength is unreadable is drawn smudged.
ROWS = [
    ("1.  Tab. Paracetamol 650mg    TDS    x 3 days    after food",
     dict(raw_name="Tab. Paracetamol", raw_strength="650mg", raw_dose="1 tab", raw_schedule="TDS",
          raw_food="after food", raw_duration="x 3 days")),
    ("2.  Tab. Pantoprazole 40mg    OD    before breakfast    x 14 days",
     dict(raw_name="Tab. Pantoprazole", raw_strength="40mg", raw_dose="1 tab", raw_schedule="OD",
          raw_food="before breakfast", raw_duration="x 14 days")),
    ("3.  Tab. Cetirizine 10mg    HS    x 5 days",
     dict(raw_name="Tab. Cetirizine", raw_strength="10mg", raw_dose="1 tab", raw_schedule="HS",
          raw_duration="x 5 days")),
    ("4.  Syp. Demo-Cough 100mg/5ml    2 tsp    BD    after food    x 5 days",
     dict(raw_name="Syp. Demo-Cough", raw_strength="100mg/5ml", raw_dose="2 tsp", raw_schedule="BD",
          raw_food="after food", raw_duration="x 5 days")),
    ("5.  Tab. Calcium-D3 500mg    1-0-1    after food    x 30 days",
     dict(raw_name="Tab. Calcium-D3", raw_strength="500mg", raw_dose="1 tab", raw_schedule="1-0-1",
          raw_food="after food", raw_duration="x 30 days")),
    ("6.  Tab. Metformin (smudged) mg    OD    after dinner",
     dict(raw_name="Tab. Metformin", raw_strength=None, raw_dose="1 tab", raw_schedule="OD",
          raw_food="after dinner", legibility="uncertain", unclear_fields=["strength"])),
]


def row_top(index: int) -> int:
    return FIRST_ROW + index * ROW_STEP


def box(index: int) -> CropBox:
    top = row_top(index) - 20
    return CropBox(
        ymin=round(top / HEIGHT * 1000), ymax=round((top + ROW_HEIGHT + 30) / HEIGHT * 1000),
        xmin=30, xmax=970,
    )


def demo_medicines() -> list[ExtractedMedicine]:
    blank = dict(raw_food=None, raw_duration=None, raw_route=None, raw_instructions=None,
                 legibility="clear", unclear_fields=[])
    return [
        ExtractedMedicine(**(blank | fields | dict(raw_line=" ".join(line.split()), box=box(i))))
        for i, (line, fields) in enumerate(ROWS)
    ]


def demo_image_jpeg() -> bytes:
    """The stored source image is always a JPEG, like a real upload."""
    out = io.BytesIO()
    Image.open(IMAGE).convert("RGB").save(out, format="JPEG", quality=90)
    return out.getvalue()
