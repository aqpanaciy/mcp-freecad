"""Persist conservative geometric selections in the owning object's local frame."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from typing import Any

PROP = "McpGeometryReferences"
GROUP = "MCP References"
TOL = 1e-6
ANG = 1e-8


def axis(v: Any) -> list:
    values = list(v)
    return values if next(x for x in values if abs(x) > ANG) > 0 else [-x for x in values]


def edge_data(edge: Any) -> dict | None:
    import Part

    curve = edge.Curve
    ends = [list(edge.valueAt(t)) for t in (edge.FirstParameter, edge.LastParameter)]
    if isinstance(curve, Part.Line):
        return {"kind": "line", "ends": ends, "length": edge.Length}
    if not isinstance(curve, Part.Circle):
        return None
    data = {
        "kind": "circle",
        "center": list(curve.Center),
        "axis": axis(curve.Axis),
        "radius": curve.Radius,
    }
    if not edge.isClosed():
        data.update(
            kind="arc",
            ends=ends,
            mid=list(edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)),
        )
    return data


def describe(item: Any) -> dict | None:
    import Part

    if item.ShapeType == "Vertex":
        return {"kind": "vertex", "center": list(item.Point)}
    if item.ShapeType == "Edge":
        data = edge_data(item)
        if data and data["kind"] == "line":
            data["center"] = list(item.CenterOfMass)
        return data
    surface = item.Surface
    if isinstance(surface, Part.Plane):
        data = {"kind": "plane", "normal": list(item.normalAt(0, 0))}
    elif isinstance(surface, Part.Cylinder):
        data = {
            "kind": "cylinder",
            "axis": axis(surface.Axis),
            "radius": surface.Radius,
            "orientation": item.Orientation,
        }
    else:
        return None
    boundary = [edge_data(e) for e in item.Edges]
    if None in boundary:
        return None
    return dict(
        data,
        center=list(item.CenterOfMass),
        area=item.Area,
        wires=len(item.Wires),
        boundary=boundary,
    )


def equivalent(a: Any, b: Any, key: str = "") -> bool:
    """Compare unordered boundaries and endpoints without relying on OCCT numbering."""
    if type(a) != type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equivalent(v, b[k], k) for k, v in a.items())
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        if key in ("boundary", "ends"):
            remaining = b.copy()
            for item in a:
                for i, other in enumerate(remaining):
                    if equivalent(item, other):
                        remaining.pop(i)
                        break
                else:
                    return False
            return True
        return math.dist(a, b) <= (ANG if key in ("axis", "normal") else TOL)
    if isinstance(a, float):
        return abs(a - b) <= TOL
    return a == b


def similar(a: dict, b: dict) -> bool:
    if a["kind"] in ("circle", "arc"):
        shift = sum((x - y) * z for x, y, z in zip(a["center"], b["center"], a["axis"]))
        if abs(shift) > TOL:
            return False
    return all(
        equivalent(a[k], b[k], k)
        for k in ("axis", "normal", "radius", "area", "length", "orientation", "wires")
        if k in a
    )


def signature(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def local_shape(obj: Any) -> Any:
    if obj.TypeId not in ("PartDesign::Body", "Part::Feature") or {"Touched", "Invalid"} & set(
        obj.State
    ):
        raise ValueError("Expected an up-to-date Body or Part::Feature.")
    if obj.TypeId == "PartDesign::Body" and any(
        {"Invalid", "Touched"} & set(x.State) for x in obj.OutListRecursive
    ):
        raise ValueError("Body has stale dependencies.")
    shape = obj.Shape.copy()
    shape.Placement = obj.Placement.inverse().multiply(shape.Placement)
    if shape.isNull() or not shape.isValid():
        raise ValueError("Missing or invalid shape.")
    return shape


def elements(shape: Any, prefix: str) -> list:
    return {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}[prefix]


def inspect_selection(obj: Any, record: dict) -> dict:
    import FreeCAD as App

    shape = local_shape(obj)
    current = record["current"]
    saved = current["local"]
    frame = obj.getGlobalPlacement()
    candidates = []
    for i, item in enumerate(elements(shape, current["prefix"]), 1):
        data = describe(item)
        if not data or data["kind"] != saved["kind"]:
            continue
        point = frame.multVec(App.Vector(*data["center"]))
        world = {"center": list(point)}
        for key in ("axis", "normal"):
            if key in data:
                world[key] = list(frame.Rotation.multVec(App.Vector(*data[key])))
        label = current["prefix"] + str(i)
        match = (
            "exact"
            if equivalent(saved, data)
            else "similar"
            if similar(saved, data)
            else "different"
        )
        choice = signature({"record": record, "label": label, "local": data, "world": world})
        candidates.append(
            dict(subelement=label, local=data, world=world, match=match, choice=choice)
        )
    exact = [c for c in candidates if c["match"] == "exact"]
    peers = [c for c in candidates if c["match"] == "similar"]
    if len(exact) == 1:
        state, reason = "found", "Unique local geometry within tolerance."
    elif len(exact) > 1 or len(peers) > 1:
        state, reason = "ambiguous", "Multiple plausible candidates. Explicit choice required."
    else:
        state, reason = "lost", "No exact local match. Select a replacement explicitly."
    return dict(
        status=state,
        reason=reason,
        selected=exact[0] if state == "found" else None,
        candidates=candidates,
        record=record,
        tolerance_mm=TOL,
    )


def stored(obj: Any) -> dict:
    if PROP not in obj.PropertiesList:
        return {}
    if (
        obj.getGroupOfProperty(PROP) != GROUP
        or obj.getTypeIdOfProperty(PROP) != "App::PropertyString"
    ):
        raise ValueError("Reference property collision.")
    records = json.loads(getattr(obj, PROP))
    if not isinstance(records, dict) or any(
        entry["owner"] != obj.Name for entry in records.values()
    ):
        raise ValueError("Stored references belong to another object.")
    return records


def operate(doc: Any, operation: str, opts: dict) -> dict:
    import FreeCAD as App

    result = {
        "document": doc.Name,
        "mutation_outcome": "not_started",
        "reference": opts.get("reference"),
        "object": opts.get("obj_name"),
    }
    try:
        key = opts["reference"]
        if not isinstance(key, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,63}", key):
            raise ValueError("Invalid reference name.")
        obj = doc.getObject(opts["obj_name"])
        if not obj:
            raise ValueError("Object missing.")
        records = stored(obj)
        if operation == "capture":
            if key in records:
                raise ValueError("Reference already exists.")
            label = opts["subelement"]
            match = re.fullmatch("(Face|Edge|Vertex)([1-9][0-9]*)", label)
            if not match:
                raise ValueError("Use a one-based Face, Edge or Vertex name.")
            prefix, n = match.groups()
            data = describe(elements(local_shape(obj), prefix)[int(n) - 1])
            if not data:
                raise ValueError("Unsupported geometry or boundary.")
            record = dict(
                id=uuid.uuid4().hex,
                owner=obj.Name,
                history=[],
                current=dict(prefix=prefix, subelement=label, local=data),
            )
            report = inspect_selection(obj, record)
        else:
            if key not in records:
                raise ValueError("Unknown reference.")
            record = records[key]
            report = inspect_selection(obj, record)
            if operation == "resolve":
                return dict(result, success=True, **report)
            if operation != "reassign" or opts.get("confirm") is not True:
                raise ValueError("Reassignment not confirmed.")
            matches = [c for c in report["candidates"] if c["choice"] == opts["choice"]]
            if len(matches) != 1:
                raise ValueError("Stale or incompatible choice. Resolve again.")
            candidate = matches[0]
            previous = record["current"]
            new = dict(
                prefix=previous["prefix"],
                subelement=candidate["subelement"],
                local=candidate["local"],
            )
            record["history"].append(
                dict(old=previous, new=new, choice=opts["choice"], reason=report["reason"])
            )
            record["current"] = new
            report = inspect_selection(obj, record)
            if report["status"] != "found":
                raise ValueError("Replacement cannot be distinguished.")
        if not doc.UndoMode or any(d.HasPendingTransaction for d in App.listDocuments().values()):
            raise ValueError("Enable undo and finish pending transactions first.")
        old = getattr(obj, PROP, None)
        records[key] = record
        payload = json.dumps(records, allow_nan=False)
        doc.openTransaction("MCP geometry reference")
        try:
            if old is None:
                obj.addProperty("App::PropertyString", PROP, GROUP, "Local reference history", 1)
            setattr(obj, PROP, payload)
            doc.recompute()
            if getattr(obj, PROP) != payload or {"Touched", "Invalid"} & set(obj.State):
                raise ValueError("Reference write failed.")
            checked = inspect_selection(obj, stored(obj)[key])
            original = report["selected"]
            selected = checked["selected"]
            if (
                not original
                or not selected
                or selected["subelement"] != original["subelement"]
                or not equivalent(original["world"], selected["world"])
            ):
                raise ValueError("Geometry changed during reference write. Resolve again.")
            report = checked
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Reference transaction unfinished.")
        except Exception:
            result["mutation_outcome"] = "partial_or_unknown"
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            if getattr(obj, PROP, None) == old and not doc.HasPendingTransaction:
                result["mutation_outcome"] = "rolled_back"
            raise
        return dict(result, success=True, mutation_outcome="committed", **report)
    except Exception as exc:
        if operation == "resolve":
            result["status"] = "lost"
        return dict(result, success=False, code="REFERENCE_ERROR", error=str(exc))
