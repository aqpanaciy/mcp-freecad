"""Native Sketcher profiles, constraint diagnostics and pre-extrusion checks."""
from __future__ import annotations

import math
import re
from typing import Any

from rpc_server.curves import (
    ARC, CIRCLE, ELLIPSE, LINE, SPLINE, TOL, add_curves, describe, number, validate_geometry,
)
from rpc_server.parameters import TABLE, snapshot

PLANES = {"XY": ((1, 0, 0), 0), "XZ": ((1, 0, 0), 90), "YZ": ((1, 1, 1), 120)}
PLATE = ("BaseSketch", "HoleSketch")



def profile(sketch: Any) -> tuple[list[dict], int, float | None]:
    """Check the non-construction contours independently of solver freedom."""
    import Part

    edges = {}
    endpoints = []
    issues = []
    for i, g in enumerate(sketch.Geometry):
        if sketch.getConstruction(i):
            continue
        if g.TypeId not in (LINE, CIRCLE, ARC, ELLIPSE, SPLINE):
            issues.append({"code": "UNSUPPORTED_GEOMETRY", "elements": [i]})
            continue
        edges[i] = g.toShape()
        if g.TypeId in (LINE, ARC, SPLINE):
            endpoints.extend([(i, g.StartPoint), (i, g.EndPoint)])
    if not edges and not issues:
        return [{"code": "EMPTY_PROFILE", "elements": []}], 0, None
    for i, point in endpoints:
        matches = [j for j, other in endpoints if i != j and (point - other).Length <= TOL]
        if len(matches) != 1:
            issues.append({"code": "BRANCH" if matches else "OPEN_CONTOUR",
                           "elements": [i, *matches], "point_mm": [point.x, point.y]})
    for i, first in edges.items():
        for j, second in edges.items():
            if j <= i:
                continue
            distance, pairs, _ = first.distToShape(second)
            if distance > TOL:
                continue
            # A contact is legal only at a common endpoint of two open edges.
            def endpoint(idx: int, p: Any) -> bool:
                return any(k == idx and (q - p).Length <= TOL for k, q in endpoints)

            if (not pairs or any(not endpoint(i, a) or not endpoint(j, b) for a, b in pairs)
                    or first.common(second).Edges):
                issues.append({"code": "SELF_INTERSECTION", "elements": [i, j]})
    if issues:
        return issues, 0, None
    try:
        wires = [Part.Wire(group) for group in Part.sortEdges(list(edges.values()))]
        if not all(w.isClosed() and w.isValid() for w in wires):
            raise ValueError("Invalid wire")
        face = Part.makeFace(wires, "Part::FaceMakerBullseye")
        if not face.Faces or not face.isValid() or face.Area <= TOL**2:
            raise ValueError("Invalid face")
        face.check(True)
        return [], len(wires), face.Area
    except Exception as exc:
        return [{"code": "INVALID_FACE", "elements": list(edges), "error": str(exc)}], 0, None


def degrees_of_freedom(sketch: Any) -> int:
    """FreeCAD 1.1 may leave the DoF cache at zero after reopening a free sketch."""
    if sketch.DoF or sketch.FullyConstrained or not sketch.GeometryCount:
        return sketch.DoF
    if (sketch.ConflictingConstraints or sketch.RedundantConstraints
            or sketch.PartiallyRedundantConstraints or sketch.MalformedConstraints
            or {"Touched", "Invalid"} & set(sketch.State)):
        return sketch.DoF
    import FreeCAD as App

    # solve() may touch geometry. Solve a detached snapshot of local geometry
    # and evaluated constraints, never the source or its expression owners.
    if sketch.ExternalGeometry or any(d.HasPendingTransaction for d in App.listDocuments().values()):
        raise ValueError("Recompute the sketch and finish pending transactions before inspection.")
    previous = App.ActiveDocument
    temp = App.newDocument("McpDofProbe", hidden=True)
    try:
        probe = temp.addObject("Sketcher::SketchObject", "Probe")
        for i, geometry in enumerate(sketch.Geometry):
            probe.addGeometry(geometry,sketch.getConstruction(i))
        if sketch.ConstraintCount:
            probe.addConstraint(list(sketch.Constraints))
        if probe.solve() != 0:
            raise ValueError("Cannot determine degrees of freedom from the reopened sketch.")
        return probe.DoF
    finally:
        App.closeDocument(temp.Name)
        if previous is not None and App.ActiveDocument != previous:
            App.setActiveDocument(previous.Name)


def report(sketch: Any, status: int | None = None) -> dict[str, Any]:
    placement = sketch.getGlobalPlacement()
    geometry = [describe(sketch,i,g,placement) for i,g in enumerate(sketch.Geometry)]
    constraints = [{"index": i, "number": i + 1, "type": c.Type, "first": c.First,
                    "first_pos": c.FirstPos, "second": c.Second, "second_pos": c.SecondPos,
                    "value": c.Value} for i, c in enumerate(sketch.Constraints)]
    errors, contours, area = profile(sketch)
    conflicts = list(sketch.ConflictingConstraints)
    redundant = list(sketch.RedundantConstraints) + list(sketch.PartiallyRedundantConstraints)
    malformed = list(sketch.MalformedConstraints)
    stale = [obj.Name for obj in sketch.OutListRecursive if {"Invalid", "Touched"} & set(obj.State)]
    dof = degrees_of_freedom(sketch) if status is None else sketch.DoF
    ok = not (status or conflicts or redundant or malformed or stale or dof < 0
              or {"Invalid", "Touched"} & set(sketch.State))
    fully = ok and sketch.FullyConstrained and dof == 0
    solver = ("conflict" if conflicts else "redundant" if redundant else
              "invalid" if not ok else "fully_constrained" if fully else "under_constrained")
    return {"solver_state": solver, "contour_count": contours, "area_mm2": area,
            "origin_mm": list(placement.Base), "solid_ready": ok and not errors,
            "sketch": sketch.Name, "unit": "mm", "frame": "sketch", "geometry": geometry,
            "constraints": constraints, "expressions": dict(sketch.ExpressionEngine),
            "state": list(sketch.State), "stale_dependencies": stale, "rotation_xyzw": list(placement.Rotation.Q),
            "solver_code": status, "dof": dof, "conflicts": conflicts,
            "redundant": redundant, "malformed": malformed, "solver_ok": ok,
            "fully_constrained": fully,
            "closed_profile": not errors, "profile_errors": errors}


def require_profile(sketch: Any) -> None:
    data = report(sketch)
    if not data["solid_ready"]:
        raise ValueError(f"{sketch.Name}: invalid profile or solver: {data['profile_errors']}")


def build(doc: Any, name: str, plane: str, lines: list, circles: list, construction: list,
          **curves: Any) -> Any:
    import FreeCAD as App
    import Part
    import Sketcher  # noqa: F401

    axis, angle = PLANES[plane]
    sketch = doc.addObject("Sketcher::SketchObject", name)
    if sketch.Name != name:
        raise ValueError(f"FreeCAD renamed {name}.")
    sketch.Placement = App.Placement(App.Vector(*curves.get("offset_mm",[0,0,0])), App.Rotation(App.Vector(*axis), angle))
    for i, (x, y, u, v) in enumerate(lines):
        sketch.addGeometry(Part.LineSegment(App.Vector(x, y, 0), App.Vector(u, v, 0)), i in construction)
    for i, (x, y, radius) in enumerate(circles, len(lines)):
        sketch.addGeometry(Part.Circle(App.Vector(x, y, 0), App.Vector(0, 0, 1), radius), i in construction)
    add_curves(sketch, construction, curves.get("arcs", []), curves.get("ellipses", []),
               curves.get("bsplines", []))
    return sketch


def bind(sketch: Any, kind: str, *args: Any, expression: str | None = None) -> int:
    import Sketcher
    index = sketch.addConstraint(Sketcher.Constraint(kind, *args))
    if expression:
        sketch.setExpression(f"Constraints[{index}]", expression)
    return index


def plate(doc: Any, plane: str, params: dict) -> list:
    dims = params["values_mm"]
    length, width = dims["L"], dims["W"]
    lines = [(0, 0, length, 0), (length, 0, length, width), (length, width, 0, width),
             (0, width, 0, 0), (0, 0, length, width)]
    base = build(doc, PLATE[0], plane, lines, [], [4])
    for i in range(4):
        bind(base, "Coincident", i, 2, (i + 1) % 4, 1)
        bind(base, "Vertical" if i % 2 else "Horizontal", i)
    bind(base, "Coincident", 0, 1, -1, 1)
    bind(base, "Coincident", 4, 1, 0, 1)
    bind(base, "Coincident", 4, 2, 1, 2)
    bind(base, "DistanceX", 0, length, expression=f"{TABLE}.DimL")
    bind(base, "DistanceY", 1, width, expression=f"{TABLE}.DimW")
    centers = params["centers_mm"]
    holes = build(doc, PLATE[1], plane, [], [(*point, dims["D"] / 2) for point in centers], [])
    for i, (x, y) in enumerate(centers):
        fields = params["bindings"][f"PlateCenter{i + 1}"]
        bind(holes, "DistanceX", i, 3, x, expression=fields["X"])
        bind(holes, "DistanceY", i, 3, y, expression=fields["Y"])
        if i:
            bind(holes, "Equal", 0, i)
        else:
            bind(holes, "Diameter", 0, dims["D"], expression=f"{TABLE}.DimD")
    return [base, holes]


def constraint_args(sketch: Any, opts: dict) -> tuple:
    kind = opts["kind"]
    i, j = opts["first"], opts.get("second")
    a, b = opts.get("first_pos"), opts.get("second_pos")

    def geometry(index: int) -> str:
        if type(index) is not int or not 0 <= index < sketch.GeometryCount:
            raise ValueError("Invalid geometry index.")
        return sketch.Geometry[index].TypeId

    def position(typ: str, pos: int) -> bool:
        return type(pos) is int and ((typ in (LINE, ARC) and pos in (1, 2)) or (typ in (CIRCLE, ARC) and pos == 3))

    typ = geometry(i)
    if kind in ("Horizontal", "Vertical") and typ == LINE:
        return kind, i
    if kind == "Equal" and typ in (LINE, CIRCLE) and geometry(j) == typ and j != i:
        return kind, i, j
    if kind == "Coincident" and position(typ, a):
        if type(j) is int and j == -1 and type(b) is int and b == 1:
            return kind, i, a, -1, 1
        if j != i and position(geometry(j), b):
            return kind, i, a, j, b
    value = opts.get("value_mm")
    if number(value):
        if kind == "Radius" and typ in (CIRCLE, ARC) and value > 0:
            return kind, i, float(value)
        if kind == "Diameter" and typ == CIRCLE and value > 0:
            return kind, i, float(value)
        if kind in ("DistanceX", "DistanceY"):
            if a is None and typ == LINE:
                return kind, i, float(value)
            if position(typ, a):
                return kind, i, a, float(value)
    raise ValueError("Invalid constraint or incompatible geometry.")


def restored(previous: Any, current: Any) -> bool:
    """Compare solver snapshots, allowing only sub-nanometre floating point noise."""
    if type(previous) is not type(current):
        return False
    if isinstance(previous, float):
        return math.isclose(previous, current, rel_tol=0, abs_tol=1e-9)
    if isinstance(previous, dict):
        return previous.keys() == current.keys() and all(restored(v, current[k]) for k, v in previous.items())
    if isinstance(previous, list):
        return len(previous) == len(current) and all(restored(a, b) for a, b in zip(previous, current))
    return previous == current


def sketches(doc: Any, operation: str, opts: dict) -> dict[str, Any]:
    result = {"document": doc.Name, "mutation_outcome": "not_started"}
    try:
        name = opts.get("name")
        plane = opts.get("plane", "XY")
        if operation in ("inspect", "constrain"):
            sketch = doc.getObject(name)
            if not sketch or sketch.TypeId != "Sketcher::SketchObject":
                raise ValueError("Sketch not found.")
            if operation == "inspect":
                data = report(sketch)
                valid = data["solver_ok"] and (data["closed_profile"] or not opts.get("require_closed", True))
                if not valid:
                    result.update(code="INVALID_SKETCH", error=f"Check {name} solver and profile errors.")
                return dict(result, success=valid, **data)
            expression = None
            if opts.get("parameter") is not None:
                from rpc_server.named_parameters import inspect
                key = opts["parameter"]
                row = inspect(doc)["parameters"].get(key)
                if (not row or row["dimension"] != "length" or opts.get("value_mm") is not None
                        or opts["kind"] not in ("DistanceX", "DistanceY", "Diameter", "Radius")):
                    raise ValueError("Supply one named length instead of value_mm for a dimension.")
                prop = row["property"]
                expression = prop if "." in prop else "McpParameters." + prop
                opts = dict(opts, value_mm=row["value"])
            args = constraint_args(sketch, opts)
            before = report(sketch)
            if not before["solver_ok"]:
                result["diagnostics"] = before
                raise ValueError(f"Recompute or repair {name} before editing it.")
        elif operation in ("plate", "create"):
            if plane not in PLANES:
                raise ValueError("Unknown sketch plane.")
            if operation == "plate":
                params = snapshot(doc)
            else:
                if not re.fullmatch("[A-Za-z][A-Za-z0-9_]*", name):
                    raise ValueError("Invalid sketch name.")
                curves = {k: opts[k] for k in ("arcs","ellipses","bsplines","offset_mm") if k in opts}
                validate_geometry(opts["lines"], opts["circles"], opts["construction"], **curves)
            if any(doc.getObject(n) is not None for n in (PLATE if operation == "plate" else [name])):
                raise ValueError("Sketch name already in use.")
        else:
            raise ValueError("Unknown sketch operation.")
        import FreeCAD
        if not doc.UndoMode or any(d.HasPendingTransaction for d in FreeCAD.listDocuments().values()):
            raise ValueError("Enable undo and finish pending transactions first.")
        original = list(doc.Objects)
        doc.openTransaction("MCP sketch")
        try:
            if operation == "plate":
                targets = plate(doc, plane, params)
            elif operation == "create":
                targets = [build(doc, name, plane, opts["lines"], opts["circles"], opts["construction"], **curves)]
            else:
                result["constraint_index"] = bind(sketch, *args, expression=expression)
                targets = [sketch]
            for target in targets:
                code = target.solve()
                if code:
                    result["diagnostics"] = report(target, code)
                    raise ValueError(f"Constraint rejected by solver in {target.Name}.")
            doc.recompute()
            # Calling solve() again after recompute leaves the sketch Touched on 26.3.
            reports = [report(target, 0) for target in targets]
            for data in reports:
                if operation == "create" and opts.get("require_closed") and not data["closed_profile"]:
                    result["diagnostics"] = data
                    raise ValueError("Closed profile required.")
                if not data["solver_ok"] or (operation == "plate" and not (
                        data["fully_constrained"] and data["closed_profile"])):
                    result["diagnostics"] = data
                    raise ValueError(f"Invalid sketch {data['sketch']}.")
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Sketch transaction did not finish.")
        except Exception:
            result["mutation_outcome"] = "partial_or_unknown"
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            # Verify the restored system and clear any Touched state before comparing.
            if operation == "constrain" and sketch.solve() != 0:
                raise RuntimeError(f"Could not restore solver state for {name}.")
            doc.recompute()
            if doc.Objects == original and not doc.HasPendingTransaction:
                if operation != "constrain" or restored(before, report(sketch)):
                    result["mutation_outcome"] = "rolled_back"
            raise
        return dict(result, success=True, sketches=reports, mutation_outcome="committed")
    except Exception as exc:
        return dict(result, success=False, code="SKETCH_ERROR", error=str(exc))
