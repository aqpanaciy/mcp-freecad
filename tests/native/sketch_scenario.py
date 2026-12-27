"""Run in separate FreeCADCmd processes to exercise real Sketcher persistence."""
import json
import math
from pathlib import Path
import sys
from unittest.mock import patch

import FreeCAD as App
import Part  # noqa: F401
import Sketcher  # noqa: F401


def run(root: Path, phase: str) -> None:
    from rpc_server import sketches as module
    from rpc_server.parameters import parameters
    path = root / "PlateSketches.FCStd"
    doc = App.newDocument("Plate") if phase == "write" else App.openDocument(str(path))
    doc.UndoMode = 1
    reports = []

    def check(l: float, w: float, d: float, e: float) -> None:
        corners = [(0, 0), (l, 0), (l, w), (0, w)]
        centers = [(e, e), (l-e, e), (l-e, w-e), (e, w-e)]
        for sketch in (doc.BaseSketch, doc.HoleSketch):
            r = module.sketches(doc, "inspect", {"name": sketch.Name, "require_closed": True})
            reports.append(r)
            assert r["success"] and r["fully_constrained"] and r["dof"] == 0, r
            assert not r["conflicts"] and not r["redundant"] and not r["malformed"]
            assert sketch.solve() == 0 and sketch.DoF == 0
            doc.recompute()
            assert all(wire.isClosed() for wire in sketch.Shape.Wires)
            assert len(sketch.Shape.Edges) == 4
            assert not any(c.Type in ("Block", "Lock") for c in sketch.Constraints)
        assert len(doc.BaseSketch.ExpressionEngine) == 2 and len(doc.HoleSketch.ExpressionEngine) == 9
        assert doc.BaseSketch.getConstruction(4)
        assert sum(c.Type == "Equal" for c in doc.HoleSketch.Constraints) == 3
        for i in range(4):
            line = doc.BaseSketch.Geometry[i]
            circle = doc.HoleSketch.Geometry[i]
            assert math.dist(list(line.StartPoint)[:2], corners[i]) < 1e-4
            assert math.dist(list(line.EndPoint)[:2], corners[(i+1) % 4]) < 1e-4
            assert math.dist(list(circle.Location)[:2], centers[i]) < 1e-4
            assert abs(2 * circle.Radius - d) < 1e-4

    try:
        if phase == "write":
            assert parameters(doc, "create", {})["success"]
            objects = list(doc.Objects)
            with patch.object(module, "bind", side_effect=RuntimeError("Injected failure")):
                failure = module.sketches(doc, "plate", {})
                assert failure["mutation_outcome"] == "rolled_back" and doc.Objects == objects, failure
            result = module.sketches(doc, "plate", {})
            assert result["success"], result
            check(100, 60, 6, 10)
            doc.saveAs(str(path))
        else:
            check(100, 60, 6, 10)
            objects = list(doc.Objects)
            doc.PlateParams.DimL = 130
            stale = module.sketches(doc, "inspect", {"name": "BaseSketch"})
            assert not stale["success"] and "PlateParams" in stale["stale_dependencies"], stale
            doc.PlateParams.DimL = 100
            doc.recompute()
            for values, expected in ((dict(L=120, W=70, T=8, D=8), (120, 70, 8, 10)),
                                     (dict(L=100, W=60, T=5, D=6, E=12), (100, 60, 6, 12))):
                assert parameters(doc, "update", values)["success"]
                check(*expected)
                assert doc.Objects == objects
            bad = module.sketches(doc, "constrain", dict(name="BaseSketch", kind="DistanceX",
                                                         first=0, value_mm=99))
            reports.append(bad)
            assert bad["mutation_outcome"] == "rolled_back", bad
            assert bad["constraint_index"] + 1 in bad["diagnostics"]["conflicts"]
            check(100, 60, 6, 12)
            # Work on an independent copy. Leave the saved source intact.
            copy = doc.copyObject(doc.BaseSketch, False)
            copy.setExpression("Constraints[11]", None)
            copy.delConstraint(11)
            doc.recompute()
            under = module.sketches(doc, "inspect", {"name": copy.Name})
            reports.append(under)
            assert under["success"] and under["dof"] == 1 and not under["fully_constrained"], under
            assert doc.BaseSketch.DoF == 0
            for name, lines, error in (
                ("Gap", [[0, 0, 10, 0], [10, 0, 10, 10]], "OPEN_CONTOUR"),
                ("Cross", [[0, 0, 10, 10], [10, 10, 0, 10], [0, 10, 10, 0], [10, 0, 0, 0]], "SELF_INTERSECTION"),
            ):
                options = dict(name=name, lines=lines, circles=[], construction=[], plane="YZ")
                assert module.sketches(doc, "create", options)["success"]
                r = module.sketches(doc, "inspect", {"name": name, "require_closed": True})
                reports.append(r)
                assert not r["success"] and r["sketch"] == name
                assert any(i["code"] == error and i["elements"] for i in r["profile_errors"])
            generic = dict(name="Guide", plane="XZ", lines=[[0, 0, 9, 0]],
                           circles=[[3, 5, 1]], construction=[1])
            assert module.sketches(doc, "create", generic)["success"]
            assert (doc.Guide.Placement.Rotation.multVec(App.Vector(0, 0, 1)) - App.Vector(0, -1, 0)).Length < 1e-8
            assert (doc.Gap.Placement.Rotation.multVec(App.Vector(0, 0, 1)) - App.Vector(1, 0, 0)).Length < 1e-8
            arg = dict(name="Guide", kind="Horizontal", first=0)
            assert module.sketches(doc, "constrain", arg)["success"]
            duplicate = module.sketches(doc, "constrain", arg)
            reports.append(duplicate)
            assert duplicate["mutation_outcome"] == "rolled_back" and duplicate["diagnostics"]["redundant"]
            assert "Touched" not in doc.Guide.State
            assert not doc.HasPendingTransaction
        (root / (phase + ".json")).write_text(json.dumps(reports, indent=2))
    finally:
        App.closeDocument(doc.Name)
    print("NATIVE_SKETCHES_OK", phase)


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR), PHASE)
