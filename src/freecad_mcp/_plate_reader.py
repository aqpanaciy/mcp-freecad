"""Standalone FreeCADCmd reader. No dependencies on the addon or plate builder."""
import itertools
import json
import math
from pathlib import Path
from typing import Any

import FreeCAD as App
import Part


def geometry(shape: Any, spec: dict, native: bool) -> dict:
    box = shape.optimalBoundingBox(False)
    data = {
        "valid": shape.isValid() and all(s.isClosed() for s in shape.Solids),
        "solids": len(shape.Solids),
        "bounds": [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax],
        "thickness": box.ZLength,
        "volume": shape.Volume,
        "centroid": list(shape.Solids[0].CenterOfMass) if len(shape.Solids) == 1 else None,
    }
    walls = [f for f in shape.Faces if isinstance(f.Surface, Part.Cylinder)]
    planes = [f for f in shape.Faces if isinstance(f.Surface, Part.Plane)]
    horizontal = [f for f in planes if abs(f.Surface.Axis.z) > .999999]
    data["faces"] = len(shape.Faces)
    data["planes"] = len(planes)
    data["outer_loops"] = sorted(len(f.Wires) for f in horizontal)
    data["holes"] = len(walls)
    if len(walls) != 4:
        return data
    length, width, offset = (spec[k] for k in "LWE")
    targets = [(offset, offset), (length-offset, offset),
               (length-offset, width-offset), (offset, width-offset)]
    points = [list(f.Surface.Center)[:2] for f in walls]
    # Match all four faces bijectively, independently of STEP face ordering.
    order = min(itertools.permutations(range(4)),
                key=lambda seq: sum(math.dist(points[j], targets[i]) for i, j in enumerate(seq)))
    for i, index in enumerate(order, 1):
        wall = walls[index]
        surface = wall.Surface
        prefix = f"hole{i}."
        x, y = points[index]
        data[prefix + "center"] = [x, y]
        data[prefix + "diameter"] = 2 * surface.Radius
        data[prefix + "tilt"] = math.degrees(math.acos(min(1., abs(surface.Axis.z))))
        rims = sorted(edge.Curve.Location.z for edge in wall.Edges if isinstance(edge.Curve, Part.Circle))
        data[prefix + "rims"] = rims
        # Probe along the measured axis, extending beyond both exterior planes.
        axis = Part.makeLine(App.Vector(x, y, box.ZMin-1), App.Vector(x, y, box.ZMax+1))
        clearance = axis.distToShape(shape)[0]
        data[prefix + "through"] = (len(rims) == 2 and
                                    clearance >= surface.Radius - (1e-4 if native else 1e-3))
    return data


def sound(doc: Any) -> bool:
    return all(not {"Invalid", "Touched"} & set(obj.State) for obj in doc.Objects)


def native_metrics(doc: Any, spec: dict) -> dict:
    bodies = [obj for obj in doc.Objects if obj.TypeId == "PartDesign::Body"]
    body = doc.getObject("Body")
    data = {"bodies": len(bodies)}
    if body is None or body not in bodies:
        return data
    data.update(geometry(body.Shape, spec, True))
    data["tree"] = [[o.Name, o.TypeId] for o in body.Group]
    data["tip"] = getattr(body.Tip, "Name", None)
    features = {feature.Name for owner in bodies for feature in owner.Group}
    data["extra_solids"] = sum(len(o.Shape.Solids) for o in doc.Objects
                               if o != body and o.Name not in features and hasattr(o, "Shape"))
    if not all(doc.getObject(n) for n in ("PlateParams", "BaseSketch", "HoleSketch", "Pad", "Pocket")):
        return data
    table = doc.PlateParams
    base, holes, pad, pocket = doc.BaseSketch, doc.HoleSketch, doc.Pad, doc.Pocket
    data["table"] = table.TypeId
    data["body_link"] = getattr(table, "PlateBody", None)
    data["length_types"] = all(table.getTypeIdOfProperty("Dim"+k) == "App::PropertyLength"
                               for k in "LWTDE")
    data["parameters"] = [getattr(table, "Dim"+k).Value for k in "LWTDE"]
    data["profiles"] = (pad.Profile[0] == base and pocket.Profile[0] == holes
                        and pocket.BaseFeature == pad and not pad.Reversed
                        and pocket.Type == "ThroughAll" and pocket.Reversed)
    data["support"] = all(s.AttachmentSupport and s.AttachmentSupport[0][0] in body.Origin.OriginFeatures
                          and s.AttachmentSupport[0][0].Role == "XY_Plane" and s.MapMode == "FlatFace"
                          and s.Placement.isIdentity() for s in (base, holes))
    data["bindings"] = {o.Name: dict(o.ExpressionEngine) for o in (base, holes, pad)}
    data["radius_binding"] = dict(table.ExpressionEngine).get("HoleRadius")
    for s in (base, holes):
        data[s.Name + ".solver"] = (s.solve() == 0 and s.FullyConstrained and s.DoF == 0
                                    and not (s.ConflictingConstraints or s.RedundantConstraints
                                             or s.PartiallyRedundantConstraints or s.MalformedConstraints))
    for obj in (table, base, pad, holes, pocket, body):
        obj.touch()
    doc.recompute()
    data["recompute"] = sound(doc)
    data.update({"rebuilt."+k: v for k, v in geometry(body.Shape, spec, True).items()})
    # Exercise the actual dependency graph on the disposable document only.
    if "DimT" in dict(table.ExpressionEngine):
        table.setExpression("DimT", None)
    table.DimT = spec["T"] + 1
    doc.recompute()
    data["resize"] = sound(doc) and body.Tip == pocket
    data.update({"resized."+k: v for k, v in geometry(body.Shape, spec, True).items()})
    return data


def read_plate(path: str, spec: dict, output: str) -> None:
    if path.lower().endswith(".fcstd"):
        doc = App.openDocument(path)
        try:
            if doc.Partial:
                raise ValueError("Partial FCStd document")
            data = native_metrics(doc, spec)
        finally:
            App.closeDocument(doc.Name)
    else:
        data = geometry(Part.read(path), spec, False)
    Path(output).write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
