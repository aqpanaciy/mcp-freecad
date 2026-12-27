"""Measure the same saved fixture in FreeCADCmd and on the desktop."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
from typing import Any

import FreeCAD as App
import Part


def build(path: Path) -> None:
    doc = App.newDocument("Measurements")
    try:
        box = doc.addObject("Part::Box", "BaseBox")
        box.Length, box.Width, box.Height = 20, 10, 3
        for name, x in (("Gap", 22), ("Touch", 20), ("Overlap", 18)):
            obj = doc.addObject("Part::Box", name)
            obj.Placement = App.Placement(App.Vector(x, 0, 0), App.Rotation())
        turned = doc.addObject("Part::Box", "Turned")
        turned.Length, turned.Width, turned.Height = 20, 10, 3
        turned.Placement = App.Placement(App.Vector(30, 40, 0), App.Rotation(App.Vector(0, 0, 1), 90))
        parent = doc.addObject("App::Part", "Parent")
        nested = doc.addObject("Part::Box", "Nested")
        parent.addObject(nested)
        nested.Placement = App.Placement(App.Vector(2, 0, 0), App.Rotation())
        parent.Placement = App.Placement(App.Vector(20, 0, 0), App.Rotation())
        doc.addObject("Part::Feature", "Empty")
        shell = doc.addObject("Part::Feature", "OpenShell")
        shell.Shape = Part.makeShell(Part.makeBox(1, 1, 1).Faces[:-1])
        doc.addObject("Part::Feature", "Removed")
        doc.removeObject("Removed")
        doc.recompute()
        doc.saveAs(str(path))
    finally:
        App.closeDocument(doc.Name)


def snapshot(doc: Any) -> tuple:
    return (doc.UndoMode, tuple(doc.UndoNames), doc.UndoCount, doc.HasPendingTransaction,
            tuple((o.Name, str(o.Placement), tuple(o.State)) for o in doc.Objects))


def check(doc: Any, output: Path) -> None:
    from rpc_server.measurements import measure

    before = snapshot(doc)
    rows = {}
    for name in ("BaseBox", "Turned", "Nested"):
        for frame in ("local", "world"):
            rows[name + "_" + frame] = measure(doc, "inspect_shape", name, frame)
    rows["mass"] = measure(doc, "get_mass_properties", "BaseBox", density=7850)
    rows["unknown"] = measure(doc, "get_mass_properties", "BaseBox")
    for name in ("Gap", "Touch", "Overlap", "Nested"):
        rows[name] = measure(doc, "measure_distance", "BaseBox", other=name)
    for name, code in (("Empty", "EMPTY_SHAPE"), ("Removed", "OBJECT_NOT_FOUND"), ("OpenShell", "OPEN_SHELL")):
        rows[name] = measure(doc, "get_mass_properties", name)
        assert rows[name]["code"] == code, rows[name]
    assert before == snapshot(doc)
    assert rows["unknown"]["mass"] is None and rows["unknown"]["mass_status"] == "DENSITY_UNKNOWN"
    assert type(rows["mass"]["density"]) is float and rows["mass"]["density"] == 7850
    assert math.isclose(rows["mass"]["mass"], 4.71, rel_tol=1e-6)
    for key in ("BaseBox_local", "BaseBox_world", "Turned_local", "Turned_world"):
        result = rows[key]
        assert result["success"] and result["solid_count"] == 1, result
        assert math.isclose(result["volume"], 600, rel_tol=1e-6)
        assert math.isclose(result["area"], 580, rel_tol=1e-6)
        world = key == "Turned_world"
        for actual, expected in (
            (result["bounds"]["min"], [20, 40, 0] if world else [0, 0, 0]),
            (result["bounds"]["max"], [30, 60, 3] if world else [20, 10, 3]),
            (result["bounds"]["size"], [10, 20, 3] if world else [20, 10, 3]),
            (result["center_of_mass"], [25, 50, 1.5] if world else [10, 5, 1.5]),
        ):
            assert len(actual) == 3 and all(abs(a - b) <= 1e-4 for a, b in zip(actual, expected)), result
    assert abs(rows["Nested_world"]["bounds"]["min"][0] - 22) <= 1e-4
    assert abs(rows["Nested_local"]["bounds"]["min"][0]) <= 1e-4
    for name, distance in (("Gap", 2), ("Touch", 0), ("Overlap", 0), ("Nested", 2)):
        assert abs(rows[name]["distance"] - distance) <= 1e-4 and "intersects" not in rows[name]
    for density in (0, -1, True, float("inf"), float("nan")):
        assert measure(doc, "get_mass_properties", "BaseBox", density=density)["code"] == "INVALID_DENSITY"
    assert before == snapshot(doc)
    output.write_text(json.dumps(rows, indent=2, allow_nan=False), encoding="utf-8")


def check_edge_cases(doc: Any, directory: Path) -> None:
    from rpc_server.measurements import measure

    small = Part.makeBox(1, 1, 1)
    large = Part.makeBox(2, 2, 2, App.Vector(3, 0, 0))
    doc.addObject("Part::Feature", "Combined").Shape = Part.makeCompound([small, large])
    doc.addObject("Part::Feature", "Mixed").Shape = Part.makeCompound([small, large.Faces[0]])
    target = doc.addObject("Part::Box", "Target")
    link = doc.addObject("App::Link", "Reference")
    link.LinkedObject = target
    doc.recompute()
    doc.removeObject("Target")
    doc.recompute()
    before = snapshot(doc)
    broken = measure(doc, "inspect_shape", "Reference")
    assert broken["code"] == "BROKEN_LINK", broken
    combined = measure(doc, "get_mass_properties", "Combined", density=1000)
    assert combined["solid_count"] == 2 and math.isclose(combined["volume"], 9)
    assert abs(combined["center_of_mass"][0] - (0.5 + 8 * 4) / 9) < 1e-4
    mixed = measure(doc, "inspect_shape", "Mixed")
    assert mixed["code"] == "MIXED_SHAPE"
    assert snapshot(doc) == before
    doc.openTransaction("Pending user edit")
    try:
        doc.BaseBox.Length = 23
        before = snapshot(doc)
        assert measure(doc, "inspect_shape", "BaseBox")["code"] == "STALE_SHAPE"
        assert snapshot(doc) == before and doc.HasPendingTransaction
    finally:
        doc.abortTransaction()
    (directory / "edge-cases.json").write_text(json.dumps([broken, combined, mixed]), encoding="utf-8")


def run(directory: Path) -> None:
    path = directory / "Measurements.FCStd"
    build(path)
    doc = App.openDocument(str(path))
    try:
        doc.recompute()
        check(doc, directory / "headless.json")
        # A nonempty history catches accidental removal of previously recorded edits.
        doc.UndoMode = 1
        doc.openTransaction("User edit")
        doc.BaseBox.Label = "Existing user label"
        doc.commitTransaction()
        doc.recompute()
        assert doc.UndoCount > 0
        check(doc, directory / "with-history.json")
        check_edge_cases(doc, directory)
    finally:
        App.closeDocument(doc.Name)
    print("NATIVE_MEASUREMENTS_OK")


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR))
