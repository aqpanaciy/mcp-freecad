"""Named quantities on real VarSets, including P3 rollback, Undo and reload."""

import json
import math
import sys
from pathlib import Path
from unittest.mock import patch

import FreeCAD as App
import Part


def run(root: Path, phase: str) -> None:
    from rpc_server import design, parameters
    from rpc_server import named_parameters as named
    from rpc_server.sketches import restored

    path = root / "P3.FCStd"
    doc = App.newDocument("P3") if phase == "write" else App.openDocument(str(path))
    doc.UndoMode = 1
    log = []

    def call(op: str, ok: bool = True, **options: object) -> dict:
        if op == "update":
            options = {"remove": [], "values": {}, "add": {}, **options}
        result = named.named_parameters(doc, op, options)
        log.append(result)
        assert result["success"] == ok and not doc.HasPendingTransaction, result
        return result

    def check(width: float) -> None:
        snapshot = call("read")
        rows = snapshot["parameters"]
        assert [rows[k]["value"] for k in ("X2", "Y2", "A")] == [135, width - 15, 150 * width]
        shape = doc.Body.Shape
        assert math.isclose(shape.Volume, (150 * width - math.pi * 64) * 12, rel_tol=1e-8)
        walls = [f.Surface for f in shape.Faces if isinstance(f.Surface, Part.Cylinder)]
        assert len(walls) == 4
        for x in (15, 135):
            for y in (15, width - 15):
                assert any(
                    math.dist([w.Center.x, w.Center.y, w.Radius], [x, y, 4]) < 1e-6 for w in walls
                )

    try:
        if phase == "read":
            saved = json.loads((root / "graph.json").read_bytes())
            assert restored(saved, named.inspect(doc))
            check(110)
            legacy = parameters.parameters(doc, "update", {"W": 90})
            assert legacy["success"], legacy
            check(90)
        else:
            result = design.design(
                doc, "plate", {"values": {"L": 150, "W": 90, "T": 12, "D": 8, "E": 15}}
            )
            assert result["success"], result
            defs = {
                k: {"dimension": "length", "value": v}
                for k, v in {"X2": "=L-E", "Y2": "=W-E", "Shift": "0 cm"}.items()
            }
            defs.update(
                A={"dimension": "area", "value": "=L*W"},
                Turn={"dimension": "angle", "value": "30 deg"},
                Ratio={"dimension": "scalar", "value": "=W/L"},
            )
            defs["Gap"] = {"dimension": "length", "positive": True, "value": "=L-W"}
            call("create", definitions=defs, bind_plate=True)
            external = doc.addObject("App::VarSet", "External")
            external.addProperty("App::PropertyLength", "Size")
            external.setExpression("Size", "McpParameters.Mcp_X2")
            doc.recompute()
            assert call("update", False, remove=["X2"])["consumers"] == ["External.Size"]
            assert "Y2" in call("update", False, remove=["W"])["consumers"]
            rejected = parameters.parameters(doc, "update", {"W": 160})
            assert not rejected["success"] and rejected["mutation_outcome"] == "not_started"
            assert "Gap" in rejected["error"], rejected
            check(90)
            initial = named.inspect(doc)
            history = list(doc.UndoNames)
            bad = call("update", False, values={"W": 110, "T": 0})
            assert bad["mutation_outcome"] == "not_started"
            assert restored(initial, named.inspect(doc))

            def fail(target):
                target.recompute()
                assert math.isclose(target.Body.Shape.Volume, (150 * 110 - math.pi * 64) * 12)
                raise RuntimeError("Injected recompute refusal")

            patch_values = {"W": "11 cm", "Shift": "=W-E", "Ratio": "=L/W"}
            with patch.object(parameters, "recompute", fail):
                error = call("update", False, values=patch_values)
                assert (
                    "Injected" in error["error"] and error["mutation_outcome"] == "rolled_back"
                ), error
            assert restored(initial, named.inspect(doc)) and history == list(doc.UndoNames)
            call("update", values=patch_values)
            check(110)
            assert len(doc.UndoNames) == len(history) + 1
            doc.undo()
            doc.recompute()
            assert restored(initial, named.inspect(doc))
            check(90)
            call("update", values=patch_values)
            check(110)
            call("update", add={"Double": {"dimension": "length", "value": "=Shift*2"}})
            used = call("update", False, remove=["Shift"])
            assert "Double" in used["consumers"]
            call("update", remove=["Double"])
            call("update", False, rename={"Shift": "Distance"})
            saved = named.inspect(doc)
            assert saved["parameters"]["Shift"]["id"] == initial["parameters"]["Shift"]["id"]
            (root / "graph.json").write_text(json.dumps(saved, indent=2))
            doc.saveAs(str(path))
            # A real downstream kernel failure must roll back even when the
            # named graph alone allows zero for an offset.
            box = doc.addObject("Part::Box", "Consumer")
            box.setExpression("Length", "McpParameters.Mcp_Shift")
            doc.recompute()
            original = named.inspect(doc)
            volume = box.Shape.Volume
            failure = call("update", False, values={"Shift": 0, "W": 100})
            assert failure["mutation_outcome"] == "rolled_back", failure
            assert restored(original, named.inspect(doc))
            assert math.isclose(box.Shape.Volume, volume) and "Invalid" not in box.State
            check(110)
        print("NAMED_OK", phase)
    finally:
        (root / (phase + ".json")).write_text(json.dumps(log, indent=2))
        App.closeDocument(doc.Name)


if "ADDON_PATH" in globals():
    sys.path.insert(0, globals()["ADDON_PATH"])
    run(Path(globals()["OUTPUT_DIR"]), globals()["PHASE"])
