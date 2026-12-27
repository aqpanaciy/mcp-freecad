"""Real Part Design builds, geometric checks and recovery across processes."""
import json
import math
from pathlib import Path
import sys
from typing import Any
from unittest.mock import patch

import FreeCAD as App
import Part


def verify(doc: Any, l: int, w: int, t: int, d: int) -> None:
    assert doc.Body.Tip == doc.Pocket and doc.Pocket.Type == "ThroughAll"
    assert [obj.Name for obj in doc.Body.Group] == ["BaseSketch", "Pad", "HoleSketch", "Pocket"]
    assert sum(o.TypeId == "PartDesign::Body" for o in doc.Objects) == 1
    assert not any("Invalid" in o.State for o in doc.Objects)
    shape = doc.Body.Shape
    assert shape.isValid() and len(shape.Solids) == 1
    assert math.isclose(shape.Volume, (l*w - math.pi*d*d)*t, rel_tol=1e-6)
    assert math.dist(list(shape.Solids[0].CenterOfMass), [l/2, w/2, t/2]) < 1e-4
    box = shape.BoundBox
    assert math.dist([box.XLength, box.YLength, box.ZLength], [l, w, t]) < 1e-4
    for x, y in ((10, 10), (l-10, 10), (l-10, w-10), (10, w-10)):
        probe = Part.makeCylinder(d/2 - 0.0001, t + 2, App.Vector(x, y, -1))
        assert not shape.common(probe).Solids
        for z in (0, t/2, t):
            distance = Part.Vertex(App.Vector(x, y, z)).distToShape(shape)[0]
            assert abs(distance - d/2) < 1e-4
    assert not doc.HasPendingTransaction


def run(root: Path, phase: str) -> None:
    from rpc_server import design, parameters
    from rpc_server.exchange import exchange
    reports = []
    path = root / "P1.FCStd"
    doc = App.newDocument("Design") if phase == "write" else App.openDocument(str(path))
    doc.UndoMode = 1

    def change(**values: float) -> None:
        reply = parameters.parameters(doc, "update", values)
        reports.append(reply)
        assert reply["success"], reply

    try:
        if phase == "write":
            assert not design.design(doc, "plate", {"values": {"T": 0}})["success"]
            with patch.object(design, "xy_plane", side_effect=ValueError("Lost support")):
                missing = design.design(doc, "plate", {"values": {}})
                reports.append(missing)
                assert missing["mutation_outcome"] == "rolled_back" and not doc.Objects, missing
            reply = design.design(doc, "plate", {"values": {}})
            reports.append(reply)
            assert reply["success"], reply
            verify(doc, 100, 60, 5, 6)
            objects = list(doc.Body.Group)
            change(L=120, W=70, T=8, D=8)
            verify(doc, 120, 70, 8, 8)
            change(L=100, W=60, T=5, D=6)
            verify(doc, 100, 60, 5, 6)
            assert objects == doc.Body.Group
            zero = parameters.parameters(doc, "update", {"T": 0})
            assert not zero["success"] and zero["mutation_outcome"] == "not_started"
            reports.append(zero)

            def lose_support(target: Any) -> None:
                target.HoleSketch.AttachmentSupport = []
                target.recompute()

            with patch.object(parameters, "recompute", lose_support):
                failure = parameters.parameters(doc, "update", {"T": 9})
                reports.append(failure)
                assert failure["mutation_outcome"] == "rolled_back", failure
            assert doc.HoleSketch.AttachmentSupport[0][0].Role == "XY_Plane"
            verify(doc, 100, 60, 5, 6)
            assert design.design(doc, "inspect", {"body": "Body"})["success"]
            doc.saveAs(str(path))
        else:
            verify(doc, 100, 60, 5, 6)
            change(T=9)
            verify(doc, 100, 60, 9, 6)
            for sketch, constraint in ((doc.BaseSketch, "Constraints[11]"), (doc.HoleSketch, "Constraints[2]")):
                binding = dict(sketch.ExpressionEngine)[constraint]
                sketch.setExpression(constraint, None)
                doc.recompute()
                assert not design.design(doc, "inspect", {"body": "Body"})["success"]
                sketch.setExpression(constraint, binding)
                doc.recompute()
                assert design.design(doc, "inspect", {"body": "Body"})["success"]
            doc.HoleSketch.AttachmentSupport = []
            doc.recompute()
            broken = design.design(doc, "inspect", {"body": "Body"})
            assert not broken["success"], broken
            reports.append(broken)
            out = root / "invalid.step"
            denied = exchange(App, None, (root,), "export_step",
                              dict(doc_name=doc.Name, obj_name="Body", path=str(out), overwrite=False))
            assert not denied["success"] and not out.exists()
            copy = root / "invalid.FCStd"
            denied = exchange(App, None, (root,), "save_document_copy",
                              dict(doc_name=doc.Name, path=str(copy), overwrite=False))
            assert not denied["success"] and not copy.exists(), denied
            reports.append(denied)
    finally:
        App.closeDocument(doc.Name)
    for kind, size, volume in (("Chamfer", 1, 7990), ("Fillet", 2, 8000 - (4-math.pi)*20)):
        cube = root / (kind + ".FCStd")
        doc = App.newDocument("Seed") if phase == "write" else App.openDocument(str(cube))
        doc.UndoMode = 1
        try:
            options = dict(kind=kind, size_mm=size, body="Cube", edge_index=1)
            if phase == "write":
                with patch.object(design, "inspect", side_effect=ValueError("Invalid box")):
                    failed = design.design(doc, "box", {"side_mm": 20})
                    assert failed["mutation_outcome"] == "rolled_back" and not doc.Objects, failed
                assert design.design(doc, "box", {"side_mm": 20})["success"]
                wrong = design.design(doc, "finish", dict(options, edge_index=0))
                assert not wrong["success"] and wrong["mutation_outcome"] == "not_started"
                bad = design.design(doc, "finish", dict(options, size_mm=25))
                reports.append(bad)
                assert bad["mutation_outcome"] == "rolled_back", bad
                assert doc.Cube.Tip == doc.Block and math.isclose(doc.Cube.Shape.Volume, 8000)
                result = design.design(doc, "finish", options)
                assert result["success"], result
                doc.saveAs(str(cube))
            assert doc.Cube.Tip.Name == kind and doc.Cube.Shape.isValid()
            assert math.isclose(doc.Cube.Shape.Volume, volume, rel_tol=1e-6)
            result = design.design(doc, "finish", dict(options, size_mm=1.5))
            reports.append(result)
            assert result["success"] and doc.Cube.Tip.Name == kind and not doc.HasPendingTransaction
            assert not math.isclose(doc.Cube.Shape.Volume, volume)
            if kind == "Chamfer":
                doc.Chamfer.ChamferType = 1
                doc.Chamfer.Size2 = 3
                doc.recompute()
                refused = design.design(doc, "finish", options)
                assert not refused["success"] and refused["mutation_outcome"] == "not_started"
                assert "equal-distance" in refused["error"] and doc.Chamfer.Size.Value == 1.5
        finally:
            App.closeDocument(doc.Name)
    (root / (phase + ".json")).write_text(json.dumps(reports, indent=2))
    print("NATIVE_DESIGN_OK", phase)


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR), PHASE)
