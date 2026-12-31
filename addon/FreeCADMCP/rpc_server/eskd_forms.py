"""Versioned training templates. Coordinates in paper mm, origin at top left."""

from __future__ import annotations
from html import escape
from .sheet_layout import SheetError

VERSION = "ESKD-0.1"


class Paper:
    def __init__(self, spec: bool = False):
        self.width = 210 if spec else 420
        self.elements = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}mm" height="297mm" viewBox="0 0 {self.width} 297">'
        ]
        self.rect("frame", 20, 5, self.width - 25, 287)
        self.spec = spec

    def rect(self, key: str, x: float, y: float, w: float, h: float) -> None:
        self.elements.append(
            f'<rect id="{key}" x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="black" stroke-width="0.7"/>'
        )

    def line(self, x: float, y: float, u: float, v: float, w: float = 0.32) -> None:
        self.elements.append(
            f'<line x1="{x}" y1="{y}" x2="{u}" y2="{v}" stroke="black" stroke-width="{w}"/>'
        )

    def label(
        self,
        key: str,
        x: float,
        y: float,
        s: object,
        size: float = 4,
        limit: float = 160,
    ) -> None:
        # Leave space for wide glyphs even when FreeCAD substitutes the font.
        width = size * sum(
            0.45
            if char in " .,:/()"
            else 0.68
            if char in "0123456789-"
            else 0.76
            if char.islower() and char not in "щшжюфыъмw"
            else 1.15
            for char in str(s)
        )
        if width > limit or x < 20 or y > 291 or x + width > self.width - 5:
            raise SheetError("NO_SPACE", f"Shorten {key} to fit the field.")
        self.elements.append(
            f'<text id="{key}" x="{x}" y="{y}" font-family="DejaVu Sans" font-size="{size}" fill="black">{escape(str(s))}</text>'
        )

    def finish(self, d: dict) -> str:
        m = d["metadata"]
        assembly = d["profile"] == "A3"
        x = self.width - 190
        h = 40 if self.spec else 55
        y = 292 - h
        self.rect("title", x, y, 185, h)
        self.line(x + 65, y, x + 65, 292, 0.7)
        self.line(x + 65, y + 15, x + 185, y + 15, 0.7)
        self.line(x + 135, y + 15, x + 135, 292, 0.7)
        for i, k in enumerate(
            (
                ["Разраб.", "Пров.", "", "Н. контр.", "Утв."]
                if self.spec
                else ["Разраб.", "Пров.", "Т. контр.", "", "Н. контр.", "Утв."]
            )
        ):
            self.line(
                x,
                262 + i * 5 if not self.spec else 267 + i * 5,
                x + 65,
                262 + i * 5 if not self.spec else 267 + i * 5,
            )
            if k:
                self.label(
                    "role" + str(i),
                    x + 1,
                    265.7 + i * 5 if not self.spec else 270.7 + i * 5,
                    k,
                    2.7,
                )
        for t in (17, 40, 55):
            self.line(x + t, 267 if self.spec else 262, x + t, 292)
        self.label(
            "designation",
            x + 69,
            y + 10,
            m["designation"] + (" СБ" if assembly and not self.spec else ""),
            6,
            112,
        )
        self.label("name", x + 68, y + 25, m["name"], 4, 63)
        if self.spec:
            self.label("type", x + 68, y + 33, "Спецификация", 3.5)
        else:
            self.line(x + 65, 277, x + 135, 277)
            self.line(x + 135, 267, x + 185, 267)
            self.label("scale-label", x + 162, 257, "Масштаб", 3)
            self.line(x + 160, 252, x + 160, 267)
            self.label("scale", x + 165, 264, m["scale"], 4.5)
            if assembly:
                self.label("type", x + 68, y + 33, "Сборочный чертеж", 3.6)
            else:
                self.label("material", x + 68, 286, m["material"], 3.3, 64)
        self.line(x + 135, 275, x + 185, 275)
        self.line(x + 159, 267, x + 159, 275)
        self.label("sheet", x + 136, 272.6, "Лист " + str(m["sheet"]), 3.2)
        self.label("sheets", x + 160, 272.6, "Листов " + str(m["sheets"]), 3.2)
        self.label("draft", x + 137, 282, "ПРОЕКТ", 3.4)
        self.label("version", x + 137, 289, VERSION + " / " + d["revision"], 2.9, 46)
        return "\n".join(self.elements + ["</svg>"])

    def dimension(
        self, key: str, x: float, y: float, end: float, s: str, vertical: bool = False
    ) -> None:
        start = y if vertical else x
        for a, b in [(start, 1), (end, -1)]:
            for t in (-0.7, 0.7):
                if vertical:
                    self.line(x, a, x + t, a + 4 * b)
                else:
                    self.line(a, y, a + 4 * b, y + t)
        if vertical:
            self.line(x, y, x, end)
            self.label(key, x + 2, (y + end) / 2 + 1, s)
        else:
            self.line(x, y, end, y)
            self.label(key, (x + end) / 2 - len(s) * 1.1, y - 2, s)


def part(d: dict) -> str:
    p = Paper()
    m = d["metadata"]

    def comma(name: str) -> str:
        return m[name].replace(".", ",")

    # Front and top of the U1 plate, 1:1, aligned on x=205.
    for x in (130, 280):
        p.line(x, 187, x, 209)
    p.dimension("length", 130, 205, 280, "150 ±" + comma("tolerance_mm"))
    for y in (95, 185):
        p.line(282, y, 303, y)
    p.dimension("width", 300, 95, 185, "90", True)
    for y in (49, 61):
        p.line(282, y, 303, y)
    p.dimension("thickness", 300, 49, 61, "12", True)
    for x, y, _ in d["holes_mm"]:
        u, v = 130 + x, 185 - y
        p.line(u - 6, v, u + 6, v, 0.18)
        p.line(u, v - 6, u, v + 6, 0.18)
    p.line(267.828, 107.172, 306, 69)
    p.line(267.828, 107.172, 270, 103)
    p.line(267.828, 107.172, 272, 105)
    p.line(306, 69, 365, 69)
    p.label("diameter", 307, 66, "4 отв. ⌀8 " + m["hole_field"] + " (", 3.8)
    p.label("upper", 329, 64, "+" + comma("upper_mm"), 2.9)
    p.label("bracket", 340, 66, ")", 3.8)
    p.label("fit", 35, 252, "Справочно. Сопряжение ⌀8 " + m["fit"], 4)
    p.line(188, 43, 192, 49, 0.55)
    p.line(192, 49, 200, 34, 0.55)
    p.line(200, 34, 223, 34, 0.55)
    p.label("roughness", 201, 32, "Ra " + comma("ra_um"))
    p.label("notice", 35, 281, "Учебный образец. Не для изготовления.", 3.4)
    return p.finish(d)


def assembly_sheet(d: dict) -> str:
    p = Paper()
    for r in d["hatches"]:
        w, h = r["width"], r["height"]
        x, y = r["left"], r["top"]
        offset = -h + r["step"] / 2
        while offset < w:
            a, b = max(0, offset), min(w, offset + h)
            if r["reverse"]:
                p.line(
                    x + w - a, y + h - a + offset, x + w - b, y + h - b + offset, 0.18
                )
            else:
                p.line(x + a, y + h - a + offset, x + b, y + h - b + offset, 0.18)
            offset += r["step"]
    for i, c in enumerate(sorted(d["leaders"], key=lambda a: a["x"])):
        x, y = c["x"], c["y"]
        u = [69, 155, 255, 339][i]
        p.line(x, y, u + 16 if x > u else u, 226)
        p.line(u, 226, u + 16, 226)
        p.label("leader" + str(i), u + 6, 223, c["position"], 5.5)
        p.elements.append(f'<circle cx="{x}" cy="{y}" r="0.9" fill="black"/>')
    p.label("section", 32, 19, "Продольное сечение", 4)
    p.label("notice", 35, 281, "Учебный образец. Не для изготовления.", 3.4)
    return p.finish(d)


def specification(d: dict) -> str:
    p = Paper(True)
    cuts = [20, 26, 32, 40, 110, 173, 183, 205]
    for x in cuts[1:-1]:
        p.line(x, 5, x, 252, 0.5)
    for y in range(20, 253, 8):
        p.line(20, y, 205, y, 0.5 if y == 20 else 0.22)
    for i, (x, s) in enumerate(
        zip(cuts, ["Ф", "З", "Поз", "Обозначение", "Наименование", "Кол", "Прим."])
    ):
        p.label("col" + str(i), x + 1, 14, s, 2.8 if i in (0, 1, 2, 5) else 3.2)
    for n, y, title in [(1, 34, "Документация"), (2, 66, "Детали")]:
        p.label("group" + str(n), 114, y, title, 3.8)
        p.line(114, y + 1, 114 + len(title) * 2.3, y + 1)
    p.label("drawing-format", 20.4, 50, "A3", 2.5)
    p.label("drawing-id", 42, 50, d["metadata"]["designation"] + " СБ", 3.5, 65)
    p.label("drawing-name", 112, 50, "Сборочный чертеж", 3.5, 59)
    for i, row in enumerate(d["rows"]):
        y = 82 + i * 8
        p.label("format" + str(i), 20.4, y, "БЧ", 2.5)
        for key, x, value, w in [
            ("position", 34, i + 1, 6),
            ("part", 42, row["designation"], 65),
            ("item", 112, row["name"], 59),
            ("quantity", 176, row["quantity"], 6),
            ("revision", 185, "ред. " + row["revision"], 18),
        ]:
            p.label(key + str(i), x, y, value, 3.3, w)
    return p.finish(d)
