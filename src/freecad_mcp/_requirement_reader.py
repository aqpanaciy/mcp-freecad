"""Standalone FreeCAD reader. Receives selectors, never nominal measurements."""

import json
import math
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

import FreeCAD as App
import Part


def cylinders(shape: Any) -> tuple[list, list]:
    holes = []
    bosses = []
    for f in shape.Faces:
        s = f.Surface
        if not isinstance(s, Part.Cylinder):
            continue
        u, v, a, _b = f.ParameterRange
        if abs(v - u - math.tau) > 1e-7:
            continue
        axis = s.Axis
        center = s.Center
        base = center - axis * center.dot(axis)
        point = f.valueAt(u, a)
        inward = f.normalAt(u, a).dot(point - center) < 0
        angle = math.degrees(math.atan2(math.hypot(axis.x, axis.y), abs(axis.z)))
        (holes if inward else bosses).append((base.x, base.y, 2 * s.Radius, angle))

    def order(item: tuple) -> tuple:
        return tuple(round(i, 7) for i in item)

    return sorted(holes, key=order), sorted(bosses, key=order)


def check_shape(shape: Any) -> None:
    if (
        shape.isNull()
        or not shape.Solids
        or not shape.isValid()
        or not all(s.isClosed() and s.Volume > 0 for s in shape.Solids)
    ):
        raise ValueError("Expected valid closed solids")


def sound(doc: Any) -> None:
    if doc.Partial or any(
        {"Invalid", "Touched", "Restore"} & set(o.State) for o in doc.Objects
    ):
        raise ValueError("Incomplete or invalid document")


def probe(body: Any, r: dict) -> float | None:
    doc = body.Document
    name, prop = r["parameter"].split(".")
    obj = doc.getObject(name)
    if not obj or not (
        (obj.TypeId == "PartDesign::Pad" and obj in body.Group and prop == "Length")
        or (
            obj.TypeId == "App::VarSet"
            and prop.startswith("Mcp_")
            and prop in obj.PropertiesList
            and obj.getTypeIdOfProperty(prop)
            in ("App::PropertyDistance", "App::PropertyLength")
        )
    ):
        return None
    before = body.Shape.Volume
    tip = body.Tip
    old = getattr(obj, prop).Value
    value = r["value_mm"]
    if old == value or prop in dict(obj.ExpressionEngine):
        return None
    try:
        setattr(obj, prop, value)
        doc.recompute()
        sound(doc)
        check_shape(body.Shape)
        if (
            body.Tip == tip
            and getattr(obj, prop).Value == value
            and abs(body.Shape.Volume - before) > 1e-8
        ):
            return body.Shape.Volume
        return None
    finally:
        setattr(obj, prop, old)
        doc.recompute()
        sound(doc)
        if body.Tip != tip or abs(body.Shape.Volume - before) > 1e-6:
            raise ValueError("Parameter recovery failed")


def history(body: Any, r: dict) -> Any:
    q = r["quantity"]
    if q == "tree":
        return [o.Name + ":" + o.TypeId for o in body.Group]
    if q == "tip":
        return body.Tip.Name if body.Tip else None
    if q == "solver":
        sketches = [o for o in body.Group if o.TypeId == "Sketcher::SketchObject"]
        return bool(sketches) and all(
            s.solve() == 0
            and not (
                s.ConflictingConstraints
                or s.RedundantConstraints
                or s.PartiallyRedundantConstraints
                or s.MalformedConstraints
            )
            for s in sketches
        )
    if q == "resized_volume":
        return probe(body, r)
    return None


def inspect_shape_metrics(shape: Any) -> dict:
    check_shape(shape)
    box = shape.optimalBoundingBox(False)
    holes, bosses = cylinders(shape)
    return {
        "size_x": box.XLength,
        "size_y": box.YLength,
        "size_z": box.ZLength,
        "volume": shape.Volume,
        "solids": len(shape.Solids),
        "holes": len(holes),
        "inner": holes,
        "outer": bosses,
    }


def read_metric(data: dict, r: dict) -> Any:
    q = r["quantity"]
    if q in ("size_x", "size_y", "size_z", "volume", "solids", "holes"):
        return data[q]
    if "index" not in r:
        return None
    items = data["outer" if q.startswith("axis_") else "inner"]
    try:
        item = items[r["index"] - 1]
        if q == "distance":
            other = items[r["other"] - 1]
            if max(item[3], other[3]) > 1e-7:
                return None
            return math.dist(item[:2], other[:2])
        return item[
            {
                "axis_x": 0,
                "axis_y": 1,
                "axis_angle": 3,
                "hole_x": 0,
                "hole_y": 1,
                "diameter": 2,
                "hole_angle": 3,
            }[q]
        ]
    except IndexError:
        return None


def measure(path: str, request: str, output: str) -> None:
    rows = json.loads(Path(request).read_text(encoding="utf-8"))
    native = path.lower().endswith(".fcstd")
    doc = App.openDocument(path) if native else None
    values = {}
    try:
        if native:
            with ZipFile(path) as archive:
                root = ElementTree.fromstring(archive.read("Document.xml"))
                stored = [
                    (o.attrib["name"], o.attrib["type"])
                    for o in root.findall("Objects/Object")
                ]
            if sorted(stored) != sorted((o.Name, o.TypeId) for o in doc.Objects):
                raise ValueError("Restored object inventory differs from FCStd")
            doc.recompute()
            sound(doc)
            bodies = {o.Name: o for o in doc.Objects if o.TypeId == "PartDesign::Body"}
            shapes = {name: body.Shape for name, body in bodies.items()}
            children = {node.Name for body in bodies.values() for node in body.Group}
            extra = []
            for obj in doc.Objects:
                if obj.Name in bodies or obj.Name in children:
                    continue
                if obj.isDerivedFrom("App::Link") or obj.TypeId == "App::Part":
                    raise ValueError("Links and nested parts are unsupported")
                if (
                    not hasattr(obj, "Shape")
                    or obj.Shape.isNull()
                    or not obj.Shape.Solids
                ):
                    continue
                if obj.getParentGeoFeatureGroup() or obj.TypeId not in {
                    "Part::Feature",
                    "Part::Box",
                    "Part::Cylinder",
                    "Part::Sphere",
                    "Part::Cone",
                }:
                    raise ValueError("Unsupported solid outside Body: " + obj.Name)
                extra.append(obj.Shape)
            if not shapes and not extra:
                raise ValueError("No supported model")
            for body in bodies.values():
                if body.getParentGeoFeatureGroup():
                    raise ValueError("Nested bodies are unsupported")
            model = Part.makeCompound(list(shapes.values()) + extra)
        else:
            bodies = {}
            shapes = {}
            model = Part.read(path)
        data = {"$model": inspect_shape_metrics(model)}
        for r in rows:
            name = r["object"]
            if name in shapes and name not in data:
                data[name] = inspect_shape_metrics(shapes[name])
            result = None
            if name in data:
                result = read_metric(data[name], r)
                if result is None and name in bodies:
                    result = history(bodies[name], r)
            values[r["id"]] = result
    finally:
        if doc:
            App.closeDocument(doc.Name)
    report = {
        "values": values,
        "versions": {"freecad": App.Version()[:3], "occ": Part.OCC_VERSION},
    }
    Path(output).write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
