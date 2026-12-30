"""Local catalog recipes. All geometry uses millimetres and a positive Z axis."""

from __future__ import annotations

import math
import re
from typing import Any

FAMILIES = {
    "bolt": "fastener",
    "nut": "fastener",
    "washer": "fastener",
    "bearing": "bearing",
    "square_tube": "profile",
}
FIELDS = {
    "bolt": {"length", "head_height", "flats"},
    "nut": {"length", "bore", "flats"},
    "washer": {"length", "bore", "outer"},
    "bearing": {"length", "outer"},
    "square_tube": {"length", "wall"},
}


def positive(value: Any) -> bool:
    return (
        type(value) in (float, int) and math.isfinite(value) and 0 < value <= 1_000_000
    )


def validate_spec(item: dict) -> None:
    fields = {
        "family",
        "kind",
        "size",
        "sku",
        "revision",
        "unit",
        "dimensions",
        "material",
        "source",
        "terms",
        "model",
    }
    if not isinstance(item, dict) or set(item) != fields:
        raise ValueError("Incomplete or unexpected catalog fields.")
    for key in ("sku", "revision", "kind", "source", "terms", "material"):
        value = item[key]
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 512
            or not value.isprintable()
        ):
            raise ValueError(f"Invalid {key}.")
    if not all(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", item[k])
        for k in ("sku", "revision")
    ):
        raise ValueError("Invalid catalog identity.")
    k = item["kind"]
    n = item["size"]
    d = item["dimensions"]
    if (
        k not in FAMILIES
        or item["family"] != FAMILIES[k]
        or item["unit"] != "mm"
        or item["model"] != "simplified"
        or not positive(n)
        or not isinstance(d, dict)
        or set(d) != FIELDS[k]
        or not all(positive(v) for v in d.values())
    ):
        raise ValueError("Invalid family, size, units or dimensions.")
    if k == "bolt":
        valid = d["flats"] > n
    elif k == "nut":
        valid = n <= d["bore"] < d["flats"]
    elif k == "washer":
        valid = n <= d["bore"] < d["outer"]
    elif k == "bearing":
        valid = n < d["outer"]
    else:
        valid = d["wall"] * 2 < n
    if not valid:
        raise ValueError("Incompatible catalog dimensions.")


def geometry(item: dict) -> Any:
    import FreeCAD as App
    import Part

    k = item["kind"]
    n = item["size"]
    d = item["dimensions"]
    length = d["length"]
    if k == "square_tube":

        def box(width: float) -> Any:
            return Part.makeBox(
                width, width, length, App.Vector(-width / 2, -width / 2, 0)
            )

        return box(n).cut(box(n - 2 * d["wall"]))
    if k in ("bolt", "nut"):
        radius = d["flats"] / math.sqrt(3)
        corners = [
            App.Vector(
                radius * math.cos(i * math.pi / 3),
                radius * math.sin(i * math.pi / 3),
                0,
            )
            for i in range(6)
        ]
        height = d.get("head_height", length)
        hexagon = Part.Face(Part.makePolygon(corners + [corners[0]])).extrude(
            App.Vector(0, 0, height)
        )
        if k == "bolt":
            return hexagon.fuse(
                Part.makeCylinder(n / 2, length, App.Vector(0, 0, height))
            )
        return hexagon.cut(Part.makeCylinder(d["bore"] / 2, length))
    return Part.makeCylinder(d["outer"] / 2, length).cut(
        Part.makeCylinder(d.get("bore", n) / 2, length)
    )
