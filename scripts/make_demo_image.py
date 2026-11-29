"""Developer tool: draw app/static/demo-prescription.png from app/demo.py (all fictional).

    PYTHONPATH=. python scripts/make_demo_image.py
"""

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import demo

INK, PAPER, RULE = (24, 36, 74), (253, 252, 247), (150, 160, 190)


def font(size):
    return ImageFont.load_default(size=size)


image = Image.new("RGB", (demo.WIDTH, demo.HEIGHT), PAPER)
draw = ImageDraw.Draw(image)
draw.text((40, 50), "DEMO CLINIC", font=font(64), fill=INK)
draw.text((44, 128), "Fictional prescription, for demonstration only", font=font(26), fill=(90, 100, 130))
draw.text((44, 178), "Dr. A. Sample, MBBS    Reg. No. 000000 (not real)", font=font(28), fill=INK)
draw.line((30, 235, 970, 235), fill=RULE, width=3)
draw.text((44, 265), "Patient: Demo Patient      Age/Sex: 34 / F      Date: 28-11-2026", font=font(30), fill=INK)
draw.text((44, 330), "Diagnosis: viral fever with cough (invented)", font=font(28), fill=INK)
draw.text((44, 395), "Rx", font=font(56), fill=INK)
for index, (line, fields) in enumerate(demo.ROWS):
    y = demo.row_top(index)
    if fields.get("raw_strength") is None:  # an unreadable strength: print the name, smudge the rest
        head, tail = line.split("(smudged)")
        draw.text((44, y), head, font=font(30), fill=INK)
        left = 44 + int(draw.textlength(head, font=font(30)))
        smudge = Image.new("RGBA", image.size, (0, 0, 0, 0))
        ImageDraw.Draw(smudge).ellipse((left, y - 6, left + 150, y + 44), fill=(60, 70, 110, 190))
        image.paste(smudge.filter(ImageFilter.GaussianBlur(9)), (0, 0), smudge.filter(ImageFilter.GaussianBlur(9)))
        draw = ImageDraw.Draw(image)
        draw.text((left + 150, y), tail, font=font(30), fill=INK)
    else:
        draw.text((44, y), line, font=font(30), fill=INK)
    draw.line((44, y + 58, 960, y + 58), fill=(215, 220, 235), width=1)
draw.text((44, 1290), "Review after 5 days.            Dr. A. Sample", font=font(28), fill=INK)
image.save(demo.IMAGE, optimize=True)
print("wrote", demo.IMAGE, image.size)
