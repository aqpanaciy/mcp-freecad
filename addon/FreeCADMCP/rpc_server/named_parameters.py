"""Document-local named quantities with one transaction per approved graph."""

from __future__ import annotations

import json
import math
import re
import uuid
from typing import Any

from . import parameters as plate
from .parameter_graph import TYPES, literal, resolve, valid_name
from .parameters import FieldError
from .sketches import restored

TABLE = "McpParameters"


def definitions(items: dict) -> dict:
    if not isinstance(items, dict):
        raise TypeError("Expected definitions keyed by parameter name.")
    entries = {}
    for key, spec in items.items():
        valid_name(key)
        if (
            not isinstance(spec, dict)
            or set(spec) - {"dimension", "value", "positive", "source"}
            or "value" not in spec
            or spec.get("dimension") not in TYPES
            or type(spec.get("positive", False)) is not bool
            or not isinstance(spec.get("source", "user"), str)
        ):
            raise FieldError(key, "Expected dimension, value and optional positive and source.")
        entries[key] = dict(spec, id=uuid.uuid4().hex)
    return entries


def inspect(doc: Any) -> dict:
    table = doc.getObject(TABLE)
    if table is None or table.TypeId != "App::VarSet" or "McpSchema" not in table.PropertiesList:
        raise ValueError("Named parameter table not found.")
    data = json.loads(table.McpSchema)
    if data["version"] != 1 or {"Touched", "Invalid"} & set(table.State):
        raise ValueError("Unsupported or stale table.")
    model = plate.snapshot(doc) if data["plate"] else {}
    entries = data["entries"]
    rows = resolve(entries, model.get("values_mm", {}))
    bindings = dict(table.ExpressionEngine)
    if bindings != data["bindings"] or set(bindings) != {
        r["property"] for r in rows.values() if r["native"]
    }:
        raise ValueError("Native expression bindings changed.")
    for name, row in rows.items():
        item = entries[name]
        prop = row["property"]
        if table.getTypeIdOfProperty(prop) != TYPES[row["dimension"]][1]:
            raise FieldError(name, "Property type changed.")
        actual = getattr(table, prop)
        value = float(getattr(actual, "Value", actual))
        if not math.isclose(value, row["value"], rel_tol=1e-10, abs_tol=1e-10):
            raise FieldError(name, "FreeCAD value differs from evaluated expression.")
        row.update(
            id=item["id"],
            source=item.get("source", "user"),
            value=value,
            positive=item.get("positive", False),
            native=bindings.get(prop, ""),
        )
    for name, value in model.get("values_mm", {}).items():
        formula = model["expressions"].get(name, "")
        rows[name] = {
            "id": data["id"] + "." + name,
            "dimension": "length",
            "unit": "mm",
            "value": value,
            "expression": "=" + formula if formula else "",
            "source": "PlateParams",
            "dependencies": sorted(set(formula.split()) & plate.DEFAULTS.keys()),
            "property": "PlateParams.Dim" + name,
            "positive": True,
        }
    for name, row in rows.items():
        consumers = {key for key, other in rows.items() if name in other["dependencies"]}
        owner = doc.PlateParams if name in model.get("values_mm", {}) else table
        prop = row["property"].split(".")[-1]
        for obj in [owner, *owner.InList]:
            if obj == table:
                continue
            for field, expr in obj.ExpressionEngine:
                if re.search(r"\b" + prop + r"\b", expr):
                    consumers.add(obj.Name + "." + field)
        row["consumers"] = sorted(consumers)
    return {"table_id": data["id"], "parameters": rows, "plate": model}


def check_plate_change(doc: Any, values: dict) -> dict | None:
    """Preflight dependents before a legacy plate edit opens its transaction."""
    table = doc.getObject(TABLE)
    if table is None or "McpSchema" not in table.PropertiesList:
        return None
    data = json.loads(table.McpSchema)
    if not data["plate"]:
        return None
    before = inspect(doc)
    resolve(data["entries"], values)
    return before


def apply(doc: Any, table: Any, data: dict, rows: dict, removed: list[str]) -> None:
    for prop, _ in list(table.ExpressionEngine):
        table.setExpression(prop, None)
    for key in removed:
        table.removeProperty("Mcp_" + key)
    for row in rows.values():
        prop = row["property"]
        if prop not in table.PropertiesList:
            table.addProperty(TYPES[row["dimension"]][1], prop, "Parameters")
        if row["native"]:
            table.setExpression(prop, row["native"])
        else:
            setattr(table, prop, row["value"])
    data["bindings"] = dict(table.ExpressionEngine)
    table.McpSchema = json.dumps(data, allow_nan=False)
    plate.recompute(doc)


def named_parameters(doc: Any, operation: str, options: dict) -> dict:
    result = {"document": doc.Name, "mutation_outcome": "not_started", "success": False}
    try:
        if operation == "read":
            result.update(inspect(doc), success=True)
            return result
        import FreeCAD

        if not doc.UndoMode or any(
            d.HasPendingTransaction for d in FreeCAD.listDocuments().values()
        ):
            raise ValueError("Enable undo and finish pending transactions first.")
        table = doc.getObject(TABLE)
        if operation == "create":
            if table is not None:
                raise ValueError("Table already exists.")
            if (
                set(options) != {"definitions", "bind_plate"}
                or type(options["bind_plate"]) is not bool
            ):
                raise ValueError("Expected definitions and bind_plate.")
            before = None
            data = {
                "id": uuid.uuid4().hex,
                "version": 1,
                "plate": options["bind_plate"],
                "entries": definitions(options["definitions"]),
            }
            changes, removed = {}, []
        elif operation == "update":
            before = inspect(doc)
            data = json.loads(table.McpSchema)
            if set(options) != {"values", "remove", "add"}:
                raise ValueError(
                    "Only value updates, additions and removals are supported. Rename rejected."
                )
            changes, removed = options["values"], options["remove"]
            additions = definitions(options["add"])
            if (
                not (changes or removed or additions)
                or not isinstance(changes, dict)
                or not isinstance(removed, list)
                or len(set(removed)) != len(removed)
                or set(changes).intersection(removed)
                or set(changes).intersection(additions)
                or set(additions).intersection(before["parameters"])
            ):
                raise ValueError("Invalid or conflicting edits.")
            for key in removed:
                if key not in before["parameters"]:
                    raise FieldError(key, "Unknown parameter.")
                if key not in data["entries"]:
                    result["consumers"] = before["parameters"][key]["consumers"]
                    raise FieldError(key, "Protected plate parameter.")
                consumers = before["parameters"][key]["consumers"]
                if consumers:
                    result["consumers"] = consumers
                    raise FieldError(key, "Parameter in use: " + ", ".join(result["consumers"]))
                del data["entries"][key]
            data["entries"].update(additions)
        else:
            raise ValueError("Unknown operation.")

        model = plate.snapshot(doc) if data["plate"] else {}
        spec = dict(model.get("values_mm", {}))
        spec.update({k: "=" + expr for k, expr in model.get("expressions", {}).items()})
        for key, raw in changes.items():
            if key in spec:
                spec[key] = (
                    raw
                    if isinstance(raw, str) and raw.startswith("=")
                    else literal(key, raw, "length")
                )
            elif key in data["entries"]:
                data["entries"][key]["value"] = raw
            else:
                raise FieldError(key, "Unknown parameter. Rename rejected.")
        values, formulas = plate.resolve(spec) if spec else ({}, {})
        rows = resolve(data["entries"], values)
        if not rows and not spec and before is None:
            raise ValueError("Supply at least one parameter.")
        doc.openTransaction("MCP named parameters")
        try:
            if table is None:
                table = doc.addObject("App::VarSet", TABLE)
                table.addProperty("App::PropertyString", "McpSchema", "Metadata")
            if model:
                plate.apply_values(doc, model, values, formulas)
            apply(doc, table, data, rows, removed)
            after = inspect(doc)
            if model and (
                not restored(values, after["plate"]["values_mm"])
                or formulas != after["plate"]["expressions"]
            ):
                raise ValueError("Plate recompute mismatch.")
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Transaction did not finish.")
        except Exception:
            result["mutation_outcome"] = "partial_or_unknown"
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            current = inspect(doc) if doc.getObject(TABLE) is not None else None
            if (
                not doc.HasPendingTransaction
                and restored(before, current)
                and (not model or restored(model, plate.snapshot(doc)))
            ):
                result["mutation_outcome"] = "rolled_back"
            raise
        result.update(after, success=True, mutation_outcome="committed")
    except Exception as exc:  # noqa: BLE001 - FreeCAD raises multiple kernel exception types
        result.update(
            code="NAMED_PARAMETER_ERROR", field=getattr(exc, "field", None), error=str(exc)
        )
    return result
