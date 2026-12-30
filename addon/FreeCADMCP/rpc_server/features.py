"""Transactional Part Design features in body-local coordinates."""

from __future__ import annotations

import math
import re
from typing import Any

from rpc_server import sketches
from rpc_server.design import positive, solid, tree

NATIVE = {"Mirror": "Mirrored", "Loft": "AdditiveLoft", "Sweep": "AdditivePipe"}
FIELDS = {
    "Pad": "profile size_mm",
    "Pocket": "profile",
    "Revolution": "profile axis",
    "Groove": "profile axis",
    "Hole": "profile size_mm",
    "Mirror": "source plane",
    "PolarPattern": "source axis count",
    "LinearPattern": "source axis count pitch_mm",
    "Chamfer": "index size_mm",
    "Fillet": "index size_mm",
    "Thickness": "index size_mm",
    "Loft": "profile section",
    "Sweep": "profile path",
}
SIZE = {
    "Pad": "Length",
    "Pocket": "Length",
    "Hole": "Diameter",
    "Fillet": "Radius",
    "Chamfer": "Size",
    "Thickness": "Value",
}
START = {"Pad", "Revolution", "Sweep", "Loft"}


def validate(opts: dict) -> None:
    kind = opts["kind"]
    if kind not in FIELDS or type(opts.get("resize", False)) is not bool:
        raise ValueError("Invalid feature request.")
    for key in ("name", "body", "profile", "section", "path", "source"):
        if key in opts and (
            not isinstance(opts[key], str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_]*", opts[key])
        ):
            raise ValueError(f"Invalid {key}.")
    fields = set(opts) - {"resize", "name", "body", "kind"}
    if opts.get("resize"):
        if kind not in SIZE:
            raise ValueError("Feature does not support resizing.")
        required = {"size_mm"}
    else:
        required = set(FIELDS[kind].split())
    if fields != required and not (kind == "Pocket" and fields - {"size_mm"} == required):
        raise ValueError(f"Expected {sorted(required)} for {kind}.")
    for key in ("size_mm", "pitch_mm"):
        if key in opts:
            positive(opts[key], key)
    for key, allowed in (("axis", ("X", "Y", "Z")), ("plane", ("XY", "XZ", "YZ"))):
        if key in opts and opts[key] not in allowed:
            raise ValueError(f"Invalid {key}.")
    if "count" in opts and (type(opts["count"]) is not int or not 2 <= opts["count"] <= 360):
        raise ValueError("Expected 2–360 occurrences including the original.")
    if "index" in opts and (type(opts["index"]) is not int or opts["index"] < 1):
        raise ValueError("Expected a one-based index.")


def origin(body: Any, role: str) -> Any:
    return next(x for x in body.Origin.OriginFeatures if x.Role == role)


def configure(body: Any, obj: Any, kind: str, o: dict, profiles: dict, tip: Any) -> None:
    if profiles:
        obj.Profile = profiles["profile"]
    if kind == "Loft":
        obj.Sections = [profiles["section"]]
    elif kind == "Sweep":
        obj.Spine = (profiles["path"], [""])
    elif kind in ("Revolution", "Groove"):
        obj.ReferenceAxis = (origin(body, o["axis"] + "_Axis"), [""])
        obj.Angle = 360
    elif kind == "Hole":
        obj.DepthType = "ThroughAll"
    elif "source" in o:
        source = body.Document.getObject(o["source"])
        if source not in body.Group or source.TypeId not in (
            "PartDesign::Hole",
            "PartDesign::Pad",
            "PartDesign::Pocket",
            "PartDesign::Groove",
            "PartDesign::Revolution",
        ):
            raise ValueError("Expected a source feature in this body.")
        obj.Originals = [source]
        if kind == "Mirror":
            obj.MirrorPlane = (origin(body, o["plane"] + "_Plane"), [""])
        else:
            axis = (origin(body, o["axis"] + "_Axis"), [""])
            if kind == "PolarPattern":
                obj.Axis = axis
                obj.Angle = 360
            else:
                obj.Direction = axis
                obj.Length = o["pitch_mm"] * (o["count"] - 1)
            obj.Occurrences = o["count"]
    elif "index" in o:
        face = kind == "Thickness"
        if o["index"] > len(tip.Shape.Faces if face else tip.Shape.Edges):
            raise ValueError("Index outside the current Tip.")
        obj.Base = (tip, [("Face" if face else "Edge") + str(o["index"])])
        if face:
            obj.Reversed = True


def check_pattern(obj: Any) -> None:
    """Reject truncated or overlapping copies, even if FreeCAD reports a valid solid."""
    sources = obj.Originals
    if len(sources) != 1 or not obj.BaseFeature:
        raise ValueError(f"{obj.Name}: expected one pattern source and a base.")
    source = sources[0]
    base = solid(source.BaseFeature).Volume if source.BaseFeature else 0
    delta = solid(source).Volume - base
    copies = 1 if obj.TypeId == "PartDesign::Mirrored" else obj.Occurrences - 1
    actual = solid(obj).Volume - solid(obj.BaseFeature).Volume
    if not math.isclose(actual, copies * delta, rel_tol=1e-7, abs_tol=1e-8):
        raise ValueError(f"{obj.Name}: expected full non-overlapping copies.")


def vertical(edge: Any, height: float) -> tuple[float, float] | None:
    """Identify a straight full-height edge of an XY extrusion starting at z=0."""
    import Part

    box = edge.BoundBox
    if (
        isinstance(edge.Curve, Part.Line)
        and max(box.XLength, box.YLength, abs(box.ZMin), abs(box.ZMax - height)) < 1e-7
    ):
        return (box.XMin, box.YMin)
    return None


def dressups(body: Any, pad: Any) -> list:
    saved = []
    parent = pad
    for node in body.Group:
        if node.TypeId not in ("PartDesign::Chamfer", "PartDesign::Fillet"):
            continue
        base, refs = node.Base
        if base != parent or len(refs) != 1 or not re.fullmatch("Edge[1-9][0-9]*", refs[0]):
            continue
        xy = vertical(base.Shape.getElement(refs[0]), pad.Length.Value)
        if xy is not None:
            saved.append((node, base, xy))
            parent = node
    return saved


def recover_edges(doc: Any, saved: list, height: float) -> list[str]:
    """FreeCAD 1.1 may lose mapped edge names on reopening. Never guess an index."""
    repaired = []
    for node, base, xy in saved:
        matches = [
            f"Edge{i}"
            for i, e in enumerate(solid(base).Edges, 1)
            if (pos := vertical(e, height)) is not None and math.dist(pos, xy) < 1e-7
        ]
        if len(matches) != 1:
            raise ValueError(f"{node.Name}: no unique matching vertical edge.")
        if "Invalid" in node.State and node.Base[1][0].startswith("?"):
            node.Base = (base, matches)
            doc.recompute()
            repaired.append(node.Name)
        if node.Base != (base, matches):
            raise ValueError(f"{node.Name}: edge moved.")
    return repaired


def apply_feature(doc: Any, o: dict) -> dict:
    import FreeCAD as App
    import PartDesign  # noqa: F401

    result = {"document": doc.Name, "feature": o.get("name"), "mutation_outcome": "not_started"}
    try:
        validate(o)
        name, kind, body_name = o["name"], o["kind"], o["body"]
        native = "PartDesign::" + NATIVE.get(kind, kind)
        resize = o.get("resize", False)
        if body_name == "Body" and hasattr(doc.getObject("PlateParams"), "PlateBody"):
            raise ValueError("Use plate parameter updates for the managed plate body.")
        body = doc.getObject(body_name)
        before = tree(body) if body is not None else None
        tip = body.Tip if body is not None else None
        obj = doc.getObject(name)
        if resize:
            if not body or obj not in body.Group or obj.TypeId != native:
                raise ValueError("Resize requires an existing matching feature in this body.")
            if SIZE[kind] in dict(obj.ExpressionEngine):
                raise ValueError("Resize the driving expression instead.")
        elif obj or (not body and kind not in START):
            raise ValueError("Name in use or missing base body.")
        profiles = {}
        for key in ("profile", "section", "path"):
            if key not in o:
                continue
            sketch = doc.getObject(o[key])
            if (
                not sketch
                or sketch.TypeId != "Sketcher::SketchObject"
                or sketch in profiles.values()
                or sketch.InList
            ):
                raise ValueError(f"Expected a distinct unused sketch for {key}: {o[key]}.")
            if key == "path":
                import Part

                edges = [
                    g.toShape()
                    for i, g in enumerate(sketch.Geometry)
                    if not sketch.getConstruction(i)
                ]
                if (
                    not sketches.report(sketch)["solver_ok"]
                    or not edges
                    or len(Part.sortEdges(edges)) != 1
                ):
                    raise ValueError("Expected one continuous sweep path.")
            else:
                sketches.require_profile(sketch)
            profiles[key] = sketch
        if not doc.UndoMode or any(d.HasPendingTransaction for d in App.listDocuments().values()):
            raise ValueError("Enable undo and finish pending transactions first.")
        saved = dressups(body, obj) if resize and kind == "Pad" else []
        objects = list(doc.Objects)
        doc.openTransaction("MCP " + kind)
        try:
            if not body:
                body = doc.addObject("PartDesign::Body", body_name)
                if body.Name != body_name:
                    raise ValueError("Body renamed.")
            if not resize:
                for sketch in profiles.values():
                    body.addObject(sketch)
                obj = body.newObject(native, name)
                if obj.Name != name:
                    raise ValueError("Feature renamed.")
                configure(body, obj, kind, o, profiles, tip)
                body.Tip = obj
            if kind == "Pocket":
                obj.Type = "Length" if "size_mm" in o else "ThroughAll"
            if "size_mm" in o:
                setattr(obj, SIZE[kind], o["size_mm"])
            doc.recompute()
            if saved:
                result["repaired_edges"] = recover_edges(doc, saved, o["size_mm"])
            shape = solid(obj)
            after = tree(body)
            for node in body.Group if resize else [obj]:
                if node.TypeId in (
                    "PartDesign::Mirrored",
                    "PartDesign::PolarPattern",
                    "PartDesign::LinearPattern",
                ):
                    check_pattern(node)
            if body.Tip != (tip if resize else obj):
                raise ValueError("Unexpected Tip.")
            if "size_mm" in o and not math.isclose(
                getattr(obj, SIZE[kind]).Value, o["size_mm"], rel_tol=1e-10
            ):
                raise ValueError("Size was clamped or driven by an expression.")
            if kind == "LinearPattern" and not math.isclose(
                obj.Length.Value, o["pitch_mm"] * (o["count"] - 1), rel_tol=1e-10
            ):
                raise ValueError("Pattern length was clamped.")
            if "count" in o and obj.Occurrences != o["count"]:
                raise ValueError("Occurrence count was clamped.")
            if (
                not resize
                and before
                and math.isclose(shape.Volume, before["volume_mm3"], rel_tol=1e-12)
            ):
                raise ValueError("No material change.")
            if not resize:
                for parent in [tip, *profiles.values()]:
                    if parent:
                        parent.Visibility = False
                obj.Visibility = True
            parents = sorted({x.Name for x in obj.OutList if x != body})
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Transaction did not finish.")
        except Exception:
            result["mutation_outcome"] = "partial_or_unknown"
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            if (
                not doc.HasPendingTransaction
                and doc.Objects == objects
                and (not before or sketches.restored(before, tree(body)))
            ):
                result["mutation_outcome"] = "rolled_back"
            raise
        return dict(
            result,
            success=True,
            mutation_outcome="committed",
            parents=parents,
            recomputed=True,
            **after,
        )
    except Exception as exc:
        return dict(
            result, success=False, code="PART_DESIGN_ERROR", error=f"{o.get('name')}: {exc}"
        )
