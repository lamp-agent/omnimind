"""Draw the original TIDE poster. Run from a checkout with the dev extras."""

import math
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

DEST = Path(__file__).resolve().parents[2] / "src/omnimind/_tour/assets/poster.png"
INK, RED, GOLD, PAPER, FOAM = map(HexColor, ("#073E42", "#DA603E", "#F1AE48", "#F5EFDD", "#69BFB0"))


def draw():
    page = BytesIO()
    art = Canvas(page, pagesize=(600, 800), invariant=1)
    art.setFillColor(INK)
    art.rect(0, 0, 600, 800, fill=1, stroke=0)
    art.setStrokeColor(GOLD)
    art.setLineCap(1)
    art.setLineWidth(4)
    for i, half in enumerate([4, 9, 16, 7, 12, 5]):
        art.line(36 + 7 * i, 750 - half, 36 + 7 * i, 750 + half)
    art.setFillColor(PAPER)
    art.setFont("Helvetica-Bold", 15)
    art.drawString(92, 745, "S O U N D   E X H I B I T I O N")
    art.drawRightString(565, 745, "02")
    art.setFont("Helvetica-Bold", 236)
    art.drawString(21, 533, "TIDE")
    art.setFillColor(RED)
    art.circle(380, 328, 171, stroke=0, fill=1)
    art.setFillColor(GOLD)
    art.circle(380, 328, 115, stroke=0, fill=1)

    # Vary the phase as the ripples fan out. Each crest occludes the previous one.
    for n in range(27):
        points = []
        for x in range(-1, 603, 3):
            phase = 2 * math.pi * x / 600
            y = 343 - 10.7 * n + 35 * math.sin(phase + 0.12 * n)
            y += 18 * math.sin(1.8 * phase - 0.09 * n)
            points.append((x, y))
        edge = art.beginPath()
        edge.moveTo(-1, 0)
        for x, y in points:
            edge.lineTo(x, y)
        edge.lineTo(602, 0)
        art.setFillColor(INK)
        art.setStrokeColor(PAPER if n < 4 else FOAM)
        art.setLineWidth(2.9 if n < 4 else 1.1)
        art.drawPath(edge, stroke=1, fill=1)
    art.setFillColor(PAPER)
    art.rect(0, 0, 600, 92, stroke=0, fill=1)
    art.setFillColor(INK)
    art.setFont("Helvetica-Bold", 20)
    art.drawString(35, 39, "NORTH HALL    /    LEVEL 2")
    art.drawRightString(565, 39, "WEDNESDAY")
    art.showPage()
    art.save()
    out = BytesIO()
    with pdfium.PdfDocument(page.getvalue()) as doc:
        doc[0].render(scale=1.6).to_pil().save(out, format="PNG", optimize=True)
    return out.getvalue()


if __name__ == "__main__":
    data = draw()
    DEST.parent.mkdir(parents=True, exist_ok=True)
    if DEST.exists() and DEST.read_bytes() == data:
        print("Poster matches.")
    else:
        with DEST.open("xb") as stream:
            stream.write(data)
