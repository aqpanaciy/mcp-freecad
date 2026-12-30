"""Plate dimensions stored as native FreeCAD length properties and expressions."""
from __future__ import annotations

import math
import re
from typing import Any

DEFAULTS = {"L": 100.0, "W": 60.0, "T": 5.0, "D": 6.0, "E": 10.0}
DESCRIPTIONS = {"L": "Base length", "W": "Base width", "T": "Plate thickness",
                "D": "Hole diameter", "E": "Hole center offset from adjacent edges"}
RULES = ["E > D / 2", "min(L, W) - 2 * E > D"]
UNITS = {"mm": 1, "мм": 1, "cm": 10, "см": 10, "m": 1000, "м": 1000}
CENTERS = (("E", "E"), ("L - E", "E"), ("L - E", "W - E"), ("E", "W - E"))
TABLE = "PlateParams"
BASE = "PlateBase"
BINDINGS = {BASE: {"Length": "L", "Width": "W", "Height": "T"}}
for index, (x, y) in enumerate(CENTERS, 1):
    BINDINGS[f"PlateCenter{index}"] = {"X": x, "Y": y}


class FieldError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field


def parse(field: str, raw: Any) -> float | str:
    if type(raw) in (float, int):
        return float(raw)
    if not isinstance(raw, str) or len(raw) > 256:
        raise FieldError(field, "Expected a length or expression.")
    text = raw.strip()
    if text.startswith("="):
        parts = re.split(r"\s*([+-])\s*", text[1:].strip())
        for name in parts[::2]:
            if name not in DEFAULTS:
                raise FieldError(field, f"Unknown length reference {name!r}.")
        return " ".join(parts)
    match = re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*([a-zа-я]*)", text)
    if not match or match[2] not in ("", *UNITS):
        raise FieldError(field, "Expected length in mm, cm or m.")
    return float(match[1]) * UNITS.get(match[2], 1)


def resolve(spec: dict[str, Any]) -> tuple[dict[str, float], dict[str, str]]:
    """Evaluate the whole proposed graph before touching the document."""
    for key in spec:
        if key not in DEFAULTS:
            raise FieldError(key, "Unknown parameter.")
    parsed = {k: parse(k, spec[k]) for k in DEFAULTS}
    formulas = {k: v for k, v in parsed.items() if isinstance(v, str)}
    values: dict[str, float] = {}
    visiting: list[str] = []

    def evaluate(key: str) -> float:
        if key in visiting:
            raise FieldError(key, "Cyclic dependency " + " -> ".join(visiting + [key]))
        if key in values:
            return values[key]
        visiting.append(key)
        value = parsed[key]
        if isinstance(value, str):
            parts = value.split()
            value = evaluate(parts[0])
            for op, ref in zip(parts[1::2], parts[2::2]):
                other = evaluate(ref)
                value = value + other if op == "+" else value - other
        if not math.isfinite(value) or value <= 0:
            raise FieldError(key, "Expected a positive finite length.")
        visiting.pop()
        values[key] = value
        return value

    for key in DEFAULTS:
        evaluate(key)
    if values["E"] <= values["D"] / 2:
        raise FieldError("D", "E must exceed D / 2.")
    if min(values["L"], values["W"]) - 2 * values["E"] <= values["D"]:
        raise FieldError("D", "min(L, W) - 2 E must exceed D.")
    return values, formulas


def native(formula: str, prefix: str = "") -> str:
    return " ".join(prefix + "Dim" + item if item in DEFAULTS else item for item in formula.split())


def create(doc: Any, design: bool = False) -> None:
    table = doc.addObject("App::VarSet", TABLE)
    for key, description in DESCRIPTIONS.items():
        table.addProperty("App::PropertyLength", "Dim" + key, "Plate", description + " (mm, > 0)")
    table.addProperty("App::PropertyLength", "HoleRadius", "Plate", "Derived hole radius")
    table.setExpression("HoleRadius", "DimD / 2")
    if design:
        table.addProperty("App::PropertyString", "PlateBody", "Plate", "Part Design body name")
        table.PlateBody = "Body"
        return
    for name, bindings in BINDINGS.items():
        obj = doc.addObject("Part::Box" if name == BASE else "Part::Vertex", name)
        for prop, formula in bindings.items():
            obj.setExpression(prop, native(formula, TABLE + "."))


def snapshot(doc: Any) -> dict[str, Any]:
    table = doc.getObject(TABLE)
    if table is None or table.TypeId != "App::VarSet":
        raise FieldError(TABLE, "Plate parameters not found.")
    for key in DEFAULTS:
        if table.getTypeIdOfProperty("Dim" + key) != "App::PropertyLength":
            raise FieldError(key, "Expected a native length property.")
    expressions = dict(table.ExpressionEngine)
    if expressions.pop("HoleRadius", None) != "DimD / 2":
        raise FieldError("D", "Missing radius binding.")
    actual = {k: getattr(table, "Dim" + k).Value for k in DEFAULTS}
    spec: dict[str, Any] = dict(actual)
    for prop, expr in expressions.items():
        key = prop.removeprefix("Dim")
        if key not in DEFAULTS or prop != "Dim" + key:
            raise FieldError(prop, "Unexpected binding.")
        spec[key] = "=" + expr.replace("Dim", "")
    values, formulas = resolve(spec)
    for key, value in values.items():
        if not math.isclose(actual[key], value, rel_tol=1e-10):
            raise FieldError(key, "Stale value.")
    if not math.isclose(table.HoleRadius.Value, actual["D"] / 2):
        raise FieldError("D", "Stale radius.")
    schema = {k: {"type": "length", "unit": "mm", "exclusive_min": 0, "description": desc}
              for k, desc in DESCRIPTIONS.items()}
    result = {"values_mm": actual, "expressions": formulas, "radius_mm": table.HoleRadius.Value,
              "schema": schema, "constraints": RULES}
    if "PlateBody" in table.PropertiesList:
        from rpc_server.design import inspect_plate
        return dict(result, **inspect_plate(doc, actual))
    centers = []
    bindings = {}
    for name, fields in BINDINGS.items():
        obj = doc.getObject(name)
        expected = {p: native(expr, TABLE + ".") for p, expr in fields.items()}
        expected_type = "Part::Box" if name == BASE else "Part::Vertex"
        if obj is None or obj.TypeId != expected_type or dict(obj.ExpressionEngine) != expected:
            raise FieldError(name, "Missing or modified expression bindings.")
        bindings[name] = expected
        if obj.Shape.isNull() or not obj.Shape.isValid() or not obj.Placement.isIdentity():
            raise FieldError(name, "Invalid or displaced reference geometry.")
        for prop, expr in fields.items():
            terms = expr.split(" - ")
            target = actual[terms[0]] - (actual[terms[1]] if len(terms) > 1 else 0)
            if not math.isclose(getattr(obj, prop).Value, target, rel_tol=1e-10):
                raise FieldError(name, f"Stale {prop}.")
        if name == BASE:
            bounds = obj.Shape.BoundBox
            if any(not math.isclose(size, actual[k], abs_tol=1e-7) for size, k in
                   zip((bounds.XLength, bounds.YLength, bounds.ZLength), "LWT")):
                raise FieldError(name, "Unexpected base dimensions.")
        else:
            point = obj.Shape.Vertexes[0].Point
            if not (math.isclose(point.x, obj.X.Value) and math.isclose(point.y, obj.Y.Value) and point.z == 0):
                raise FieldError(name, "Unexpected center position.")
            centers.append([point.x, point.y])
    for name in (TABLE, *BINDINGS):
        if {"Touched", "Invalid"} & set(doc.getObject(name).State):
            raise FieldError(name, "Recompute or repair the object first.")
    return dict(result, bindings=bindings, centers_mm=centers)


def apply_values(doc: Any, before: dict | None, values: dict, formulas: dict) -> None:
    table = doc.getObject(TABLE)
    # Remove obsolete edges before adding new ones, including reversed dependencies.
    previous = before["expressions"] if before else {}
    for key, expr in previous.items():
        if formulas.get(key) != expr:
            table.setExpression("Dim" + key, None)
    for key, value in values.items():
        if key not in formulas and getattr(table, "Dim" + key).Value != value:
            setattr(table, "Dim" + key, value)
    for key, expr in formulas.items():
        if previous.get(key) != expr:
            table.setExpression("Dim" + key, native(expr))


def recompute(doc: Any) -> None:
    doc.recompute()
    for obj in doc.Objects:
        if "Invalid" in obj.State:
            raise FieldError(obj.Name, "Recompute failed.")


def parameters(doc: Any, operation: str, changes: dict[str, Any]) -> dict[str, Any]:
    result = {"document": doc.Name, "mutation_outcome": "not_started", "changed_objects": []}
    try:
        if operation not in ("create", "read", "update") or not isinstance(changes, dict):
            raise ValueError("Invalid parameter request.")
        if operation == "read":
            return dict(result, success=True, **snapshot(doc))
        if doc.HasPendingTransaction or not doc.UndoMode:
            raise ValueError("Finish pending transactions and enable undo first.")
        # FreeCAD 1.1 may commit another document's transaction when ours starts.
        import FreeCAD
        for other in FreeCAD.listDocuments().values():
            if other.HasPendingTransaction:
                raise FieldError(other.Name, "Finish the pending transaction first.")
        if operation == "create" and doc.Objects:
            raise ValueError("Use an empty document.")
        before = None if operation == "create" else snapshot(doc)
        spec = dict(DEFAULTS if before is None else before["values_mm"])
        if before:
            spec.update({k: "=" + expr for k, expr in before["expressions"].items()})
        try:
            values, formulas = resolve({**spec, **changes})
        except FieldError as exc:
            if len(changes) == 1 and exc.field not in changes:
                raise FieldError(next(iter(changes)), str(exc)) from exc
            raise
        if before and values == before["values_mm"] and formulas == before["expressions"]:
            return dict(result, success=True, **before)
        from rpc_server import named_parameters
        dependent = named_parameters.check_plate_change(doc, values) if before else None
        doc.openTransaction("MCP plate parameters")
        try:
            if before is None:
                create(doc)
            apply_values(doc, before, values, formulas)
            recompute(doc)
            after = snapshot(doc)
            if after["expressions"] != formulas or any(
                not math.isclose(after["values_mm"][k], v, rel_tol=1e-10) for k, v in values.items()
            ):
                raise ValueError("FreeCAD did not apply the requested values.")
            if dependent is not None:
                named_parameters.inspect(doc)
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Plate transaction did not finish.")
        except Exception:
            result["mutation_outcome"] = "partial_or_unknown"
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            from rpc_server.sketches import restored
            if (not doc.HasPendingTransaction
                    and (not doc.Objects if before is None else restored(before, snapshot(doc)))
                    and (dependent is None or restored(dependent, named_parameters.inspect(doc)))):
                result["mutation_outcome"] = "rolled_back"
            raise
        changed = [TABLE]
        if "body" in after:
            delta = {k for k in values if before["values_mm"][k] != values[k]}
            if delta.intersection("LW"):
                changed.append("BaseSketch")
            if delta.intersection("LWT"):
                changed.append("Pad")
            if delta.intersection("LWDE"):
                changed.append("HoleSketch")
            if delta:
                changed.extend(["Pocket", "Body"])
            return dict(result, success=True, mutation_outcome="committed", changed_objects=changed, **after)
        if not before or any(before["values_mm"][k] != values[k] for k in "LWT"):
            changed.append(BASE)
        for i, center in enumerate(after["centers_mm"], 1):
            if not before or center != before["centers_mm"][i - 1]:
                changed.append(f"PlateCenter{i}")
        return dict(result, success=True, mutation_outcome="committed", changed_objects=changed, **after)
    except Exception as exc:
        return dict(result, success=False, code="PARAMETER_ERROR", field=getattr(exc, "field", None), error=str(exc))
