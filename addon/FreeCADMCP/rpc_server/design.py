"""Native Part Design operations. All dimensions are local millimetres."""
from __future__ import annotations

import math
from typing import Any

from rpc_server import parameters, sketches

FINISH = {"Chamfer": "Size", "Fillet": "Radius"}
FEATURES = ["BaseSketch", "Pad", "HoleSketch", "Pocket"]


def positive(value: Any, field: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field} must be a positive finite length in mm.")
    return float(value)


def solid(obj: Any) -> Any:
    shape = obj.Shape
    if ({"Touched", "Invalid"} & set(obj.State) or shape.isNull() or not shape.isValid()
            or len(shape.Solids) != 1 or not shape.Solids[0].isClosed()
            or not math.isfinite(shape.Volume) or shape.Volume <= 0):
        raise ValueError(f"{obj.Name}: expected one up-to-date valid solid.")
    return shape


def tree(body: Any) -> dict[str, Any]:
    if body is None or body.TypeId != "PartDesign::Body" or body.Tip is None:
        raise ValueError("Expected a Part Design body with a Tip.")
    nodes = []
    if body.Tip not in body.Group:
        raise ValueError("Tip is not a member of this body.")
    for obj in body.OutListRecursive:
        if {"Touched", "Invalid"} & set(obj.State):
            raise ValueError(f"Stale or invalid dependency: {obj.Name}.")
    for obj in body.Group:
        node = {"name": obj.Name, "type": obj.TypeId, "state": list(obj.State)}
        if obj.TypeId in ("PartDesign::Pad", "PartDesign::Pocket"):
            node.update(profile=obj.Profile[0].Name, mode=obj.Type, reversed=obj.Reversed)
        if obj.TypeId in ("PartDesign::Chamfer", "PartDesign::Fillet"):
            prop = FINISH[obj.TypeId.split("::")[1]]
            node.update(base=obj.Base[0].Name, edges=list(obj.Base[1]), size_mm=getattr(obj, prop).Value)
        if obj.TypeId.startswith("PartDesign::"):
            node["parents"] = sorted({x.Name for x in obj.OutList if x != body})
            if obj.TypeId in ("PartDesign::Pad", "PartDesign::Pocket") and obj.Type == "Length":
                node["size_mm"] = obj.Length.Value
            if obj.TypeId == "PartDesign::Hole":
                node["size_mm"] = obj.Diameter.Value
            if obj.TypeId == "PartDesign::Thickness":
                node["size_mm"] = obj.Value.Value
            if obj.TypeId in ("PartDesign::LinearPattern", "PartDesign::PolarPattern"):
                node["count"] = obj.Occurrences
        nodes.append(node)
    shape = solid(body)
    tip = solid(body.Tip)
    if not math.isclose(shape.Volume, tip.Volume, rel_tol=1e-9):
        raise ValueError("The body does not match its Tip.")
    return {"body": body.Name, "tip": body.Tip.Name, "features": nodes, "solid_count": 1,
            "volume_mm3": shape.Volume, "center_mm": list(shape.Solids[0].CenterOfMass)}


def xy_plane(body: Any) -> Any:
    return next(obj for obj in body.Origin.OriginFeatures if obj.Role == "XY_Plane")


def plate_spec(values: dict[str, float]) -> dict[str, Any]:
    l, w, e = values["L"], values["W"], values["E"]
    bindings = {name: {p: parameters.native(expr, "PlateParams.") for p, expr in fields.items()}
                for name, fields in parameters.BINDINGS.items()}
    return {"values_mm": values, "bindings": bindings,
            "centers_mm": [[e, e], [l - e, e], [l - e, w - e], [e, w - e]]}


def build_plate(doc: Any, values: dict[str, float], formulas: dict[str, str]) -> None:
    parameters.create(doc, design=True)
    table = doc.PlateParams
    for key, value in values.items():
        setattr(table, "Dim" + key, value)
    for key, expr in formulas.items():
        table.setExpression("Dim" + key, parameters.native(expr))
    doc.recompute()
    body = doc.addObject("PartDesign::Body", "Body")
    base, holes = sketches.plate(doc, "XY", plate_spec(values))
    plane = xy_plane(body)
    for sketch, kind in ((base, "Pad"), (holes, "Pocket")):
        body.addObject(sketch)
        sketch.AttachmentSupport = (plane, [""])
        sketch.MapMode = "FlatFace"
        doc.recompute()
        sketches.require_profile(sketch)
        feature = body.newObject("PartDesign::" + kind, kind)
        feature.Profile = sketch
        if kind == "Pad":
            feature.setExpression("Length", "PlateParams.DimT")
        else:
            feature.Type = "ThroughAll"
            feature.Reversed = True  # Both profiles start on XY. Cut along +Z.
        doc.recompute()
        solid(feature)
        sketch.Visibility = False
    doc.Pad.Visibility = False
    doc.Pocket.Visibility = True
    doc.recompute()


def verify_holes(shape: Any, centers: list, radius: float, thickness: float) -> list[dict]:
    import FreeCAD as App
    import Part
    walls = [face for face in shape.Faces if isinstance(face.Surface, Part.Cylinder)]
    if len(walls) != 4:
        raise ValueError("Expected four cylindrical hole walls.")
    holes = []
    for x, y in centers:
        wall = next((f for f in walls if math.dist(list(f.Surface.Center)[:2], (x, y)) < 1e-5), None)
        if wall is None or abs(wall.Surface.Radius - radius) > 1e-5 or abs(wall.Surface.Axis.z) < 0.999999:
            raise ValueError(f"Missing cylindrical hole at ({x}, {y}).")
        rims = sorted(edge.Curve.Location.z for edge in wall.Edges if isinstance(edge.Curve, Part.Circle))
        axis = Part.makeLine(App.Vector(x, y, -1), App.Vector(x, y, thickness + 1))
        if (len(rims) != 2 or abs(rims[0]) > 1e-5 or abs(rims[1] - thickness) > 1e-5
                or axis.distToShape(shape)[0] < radius - 1e-5):
            raise ValueError(f"Blocked hole at ({x}, {y}).")
        holes.append({"center_mm": [x, y], "diameter_mm": wall.Surface.Radius * 2,
                      "rim_z_mm": rims, "through": True})
    return holes


def inspect_plate(doc: Any, values: dict[str, float]) -> dict[str, Any]:
    body = doc.getObject("Body")
    data = tree(body)
    if (doc.PlateParams.PlateBody != body.Name or [obj.Name for obj in body.Group] != FEATURES
            or body.Tip != doc.Pocket or doc.Pocket.BaseFeature != doc.Pad
            or doc.Pad.Profile[0] != doc.BaseSketch or doc.Pocket.Profile[0] != doc.HoleSketch
            or doc.Pocket.Type != "ThroughAll" or not doc.Pocket.Reversed or doc.Pad.Reversed
            or dict(doc.Pad.ExpressionEngine).get("Length") != "PlateParams.DimT"):
        raise ValueError("Plate tree, Tip, direction or thickness binding changed.")
    plane = xy_plane(body)
    for sketch in (doc.BaseSketch, doc.HoleSketch):
        if (not sketch.AttachmentSupport or sketch.AttachmentSupport[0][0] != plane
                or sketch.MapMode != "FlatFace" or not sketch.Placement.isIdentity()):
            raise ValueError(f"{sketch.Name}: missing or displaced XY support.")
        state = sketches.report(sketch)
        if not state["fully_constrained"] or not state["closed_profile"]:
            raise ValueError(f"{sketch.Name}: invalid profile or solver state.")
    l, w, t, d = (values[k] for k in "LWTD")
    shape = body.Shape
    box = shape.optimalBoundingBox(False)
    bounds = [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax]
    expected_volume = (l * w - math.pi * d**2) * t
    if (math.dist(bounds, [0, 0, 0, l, w, t]) > 1e-4 or math.dist(data["center_mm"], [l/2, w/2, t/2]) > 1e-4
            or not math.isclose(shape.Volume, expected_volume, rel_tol=1e-6)):
        raise ValueError("Plate dimensions, centroid or volume disagree with the parameters.")
    spec = plate_spec(values)
    centers = spec["centers_mm"]
    bindings = {obj.Name: dict(obj.ExpressionEngine) for obj in (doc.BaseSketch, doc.HoleSketch, doc.Pad)}
    # sketches.plate adds eleven geometric constraints before the base dimensions
    # and three constraints per circle (X, Y, diameter or equality).
    base = {"Constraints[11]": "PlateParams.DimL", "Constraints[12]": "PlateParams.DimW"}
    holes = {"Constraints[2]": "PlateParams.DimD"}
    for i in range(4):
        for j, axis in enumerate("XY"):
            holes[f"Constraints[{3*i+j}]"] = spec["bindings"][f"PlateCenter{i+1}"][axis]
    if bindings["BaseSketch"] != base or bindings["HoleSketch"] != holes:
        raise ValueError("Missing or altered sketch dimension bindings.")
    return dict(data, centers_mm=centers, bounds_mm=bounds, bindings=bindings,
                holes=verify_holes(shape, centers, d / 2, t))


def inspect(body: Any) -> dict[str, Any]:
    if body is not None and body.Name == "Body" and hasattr(body.Document.getObject("PlateParams"), "PlateBody"):
        return parameters.snapshot(body.Document)
    return tree(body)


def check_export(doc: Any, name: str) -> None:
    obj = doc.getObject(name)
    for body in doc.Objects:
        if body.TypeId == "PartDesign::Body" and (obj == body or obj in body.Group):
            if obj not in (body, body.Tip):
                raise ValueError(f"Select {body.Name} or its final Tip, not an intermediate feature.")
            inspect(body)


def design(doc: Any, operation: str, opts: dict) -> dict[str, Any]:
    if operation in ("capture", "resolve", "reassign"):
        from rpc_server.references import operate

        return operate(doc, operation, opts)
    if operation == "feature":
        if "reference" in opts:
            from rpc_server.references import operate

            report = operate(
                doc, "resolve", {"reference": opts["reference"], "obj_name": opts["body"]}
            )
            kind = opts.get("kind")
            allowed = {
                "Thickness": ("plane", "cylinder"),
                "Chamfer": ("circle", "line", "arc"),
                "Fillet": ("circle", "line", "arc"),
            }
            selected = report.get("selected")
            if (
                "index" in opts
                or not selected
                or opts.get("resize")
                or selected["local"]["kind"] not in allowed.get(kind, ())
            ):
                return {
                    "success": False,
                    "mutation_outcome": "not_started",
                    "document": doc.Name,
                    "feature": opts.get("name"),
                    "code": "REFERENCE_REQUIRED",
                    "resolution": report,
                    "error": "Select one compatible reference without an index before editing.",
                }
            opts = opts.copy()
            del opts["reference"]
            opts["index"] = int(selected["subelement"][4:])
            from rpc_server.features import apply_feature

            result = apply_feature(doc, opts)
            result["resolution"] = report
            return result
        from rpc_server.features import apply_feature
        return apply_feature(doc, opts)
    result = {"document": doc.Name, "mutation_outcome": "not_started"}
    try:
        if operation == "inspect":
            return dict(result, success=True, **inspect(doc.getObject(opts["body"])))
        before = None
        if operation == "plate":
            if doc.Objects:
                raise ValueError("Create the plate in an empty document.")
            values, formulas = parameters.resolve({**parameters.DEFAULTS, **opts["values"]})
        elif operation == "box":
            side = positive(opts["side_mm"], "side_mm")
        elif operation == "finish":
            body = doc.getObject(opts["body"])
            before = tree(body)
            kind = opts["kind"]
            prop = FINISH[kind]
            size = positive(opts["size_mm"], "size_mm")
            edge = opts["edge_index"]
            if body.Group[0].TypeId != "PartDesign::AdditiveBox" or len(body.Group) not in (1, 2):
                raise ValueError("Expected an additive box with at most one edge finish.")
            box = body.Group[0]
            if type(edge) is not int or not 1 <= edge <= len(box.Shape.Edges):
                raise ValueError("Invalid one-based edge index.")
            ref = f"Edge{edge}"
            if len(body.Group) == 2 and (body.Tip.TypeId != "PartDesign::" + kind
                                        or body.Tip.Base != (box, [ref])):
                raise ValueError("Only the existing finish on the same edge can be resized.")
            if len(body.Group) == 2 and kind == "Chamfer" and body.Tip.ChamferType != "Equal distance":
                raise ValueError("Only equal-distance chamfers can be resized.")
        else:
            raise ValueError("Unknown Part Design operation.")
        import FreeCAD
        import PartDesign  # noqa: F401
        if not doc.UndoMode or any(d.HasPendingTransaction for d in FreeCAD.listDocuments().values()):
            raise ValueError("Enable undo and finish pending transactions first.")
        objects = list(doc.Objects)
        doc.openTransaction("MCP Part Design")
        try:
            if operation == "plate":
                build_plate(doc, values, formulas)
                body = doc.Body
            elif operation == "box":
                body = doc.addObject("PartDesign::Body", "Cube")
                box = body.newObject("PartDesign::AdditiveBox", "Block")
                box.Length = box.Width = box.Height = side
            else:
                feature = body.Tip
                if feature == box:
                    feature = body.newObject("PartDesign::" + kind, kind)
                    feature.Base = (box, [ref])
                setattr(feature, prop, size)
            doc.recompute()
            after = inspect(body)
            if operation == "plate" and (after["expressions"] != formulas or any(
                    not math.isclose(after["values_mm"][key], value, rel_tol=1e-10)
                    for key, value in values.items())):
                raise ValueError("Plate parameters differ from the request.")
            if operation == "box" and not math.isclose(after["volume_mm3"], side**3):
                raise ValueError("Unexpected box volume.")
            if operation == "finish":
                if (body.Tip != feature or not math.isclose(getattr(feature, prop).Value, size)
                        or after["volume_mm3"] >= box.Shape.Volume):
                    raise ValueError("Finish did not remove material or match the requested size.")
                box.Visibility = False
                feature.Visibility = True
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Part Design transaction did not finish.")
        except Exception:
            result["mutation_outcome"] = "partial_or_unknown"
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            if not doc.HasPendingTransaction and doc.Objects == objects:
                if before is None or sketches.restored(before, tree(body)):
                    result["mutation_outcome"] = "rolled_back"
            raise
        return dict(result, success=True, mutation_outcome="committed", **after)
    except Exception as exc:
        return dict(result, success=False, code="PART_DESIGN_ERROR", field=getattr(exc, "field", None), error=str(exc))
