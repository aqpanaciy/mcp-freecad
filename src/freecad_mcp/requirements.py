"""Requirement contract and independent comparison of isolated reader results."""

import hashlib
import json
import math
import re
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from .headless import run_headless
from .validation import readable

UNITS = {
    "mm": {
        "size_x",
        "size_y",
        "size_z",
        "axis_x",
        "axis_y",
        "hole_x",
        "hole_y",
        "diameter",
        "distance",
    },
    "deg": {"axis_angle", "hole_angle"},
    "mm3": {"volume", "resized_volume"},
    "count": {"holes", "solids"},
    "exact": {"tree", "tip", "solver"},
}
INDEXED = {
    "axis_x",
    "axis_y",
    "axis_angle",
    "hole_x",
    "hole_y",
    "hole_angle",
    "diameter",
    "distance",
}


def numeric(x: Any) -> bool:
    return type(x) in (float, int) and math.isfinite(x)


def validate(rows: list[dict]) -> None:
    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise ValueError("Supply 1 to 256 requirements")
    seen = set()
    for r in rows:
        keys = {
            "id",
            "quantity",
            "object",
            "frame",
            "unit",
            "expected",
            "tolerance",
            "required",
        }
        if not isinstance(r, dict) or not keys <= r.keys():
            raise ValueError(f"Missing requirement fields: {sorted(keys)}")
        key = r["id"]
        q = r["quantity"]
        if (
            not all(
                isinstance(r[k], str) and 0 < len(r[k]) <= 128
                for k in ("id", "object", "quantity", "unit")
            )
            or key in seen
        ):
            raise ValueError("Use distinct IDs and nonempty string fields")
        seen.add(key)
        unit = r["unit"]
        exp = r["expected"]
        tol = r["tolerance"]
        if (
            type(r["required"]) is not bool
            or r["frame"] != "world"
            or not numeric(tol)
            or tol < 0
            or unit not in UNITS
            or any(q in qs and unit != u for u, qs in UNITS.items())
        ):
            raise ValueError(f"{key}: invalid frame, unit, tolerance or required flag")
        if unit == "exact":
            valid = (
                q == "tree"
                and isinstance(exp, list)
                and bool(exp)
                and all(isinstance(x, str) for x in exp)
                or q == "tip"
                and isinstance(exp, str)
                and bool(exp)
                or q == "solver"
                and exp is True
            )
            if tol != 0 or not valid:
                raise ValueError(f"{key}: expected exact history value")
        else:
            keys.add("relative")
            if (
                not numeric(exp)
                or type(r.get("relative", False)) is not bool
                or (unit == "count" and (type(exp) != int or exp < 0))
            ):
                raise ValueError(f"{key}: invalid numeric target")
        if q in INDEXED:
            for k in ["index", "other"] if q == "distance" else ["index"]:
                keys.add(k)
                if type(r.get(k)) != int or r[k] < 1:
                    raise ValueError(f"{key}: expected positive {k}")
            if r.get("other") == r["index"]:
                raise ValueError(f"{key}: select two distinct holes")
        if q == "resized_volume":
            keys.update(("parameter", "value_mm"))
            if not (
                isinstance(r.get("parameter"), str)
                and re.fullmatch(
                    r"(McpParameters\.Mcp_\w+|[A-Za-z]\w*\.Length)", r["parameter"]
                )
                and numeric(r.get("value_mm"))
                and r["value_mm"] > 0
            ):
                raise ValueError(f"{key}: invalid parameter probe")
        if r.keys() - keys:
            raise ValueError(f"{key}: unexpected fields")
    if not any(row["required"] for row in rows):
        raise ValueError("At least one mandatory check is required")


def compare(rows: list[dict], measurements: dict) -> dict:
    if set(measurements) != {r["id"] for r in rows}:
        raise ValueError("Incomplete measurement set")
    checks = []
    warnings = []
    failed = False
    for r in rows:
        a = measurements[r["id"]]
        e = r["expected"]
        delta = None
        limit = r["tolerance"]
        if a is None:
            verdict = "unsupported"
        elif r["unit"] == "exact":
            delta = int(a != e)
            verdict = "pass" if not delta else "fail"
        else:
            if not numeric(a):
                raise ValueError("Invalid measurement")
            delta = abs(Decimal(str(a)) - Decimal(str(e)))
            limit = Decimal(str(limit))
            if r.get("relative"):
                limit *= abs(Decimal(str(e)))
            verdict = "pass" if delta <= limit else "fail"
            delta, limit = float(delta), float(limit)
            if not numeric(delta) or not numeric(limit):
                raise ValueError("Measurement outside numeric range")
        checks.append(dict(r, actual=a, deviation=delta, limit=limit, verdict=verdict))
        if verdict != "pass":
            if r["required"]:
                failed = True
            else:
                warnings.append(r["id"])
    return {
        "success": not failed,
        "status": "rejected" if failed else "accepted",
        "checks": checks,
        "warnings": warnings,
    }


def verify(
    path: Path, requirements: list[dict], command: list[str] | None, timeout: float
) -> dict:
    validate(requirements)
    native = path.suffix.lower() == ".fcstd"
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / ("input" + path.suffix)
        payload = path.read_bytes()
        if not native:
            step = payload.strip()
            if not (
                step.startswith(b"ISO-10303-21;")
                and step.endswith(b"END-ISO-10303-21;")
                and step.count(b"END-ISO-10303-21;") == 1
            ):
                raise ValueError("Invalid STEP exchange boundaries")
        source.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        readable(source, native)
        output = Path(tmp) / "report.json"
        request = Path(tmp) / "request.json"
        # Never pass nominal values or tolerances to the measuring process.
        request.write_text(
            json.dumps(
                [
                    {
                        k: v
                        for k, v in row.items()
                        if k
                        in {
                            "id",
                            "quantity",
                            "object",
                            "index",
                            "other",
                            "parameter",
                            "value_mm",
                        }
                    }
                    for row in requirements
                ],
                allow_nan=False,
            ),
            encoding="utf-8",
        )
        code = (
            Path(__file__)
            .with_name("_requirement_reader.py")
            .read_text(encoding="utf-8")
        )
        result = run_headless(
            code + f"\nmeasure({str(source)!r},{str(request)!r},{str(output)!r})\n",
            timeout,
            command,
        )
        if not result["success"] or not output.is_file():
            raise ValueError(result.get("error", "Incomplete reader output"))
        data = json.loads(output.read_text(encoding="utf-8"))
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Source changed during verification")
        return dict(
            compare(requirements, data["values"]),
            sha256=digest,
            versions=data["versions"],
            format="FCStd" if native else "STEP",
        )
