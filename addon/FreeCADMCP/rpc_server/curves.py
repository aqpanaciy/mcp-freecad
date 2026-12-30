"""Sketch-local curve input and measured local/world coordinates."""

from __future__ import annotations

import math
from typing import Any

LINE = "Part::GeomLineSegment"
CIRCLE = "Part::GeomCircle"
ARC = "Part::GeomArcOfCircle"
ELLIPSE = "Part::GeomEllipse"
SPLINE = "Part::GeomBSplineCurve"
TOL = 1e-7


def number(x: Any) -> bool:
    return type(x) in (float, int) and math.isfinite(x)


def vector(row: Any, count: int) -> bool:
    return isinstance(row, (list, tuple)) and len(row) == count and all(map(number, row))


def validate_geometry(
    lines: list,
    circles: list,
    construction: list,
    *,
    arcs: list | tuple = (),
    ellipses: list | tuple = (),
    bsplines: list | tuple = (),
    offset_mm: list | tuple = (0, 0, 0),
) -> None:
    if not all(isinstance(v, list) for v in (lines, circles, construction)) or not all(
        isinstance(v, (list, tuple)) for v in (arcs, ellipses, bsplines)
    ):
        raise ValueError("Expected arrays.")
    if not vector(offset_mm, 3):
        raise ValueError("Expected three finite world coordinates in mm.")
    size = len(lines) + len(circles) + len(arcs) + len(ellipses) + len(bsplines)
    if not size or any(type(i) is not int or not 0 <= i < size for i in construction):
        raise ValueError("Empty sketch or invalid construction index.")
    for row in lines:
        if not vector(row, 4) or math.dist(row[:2], row[2:]) <= TOL:
            raise ValueError("Expected a non-degenerate line [x1,y1,x2,y2].")
    for row in circles:
        if not vector(row, 3) or row[2] <= TOL:
            raise ValueError("Expected a circle [x,y,positive radius].")
    for row in arcs:
        if (
            not vector(row, 5)
            or row[2] <= TOL
            or not 0 < row[4] < 360
            or (2 * row[2] * math.sin(math.radians(row[4] / 2)) <= TOL)
        ):
            raise ValueError(
                "Expected arc [x,y,radius,start_deg,sweep_deg] with positive radius and 0 < sweep < 360."
            )
    for row in ellipses:
        if not vector(row, 5) or not row[2] > row[3] > TOL:
            raise ValueError("Expected ellipse [x,y,major,minor,angle_deg] with major > minor > 0.")
    for poles in bsplines:
        if (
            not isinstance(poles, list)
            or not 4 <= len(poles) <= 64
            or not all(vector(p, 2) for p in poles)
            or any(math.dist(a, b) <= TOL for a, b in zip(poles, poles[1:] + poles[:1]))
        ):
            raise ValueError(
                "Expected 4-64 planar poles for an open cubic B-spline, with distinct adjacent poles and ends."
            )


def add_curves(sketch: Any, construction: list, arcs: list, ellipses: list, bsplines: list) -> None:
    import FreeCAD as App
    import Part

    for x, y, r, start, sweep in arcs:
        circle = Part.Circle(App.Vector(x, y, 0), App.Vector(0, 0, 1), r)
        first = math.radians(start % 360)
        arc = Part.ArcOfCircle(circle, first, first + math.radians(sweep))
        sketch.addGeometry(arc, sketch.GeometryCount in construction)
    for x, y, major, minor, angle in ellipses:
        ellipse = Part.Ellipse(App.Vector(x, y, 0), major, minor)
        ellipse.AngleXU = math.radians(angle % 360)
        sketch.addGeometry(ellipse, sketch.GeometryCount in construction)
    for poles in bsplines:
        spline = Part.BSplineCurve()
        spans = len(poles) - 3
        spline.buildFromPolesMultsKnots(
            [App.Vector(x, y, 0) for x, y in poles],
            [4] + [1] * (spans - 1) + [4],
            [i / spans for i in range(spans + 1)],
            False,
            3,
        )
        sketch.addGeometry(spline, sketch.GeometryCount in construction)


def describe(sketch: Any, index: int, g: Any, placement: Any) -> dict:
    item = {
        "index": index,
        "type": g.TypeId,
        "construction": sketch.getConstruction(index),
        "geometry_id": sketch.getGeometryId(index),
    }
    world = {}

    def point(key: str, p: Any) -> None:
        item[key] = list(p)
        world[key] = list(placement.multVec(p))

    if g.TypeId in (LINE, ARC, SPLINE):
        point("start", g.StartPoint)
        point("end", g.EndPoint)
    if g.TypeId in (CIRCLE, ARC, ELLIPSE):
        point("center", g.Location)
        item["normal"] = list(g.Axis)
        world["normal"] = list(placement.Rotation.multVec(g.Axis))
    if g.TypeId in (CIRCLE, ARC):
        item.update(radius=g.Radius, diameter=2 * g.Radius)
    if g.TypeId == ARC:
        item.update(
            start_deg=math.degrees(g.AngleXU + g.FirstParameter) % 360,
            sweep_deg=math.degrees(g.LastParameter - g.FirstParameter),
        )
        point("midpoint", g.value((g.FirstParameter + g.LastParameter) / 2))
    if g.TypeId == ELLIPSE:
        item.update(
            major=g.MajorRadius,
            minor=g.MinorRadius,
            angle_deg=math.degrees(g.AngleXU),
            major_direction=list(g.XAxis),
        )
        world["major_direction"] = list(placement.Rotation.multVec(g.XAxis))
    if g.TypeId == SPLINE:
        samples = [
            g.value(g.FirstParameter + (g.LastParameter - g.FirstParameter) * i / 4)
            for i in range(5)
        ]
        item.update(
            degree=g.Degree,
            knots=g.getKnots(),
            multiplicities=g.getMultiplicities(),
            poles=[list(p) for p in g.getPoles()],
            samples=[list(p) for p in samples],
        )
        world["samples"] = [list(placement.multVec(p)) for p in samples]
        world["poles"] = [list(placement.multVec(p)) for p in g.getPoles()]
    item["world"] = world
    return item
