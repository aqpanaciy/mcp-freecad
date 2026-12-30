"""Preflight the named parameter graph without importing FreeCAD."""

from __future__ import annotations

import ast
import math
import re
from typing import Any

from .parameters import FieldError

# dimension -> canonical unit, native property
TYPES = {
    "length": ("mm", "App::PropertyDistance"),
    "angle": ("deg", "App::PropertyAngle"),
    "area": ("mm²", "App::PropertyArea"),
    "scalar": ("1", "App::PropertyFloat"),
}
UNITS = {
    "mm": ("length", 1),
    "cm": ("length", 10),
    "m": ("length", 1000),
    "мм": ("length", 1),
    "см": ("length", 10),
    "м": ("length", 1000),
    "deg": ("angle", 1),
    "°": ("angle", 1),
    "rad": ("angle", 180 / math.pi),
    "mm²": ("area", 1),
    "mm2": ("area", 1),
    "cm²": ("area", 100),
    "m²": ("area", 1_000_000),
}


def valid_name(name: str) -> None:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", name):
        raise ValueError(f"Invalid parameter name: {name!r}")


def literal(name: str, raw: Any, kind: str) -> float:
    if type(raw) in (float, int):
        return float(raw)
    if not isinstance(raw, str) or len(raw) > 256:
        raise FieldError(name, "Expected a number with optional unit or =expression.")
    match = re.fullmatch(
        r"([+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?)\s*(\S*)", raw.strip()
    )
    if not match:
        raise FieldError(name, "Invalid quantity.")
    unit = match[2]
    if unit and unit not in UNITS:
        raise FieldError(name, f"Unknown unit {unit!r}.")
    dimension, scale = UNITS[unit] if unit else (kind, 1)
    if kind != dimension:
        raise FieldError(name, f"Expected {kind}, got {dimension}.")
    return float(match[1].replace(",", ".")) * scale


def combine(name: str, op: ast.operator, left: tuple, right: tuple) -> tuple:
    a, x, first = left
    b, y, second = right
    if isinstance(op, (ast.Add, ast.Sub)) and x == y:
        value, symbol = (a + b, "+") if isinstance(op, ast.Add) else (a - b, "-")
        kind = x
    elif isinstance(op, ast.Mult) and ("scalar" in (x, y) or x == y == "length"):
        value, symbol = a * b, "*"
        kind = y if x == "scalar" else x if y == "scalar" else "area"
    elif isinstance(op, ast.Div) and (y == "scalar" or x == y or (x, y) == ("area", "length")):
        if b == 0:
            raise FieldError(name, "Division by zero.")
        value, symbol = a / b, "/"
        kind = x if y == "scalar" else "scalar" if x == y else "length"
    else:
        raise FieldError(name, f"Incompatible dimensions or operator: {x}, {y}.")
    if not math.isfinite(value):
        raise FieldError(name, "Non-finite expression.")
    return value, kind, f"({first} {symbol} {second})"


def resolve(entries: dict, plate: dict) -> dict:
    """Return topologically ordered rows and safe native expressions."""
    if len(entries) > 100:
        raise ValueError("At most 100 named parameters.")
    rows: dict[str, dict] = {}
    stack: list[str] = []
    for name in entries:
        valid_name(name)
        if name in plate:
            raise FieldError(name, "Reserved plate parameter.")

    def visit(name: str) -> tuple:
        if name in stack:
            raise FieldError(name, "Cycle: " + " -> ".join(stack[stack.index(name) :] + [name]))
        if name in plate:
            return plate[name], "length", "PlateParams.Dim" + name
        if name not in entries:
            raise FieldError(stack[-1], f"Missing reference {name}.")
        prop = "Mcp_" + name
        if name in rows:
            return rows[name]["value"], rows[name]["dimension"], prop
        stack.append(name)
        item = entries[name]
        kind, raw = item["dimension"], item["value"]
        if kind not in TYPES:
            raise FieldError(name, "Unknown dimension.")
        deps: list[str] = []

        def walk(node: ast.AST) -> tuple:
            if isinstance(node, ast.Name):
                if node.id not in deps:
                    deps.append(node.id)
                return visit(node.id)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                number = float(node.value)
                if math.isfinite(number):
                    return number, "scalar", repr(number)
            if isinstance(node, ast.BinOp):
                return combine(name, node.op, walk(node.left), walk(node.right))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                val, unit, expr = walk(node.operand)
                return (
                    (-val, unit, f"(-{expr})")
                    if isinstance(node.op, ast.USub)
                    else (val, unit, expr)
                )
            raise FieldError(name, "Only names, numbers, parentheses and + - * / are allowed.")

        expression = native = ""
        if isinstance(raw, str) and raw.startswith("="):
            expression = raw
            if len(raw) > 256 or not re.fullmatch(r"[a-zA-Z0-9_ .()+*/-]+", raw[1:]):
                raise FieldError(name, "Invalid expression.")
            try:
                tree = ast.parse(raw[1:].strip(), mode="eval")
            except SyntaxError as exc:
                raise FieldError(name, "Invalid expression.") from exc
            value, actual, native = walk(tree.body)
            if actual != kind:
                raise FieldError(name, f"Expected {kind}, got {actual}.")
        else:
            value = literal(name, raw, kind)
        if not math.isfinite(value) or (item.get("positive") and value <= 0):
            raise FieldError(
                name, "Expected a finite value within the declared positive constraint."
            )
        rows[name] = {
            "dimension": kind,
            "unit": TYPES[kind][0],
            "value": value,
            "expression": expression,
            "dependencies": deps,
            "native": native,
            "property": prop,
        }
        stack.pop()
        return value, kind, prop

    for key in entries:
        visit(key)
    return rows
