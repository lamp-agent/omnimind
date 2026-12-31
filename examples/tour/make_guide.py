"""Rebuild the two-page TIDE visitor guide with python examples/tour/make_guide.py."""

from io import BytesIO
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

DESTINATION = Path(__file__).resolve().parents[2] / "src/omnimind/_tour/assets/guide.pdf"
INK, RED, GOLD, PAPER = map(HexColor, ("#073E42", "#DA603E", "#F1AE48", "#F5EFDD"))
SIZE = 960, 600


def label(c, x, y, text, size, color=INK, *, bold=False, right=False):
    c.setFillColor(color)
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    (c.drawRightString if right else c.drawString)(x, y, text)


def stroke(c, color, width, *points):
    c.setStrokeColor(color)
    c.setLineWidth(width)
    path = c.beginPath()
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)
    c.drawPath(path)


def signal(c, x, y, color, scale=1):
    c.setLineCap(1)
    for n, height in enumerate((4, 9, 16, 7, 12, 5)):
        mid = x + n * 7 * scale
        stroke(c, color, 4 * scale, (mid, y - height * scale), (mid, y + height * scale))
    c.setLineCap(0)


def header(c, page, title, paper, ink):
    c.setFillColor(paper)
    c.rect(0, 0, *SIZE, fill=1, stroke=0)
    signal(c, 49, 552, RED if page == 1 else GOLD)
    label(c, 100, 541, "TIDE", 31, ink, bold=True)
    stroke(c, ink, 1, (197, 538), (197, 565))
    label(c, 218, 547, "SOUND EXHIBITION", 15, ink, bold=True)
    label(c, 823, 547, title, 14, ink, bold=True, right=True)
    label(c, 914, 547, f"0{page} / 02", 14, ink, right=True)
    stroke(c, ink, 1.1, (46, 508), (914, 508))


def floor_plan(c):
    # Solid walls, a single route and an open doorway at the south edge.
    c.setFillColor(INK)
    c.rect(494, 346, 342, 114, fill=1, stroke=0)
    signal(c, 537, 405, GOLD, 1.15)
    label(c, 601, 395, "NORTH HALL", 27, PAPER, bold=True)
    stroke(c, INK, 7, (564, 105), (470, 105), (470, 261), (498, 261), (498, 347))
    stroke(c, INK, 7, (832, 347), (832, 302), (896, 302), (896, 105), (630, 105))
    stroke(c, INK, 7, (501, 260), (554, 260), (554, 187), (470, 187))
    stroke(c, INK, 7, (752, 346), (752, 219), (896, 219))
    stroke(c, INK, 7, (712, 105), (712, 167), (833, 167))
    for x in range(484, 544, 10):
        stroke(c, INK, 1.25, (x, 199), (x, 248))

    # A north arrow outside the plan.
    stroke(c, INK, 2.5, (884, 420), (884, 462))
    stroke(c, INK, 2.5, (874, 448), (884, 462), (894, 448))
    label(c, 861, 399, "NORTH", 13, bold=True)

    c.setLineCap(1)
    stroke(c, RED, 9, (597, 107), (597, 222), (681, 222), (681, 344))
    c.setLineCap(0)
    for x, y in [(597, 175), (681, 292)]:
        stroke(c, RED, 7, (x - 13, y - 14), (x, y), (x + 13, y - 14))
    c.setFillColor(GOLD)
    c.setStrokeColor(INK)
    c.setLineWidth(4)
    for x, y in [(597, 107), (681, 344)]:
        c.circle(x, y, 12, fill=1, stroke=1)
    label(c, 506, 57, "SOUTH ENTRANCE", 19, bold=True)


def directions(c):
    header(c, 1, "FLOOR PLAN", PAPER, INK)
    stroke(c, RED, 5, (47, 452), (86, 452))
    label(c, 101, 446, "NORTH HALL, LEVEL 2", 16, bold=True)
    label(c, 42, 354, "Find TIDE", 75, bold=True)
    label(c, 46, 298, "Start at the south entrance.", 22)
    label(c, 46, 266, "Follow the orange line north.", 22)

    stroke(c, INK, 1, (46, 212), (398, 212))
    c.setFillColor(GOLD)
    c.circle(74, 153, 28, fill=1, stroke=0)
    for y, edge in [(162, 173), (144, 133)]:
        stroke(c, INK, 2, (66, y), (68, edge), (80, edge), (82, y))
    c.roundRect(61, 144, 26, 18, 5, fill=0, stroke=1)
    signal(c, 68, 153, INK, 0.35)
    label(c, 120, 145, "Feel the sound", 27, bold=True)
    label(c, 46, 91, "Borrow a vibrating wristband at the entrance.", 17)
    floor_plan(c)
    c.showPage()


def timetable(c):
    header(c, 2, "VISITING TIMES", INK, PAPER)
    label(c, 42, 397, "WEDNESDAY", 78, PAPER, bold=True)
    label(c, 914, 417, "OPEN", 22, GOLD, bold=True, right=True)
    c.circle(836, 425, 5, fill=1, stroke=0)
    for y, event, time, color in [
        (317, "Last admission", "16:30", GOLD),
        (193, "Harbour Stage", "18:00", PAPER),
    ]:
        stroke(c, PAPER, 1, (46, y + 49), (914, y + 49))
        label(c, 46, y - 25, event, 39, PAPER, bold=True)
        label(c, 914, y - 36, time, 72, color, bold=True, right=True)

    # A continuous wave across the bottom edge.
    for i in range(12):
        path = c.beginPath()
        path.moveTo(-1, 29 + 5 * i)
        path.curveTo(205, 17 * i - 25, 325, 124 - 8 * i, 489, 51)
        path.curveTo(668, 11 * i - 35, 756, 174 - 14 * i, 962, 76 - 4 * i)
        c.setStrokeColor(RED if i < 6 else GOLD)
        c.setLineWidth(2.2)
        c.drawPath(path)
    c.showPage()


def guide() -> bytes:
    stream = BytesIO()
    c = Canvas(stream, pagesize=SIZE, invariant=1, pageCompression=1)
    c.setTitle("TIDE | Visitor guide")
    c.setAuthor("TIDE")
    directions(c)
    timetable(c)
    c.save()
    return stream.getvalue()


if __name__ == "__main__":
    data = guide()
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    try:
        with DESTINATION.open("xb") as output:
            output.write(data)
    except FileExistsError:
        if DESTINATION.read_bytes() != data:
            raise SystemExit(f"Refusing to replace a different file at {DESTINATION}") from None
    print(DESTINATION)
