"""Validate released FC-06 plates against a separate, explicit specification."""
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import tempfile
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

from .headless import run_headless


def validate_spec(spec: dict) -> None:
    if set(spec) != set("LWTDE") or any(type(v) not in (int, float) or not math.isfinite(v)
                                        or v <= 0 for v in spec.values()):
        raise ValueError("Provide exactly L, W, T, D, E as positive finite numbers in mm.")
    if spec["E"] <= spec["D"]/2 or min(spec["L"], spec["W"]) <= 2*spec["E"] + spec["D"]:
        raise ValueError("Holes must be separated and inside the plate.")


def references(spec: dict, native: bool) -> dict:
    length, width, thickness, diameter, offset = (spec[k] for k in "LWTDE")
    linear, relative = (1e-4, 1e-6) if native else (1e-3, 1e-5)
    targets = [[offset, offset], [length-offset, offset],
               [length-offset, width-offset], [offset, width-offset]]
    expected = {}
    stages = {"": thickness}
    if native:
        stages.update({"rebuilt.": thickness, "resized.": thickness+1})
    for prefix, t in stages.items():
        volume = (length*width - math.pi*diameter**2)*t
        if not math.isfinite(volume) or volume <= 0:
            raise ValueError("Invalid reference volume.")
        expected.update({
            prefix+"valid": (True, "", 0),
            prefix+"solids": (1, "count", 0),
            prefix+"bounds": ([0, 0, 0, length, width, t], "mm", linear),
            prefix+"thickness": (t, "mm", linear),
            prefix+"volume": (volume, "mm³", relative*volume),
            prefix+"centroid": ([length/2, width/2, t/2], "mm", linear),
            prefix+"faces": (10, "count", 0),
            prefix+"planes": (6, "count", 0),
            prefix+"outer_loops": ([5, 5], "count", 0),
            prefix+"holes": (4, "count", 0),
        })
        for i, center in enumerate(targets, 1):
            key = prefix + f"hole{i}."
            expected.update({key+"center": (center, "mm", linear),
                             key+"diameter": (diameter, "mm", linear),
                             key+"tilt": (0, "deg", .001),
                             key+"rims": ([0, t], "mm", linear),
                             key+"through": (True, "", 0)})
    if native:
        x, y, e = "PlateParams.DimL", "PlateParams.DimW", "PlateParams.DimE"
        dx, dy = f"{x} - {e}", f"{y} - {e}"
        coords = [e, e, "PlateParams.DimD", dx, e, None, dx, dy, None, e, dy]
        bindings = {"BaseSketch": {"Constraints[11]": x, "Constraints[12]": y},
                    "HoleSketch": {f"Constraints[{i}]": v for i, v in enumerate(coords) if v},
                    "Pad": {"Length": "PlateParams.DimT"}}
        tree = [["BaseSketch", "Sketcher::SketchObject"], ["Pad", "PartDesign::Pad"],
                ["HoleSketch", "Sketcher::SketchObject"], ["Pocket", "PartDesign::Pocket"]]
        expected.update({"tree": (tree, "", 0), "tip": ("Pocket", "", 0),
                         "bodies": (1, "count", 0), "extra_solids": (0, "count", 0),
                         "body_link": ("Body", "", 0), "table": ("App::VarSet", "", 0),
                         "length_types": (True, "", 0),
                         "bindings": (bindings, "", 0), "radius_binding": ("DimD / 2", "", 0),
                         "parameters": ([spec[k] for k in "LWTDE"], "mm", linear)})
        for key in ("profiles", "support", "BaseSketch.solver", "HoleSketch.solver", "recompute", "resize"):
            expected[key] = (True, "", 0)
    return expected


def matches(expected: Any, actual: Any, tolerance: float) -> bool:
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(matches(a, b, tolerance) for a, b in zip(expected, actual)))
    if type(expected) in (int, float):
        return (type(actual) in (int, float) and math.isfinite(actual)
                and abs(Decimal(str(actual))-Decimal(str(expected))) <= Decimal(str(tolerance)))
    return type(expected) is type(actual) and expected == actual


def verdict(expected: dict, actual: dict) -> dict:
    checks = []
    for name, (target, unit, tolerance) in expected.items():
        value = actual.get(name)
        ok = matches(target, value, tolerance)
        checks.append(dict(metric=name, expected=target, actual=value, unit=unit,
                           tolerance=tolerance, passed=ok,
                           reason=None if ok else ("Missing measurement" if value is None
                                                   else "Outside tolerance" if tolerance else "Mismatch")))
    accepted = bool(checks) and all(c["passed"] for c in checks)
    return dict(success=accepted, status="accepted" if accepted else "rejected", checks=checks)


def checked_path(raw: str, policy: dict) -> Path:
    path = Path(raw)
    if (policy.get("mode") != "trusted" or not path.is_absolute() or ".." in path.parts
            or ":" in str(path)[len(path.anchor):] or path.is_symlink() or path.is_reserved()
            or path.suffix.lower() not in (".fcstd", ".step", ".stp")):
        raise PermissionError("Expected an absolute trusted project FCStd or STEP path.")
    path = path.resolve(strict=True)
    if not path.is_file() or not any(path.is_relative_to(Path(r)) for r in policy["project_roots"]):
        raise PermissionError("File outside project_roots.")
    return path


def readable(path: Path, native: bool) -> None:
    if native:
        with ZipFile(path) as archive:
            entries = set(archive.namelist())
            if len(entries) != len(archive.infolist()) or archive.testzip():
                raise ValueError("Corrupt FCStd archive.")
            tree = ElementTree.fromstring(archive.read("Document.xml"))
            if tree.tag != "Document" or tree.find("ObjectData") is None:
                raise ValueError("Missing document data.")
            for node in tree.iter():
                if node.get("file") and node.get("file") not in entries:
                    raise ValueError("Missing FCStd entry.")
    else:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 4096))
            if b"END-ISO-10303-21;" not in stream.read().upper():
                raise ValueError("Missing STEP end marker.")


def validate(path: Path, spec: dict, command: list[str] | None, timeout: float) -> dict:
    validate_spec(spec)
    native = path.suffix.lower() == ".fcstd"
    expected = references(spec, native)
    reader = Path(__file__).with_name("_plate_reader.py").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / ("model" + path.suffix)
        output = Path(folder) / "measurements.json"
        source.write_bytes(path.read_bytes())
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        readable(source, native)
        code = reader + f"\nread_plate({str(source)!r}, {spec!r}, {str(output)!r})\n"
        run = run_headless(code, timeout, command)
        if not run["success"] or not output.is_file():
            raise ValueError(run.get("error", "FreeCAD did not complete all measurements."))
        actual = json.loads(output.read_text(encoding="utf-8"))
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Source changed during validation.")
        return dict(verdict(expected, actual), sha256=digest, spec_mm=spec,
                    format="FCStd" if native else "STEP")
