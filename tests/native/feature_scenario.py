"""Exercise native Part Design in a fresh process for each phase."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import FreeCAD as App
import Part


def measure(shape: Any, case: str, edited: bool) -> dict:
    """Check independent B-rep data, including the surfaces of imported STEP solids."""
    pi = math.pi

    def close(a: float, b: float, tol: float = 1e-6) -> bool:
        return abs(a - b) < tol

    assert shape.isValid() and len(shape.Solids) == 1
    walls = [f for f in shape.Faces if isinstance(f.Surface, Part.Cylinder)]

    def cylinders(radius: float) -> list:
        return [f for f in walls if close(f.Surface.Radius, radius)]

    def cap(z: float) -> Any:
        faces = [f for f in shape.Faces if close(f.BoundBox.ZMin, z) and close(f.BoundBox.ZMax, z)]
        assert len(faces) == 1
        return faces[0]

    info = {
        "volume": shape.Volume,
        "bounds": list(shape.BoundBox.Center),
        "cylinders": [
            [f.Surface.Radius, *list(f.Surface.Center)[:2], f.BoundBox.ZMin, f.BoundBox.ZMax]
            for f in walls
        ],
    }
    if case == "Shaft":
        assert len(walls) == 4
        for f in walls:
            assert (
                close(abs(f.Surface.Axis.z), 1) and math.hypot(*list(f.Surface.Center)[:2]) < 1e-6
            )
        (groove,) = cylinders(13)
        assert close(groove.BoundBox.ZMin, 38) and close(groove.BoundBox.ZMax, 42)
        assert len(cylinders(11 if edited else 10)) == 1 and len(cylinders(15)) == 2
    if case in ("Flange", "Bracket"):
        if case == "Flange":
            holes = cylinders(4)
            expected = [(35 * math.cos(i * pi / 3), 35 * math.sin(i * pi / 3)) for i in range(6)]
            depth = 12 if edited else 10
            assert len(cylinders(15)) == len(cylinders(50)) == 1
        else:
            holes = [
                f
                for f in cylinders(1.5)
                if close(f.Area, 2 * pi * 1.5 * (22 if edited else 20), 1e-5)
            ]
            expected = [(-10, 3), (10, 3), (-20, 7), (0, 7), (20, 7)]
            depth = 22 if edited else 20
            assert close(
                shape.Volume, (980 - 0.5 - (1 - pi / 4) * 2.25 - 5 * pi * 2.25) * depth, 1e-4
            )
        assert len(holes) == len(expected)
        for xy in expected:
            (hole,) = [f for f in holes if math.dist(xy, list(f.Surface.Center)[:2]) < 1e-6]
            assert (
                close(abs(hole.Surface.Axis.z), 1)
                and close(hole.BoundBox.ZMin, 0)
                and close(hole.BoundBox.ZMax, depth)
            )
    if case == "Shell":
        inside = cap(2).BoundBox
        info["thickness"] = [
            inside.XMin,
            inside.YMin,
            40 - inside.XMax,
            30 - inside.YMax,
            inside.ZMin,
        ]
        assert all(close(t, 2) for t in info["thickness"])
    if case in ("Lofted", "Swept"):
        ends = [(0, 5), (20, 10)] if case == "Lofted" else [(0, 3), (30, 3)]
        info["ends"] = []
        for z, r in ends:
            face = cap(z)
            assert (
                close(face.Area, pi * r * r, 1e-5)
                and math.dist(list(face.CenterOfMass), [0, 0, z]) < 1e-6
            )
            info["ends"].append([face.Area, *list(face.CenterOfMass)])
    return info


def run(root: Path, phase: str) -> None:
    from feature_cases import CASES, exercise
    from rpc_server import design, named_parameters, sketches

    read = phase == "read"
    for case in CASES:
        path = root / (case + ".FCStd")
        doc = App.openDocument(str(path)) if read else App.newDocument(case)
        doc.UndoMode = 1
        doc.recompute()
        log = []

        def call(tool: str, error: bool = False, **kw: Any) -> dict:
            objects = list(doc.Objects)
            if tool == "create_sketch":
                r = sketches.sketches(
                    doc, "create", dict({"lines": [], "circles": [], "construction": []}, **kw)
                )
            elif tool == "add_sketch_constraint":
                r = sketches.sketches(doc, "constrain", kw)
            elif tool == "create_named_parameters":
                r = named_parameters.named_parameters(doc, "create", dict(bind_plate=False, **kw))
            elif tool == "update_named_parameters":
                r = named_parameters.named_parameters(doc, "update", dict(add={}, remove=[], **kw))
            else:
                r = design.design(
                    doc, "feature" if tool == "set_part_design_feature" else "inspect", kw
                )
            log.append([tool, kw, r])
            assert r["success"] != error and not doc.HasPendingTransaction, (tool, kw, str(r)[:500])
            if error:
                assert doc.Objects == objects
            return r

        try:
            print("CASE", case, flush=True)
            if read:
                orig = measure(doc.Body.Shape, case, False)
                step = measure(Part.read(str(root / (case + ".step"))), case, False)
                assert abs(orig["volume"] - step["volume"]) < 1e-4
                log.append({"original": orig, "step": step})
                names = [o.Name for o in doc.Objects]
            exercise(call, case, read)
            if read:
                assert names == [o.Name for o in doc.Objects]
            log.append(measure(doc.Body.Shape, case, read))
            shape = doc.Body.Shape
            if not read:
                doc.saveAs(str(path))
                shape.exportStep(str(root / (case + ".step")))
            print("OK", case, shape.Volume, flush=True)
        finally:
            (root / (case + phase + ".json")).write_text(json.dumps(log, indent=2))
            App.closeDocument(doc.Name)
    print("FEATURES_OK", phase)


if "ADDON_PATH" in globals():
    sys.path[:0] = [globals()["ADDON_PATH"], str(Path(__file__).parent)]
    run(Path(globals()["OUTPUT_DIR"]), globals()["PHASE"])
