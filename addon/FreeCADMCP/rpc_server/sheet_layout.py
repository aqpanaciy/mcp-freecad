"""FC-23. Plan in paper millimetres, origin upper left, landscape format."""

from __future__ import annotations

import math
from html import escape

PAPER = {"A4": (297, 210), "A3": (420, 297)}
DIRECTIONS = {
    "Top": ((0, 0, 1), (1, 0, 0)),
    "Front": ((0, -1, 0), (1, 0, 0)),
    "Right": ((1, 0, 0), (0, 1, 0)),
}
SCALES = (4, 2, 1, 0.5, 0.25, 0.2, 0.1)


class SheetError(ValueError):
    def __init__(self, code: str, message: str, **details: object):
        super().__init__(message)
        self.code = code
        self.details = details


def plan(data: dict, paper: str, main: str, scale: float | None) -> dict:
    if paper not in PAPER or main not in ("Auto", *DIRECTIONS):
        raise ValueError("Invalid format or main view.")
    w, h = PAPER[paper]
    x, y, z = data["size_mm"]
    dims = {"Top": [x, y], "Front": [x, z], "Right": [y, z]}
    if main == "Auto":
        main = (
            "Front"
            if data["profile"] == "A3"
            else max(dims, key=lambda k: math.prod(dims[k]))
        )
    other = "Top" if main != "Top" else "Front"
    if data["profile"] == "P5":
        if main == "Right":
            raise ValueError("P5 needs Top or Front for the XZ cut.")
        other = "Front" if main == "Top" else "Top"
    if scale is not None and (type(scale) not in (int, float) or scale not in SCALES):
        raise ValueError("Use scale 4, 2, 1, 0.5, 0.25, 0.2 or 0.1.")
    width = w - 106
    height = h - 68
    a, b = dims[main], dims[other]
    bound = min(
        (width - 35) / max(a[0], b[0]),
        (height - 33 if data["profile"] == "P3" else height - 16) / (a[1] + b[1]),
    )
    ratio = next(
        (v for v in SCALES if v <= bound and (scale is None or v == scale)), None
    )
    if ratio is None:
        raise SheetError(
            "NO_SPACE", "Reduce scale or select a larger sheet.", max_scale=bound
        )
    if data["profile"] == "A3" and ratio < 1:
        raise SheetError("NO_SPACE", "Increase scale for assembly leaders.")
    views = []
    gap = (height - (a[1] + b[1]) * ratio) / 3
    cursor = 17 + gap
    for name in (main, other):
        dx, dy = [q * ratio for q in dims[name]]
        cx, cy = 12 + width / 2, cursor + dy / 2
        views.append(dict(name=name, x=cx, y=cy, width=dx, height=dy))
        cursor += dy + gap
    return dict(
        paper=paper,
        width=w,
        height=h,
        scale=ratio,
        main=main,
        views=views,
        printable=[8, 8, w - 8, h - 8],
        title=[8, h - 31, w - 8, h - 8],
    )


def overlaps(a: list, b: list) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def render(data: dict) -> tuple[str, list]:
    layout = data["layout"]
    w, h = layout["width"], layout["height"]
    scale = layout["scale"]
    panel = w - 88
    ink = "#172c40"
    blue = "#146576"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">',
        f'<rect x="8" y="8" width="{w - 16}" height="{h - 16}" fill="none" stroke="{ink}" stroke-width="0.5"/>',
    ]
    zones = []

    def zone(name: str, rect: list, title: bool = False) -> None:
        x0, y0, x1, y1 = rect
        if not (
            9 <= x0 < x1 <= w - 9
            and (h - 31 if title else 9) <= y0 < y1 <= (h - 9 if title else h - 31)
        ):
            raise SheetError(
                "NO_SPACE", f"{name} outside drawing field. Use a larger sheet."
            )
        for item in zones:
            if overlaps(item["rect"], rect):
                raise SheetError(
                    "NO_SPACE",
                    f"{name} overlaps {item['name']}. Change scale or sheet.",
                )
        zones.append(dict(name=name, rect=rect))

    def text(
        x: float, y: float, s: str, size: float = 3.5, title: bool = False
    ) -> None:
        zone(s, [x, y - size * 1.1, x + len(s) * size * 0.78, y + size * 0.35], title)
        parts.append(
            f'<text x="{x}" y="{y}" font-family="DejaVu Sans" font-size="{size}" fill="{ink}">{escape(s)}</text>'
        )

    def line(x: float, y: float, u: float, v: float, weight: float = 0.28) -> None:
        parts.append(
            f'<line x1="{x}" y1="{y}" x2="{u}" y2="{v}" stroke="{blue}" stroke-width="{weight}"/>'
        )

    line(8, h - 31, w - 8, h - 31, 0.5)
    line(panel, 8, panel, h - 8, 0.5)
    text(14, h - 19, data["profile"] + "   /   " + data["revision"], 5, True)
    text(14, h - 12, "SOURCE   " + data["source_sha256"][:16], 3, True)
    text(
        panel + 5,
        h - 20,
        layout["paper"]
        + "   SCALE   "
        + (f"{scale:g}:1" if scale >= 1 else f"1:{1 / scale:g}"),
        4,
        True,
    )
    text(panel + 5, h - 12, "mm    /    1 of 1", 3, True)
    text(13, 15, "MAIN   " + layout["main"].upper(), 3)
    for view in layout["views"]:
        x, y = view["x"], view["y"]
        dx, dy = view["width"] / 2, view["height"] / 2
        section = view["name"] == "Front" and "section" in data
        zone(view["name"], [x - dx, y - dy, x + dx, y + dy])
        text(13, y + 1, "A-A" if section else view["name"].upper(), 2.6)
        if data["profile"] == "P3" and view["name"] == "Top":
            marks = []
            for j, (hx, hy, d) in enumerate(data["holes_mm"], 1):
                u = x - dx + hx * scale
                v = y + dy - hy * scale
                r = d * scale / 2
                area = [
                    u - r - (1 if u < x else 7),
                    v - max(6, r + 1),
                    u + r + (7 if u < x else 1),
                    v + r + 1,
                ]
                if (
                    area[0] < x - dx
                    or area[2] > x + dx
                    or area[1] < y - dy
                    or area[3] > y + dy
                    or any(overlaps(area, q) for q in marks)
                ):
                    raise SheetError(
                        "NO_SPACE", "Increase scale or sheet for hole labels."
                    )
                marks.append(area)
                line(u - r - 1, v, u + r + 1, v, 0.15)
                line(u, v - r - 1, u, v + r + 1, 0.15)
                pos = u + r + 1.5 if u < x else u - r - 6
                parts.append(
                    f'<text x="{pos}" y="{v - 1.8}" font-size="3" fill="{blue}">H{j}</text>'
                )
            # Extension lines and the overall dimensions share the measured table.
            top = y - dy
            end = y + dy
            left = x - dx
            right = x + dx
            for u in (left, right):
                line(u, end + 1, u, end + 7)
                line(u - 1, end + 6, u + 1, end + 4)
            line(left, end + 5, right, end + 5)
            text(x - 4, end + 9, f"{data['size_mm'][0]:g}", 2.8)
            for v in (top, end):
                line(right + 1, v, right + 7, v)
                line(right + 4, v + 1, right + 6, v - 1)
            line(right + 5, top, right + 5, end)
            text(right + 6, y + 1, f"{data['size_mm'][1]:g}", 2.8)
        if section:
            for a, b in data["section"]["material_mm"]:
                left, right = x + a * scale, x + b * scale
                # Clip the 45 degree hatch to each measured material interval.
                p = left - 2 * dy
                while p < right:
                    lo, hi = max(left, p), min(right, p + 2 * dy)
                    if hi > lo:
                        line(lo, y + dy - (lo - p), hi, y + dy - (hi - p), 0.2)
                    p += 2.4
        if view["name"] == "Top" and "section" in data:
            for side in (-1, 1):
                u = x + side * (dx + 4)
                line(u, y + 4, u, y - 4, 0.45)
                line(u, y - 4, u - 1, y - 2)
                line(u, y - 4, u + 1, y - 2)
                text(u - 1, y - 6, "A", 3)
            for i in range(math.ceil((2 * dx + 8) / 8)):
                q = x - dx - 4 + i * 8
                line(q, y, min(q + 5, x + dx + 4), y, 0.18)
    text(panel + 5, 20, "PARTS LIST" if data["bom"] else "DIMENSIONS   /   mm", 4)
    line(panel, 25, w - 8, 25)
    for i, (label, value) in enumerate(data["dimensions_mm"].items()):
        v = 34 + 9 * i
        text(panel + 5, v, label, 3.2)
        text(panel + 49, v, f"{value:g}", 3.4)
    for i, item in enumerate(data["bom"]):
        v = 35 + i * 20
        text(panel + 5, v, f"{i + 1}   {item['sku']}", 3.5)
        text(panel + 10, v + 7, f"REV {item['revision']}     QTY {item['quantity']}", 3)
        line(panel + 5, v + 11, w - 13, v + 11, 0.15)
    for i, callout in enumerate(data["callouts"]):
        v = layout["views"][-1]
        u = v["x"] + (i - 1.5) * 18
        y = h - 41
        zone("balloon" + str(i + 1), [u - 4, y - 4, u + 4, y + 4])
        x0, y0 = callout["anchor_mm"]
        line(x0, y0, u, y - 4)
        parts.append(
            f'<circle cx="{x0}" cy="{y0}" r=".65" fill="{ink}"/><circle cx="{u}" cy="{y}" r="4" fill="white" stroke="{blue}" stroke-width=".35"/><text x="{u - 1.2}" y="{y + 1.4}" font-size="4" fill="{ink}">{callout["position"]}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts), zones
