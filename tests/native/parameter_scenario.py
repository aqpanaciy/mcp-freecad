"""Independent numeric references and transaction checks on real FreeCAD documents."""
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import patch

import FreeCAD as App
import Part  # noqa: F401


def run(root: Path, phase: str) -> None:
    from rpc_server import parameters as module

    path = root / "Plate.FCStd"
    doc = App.newDocument("Plate") if phase == "write" else App.openDocument(str(path))
    doc.UndoMode = 1
    results = []

    def call(op: str, ok: bool = True, **values: Any) -> dict:
        reply = module.parameters(doc, op, values)
        assert reply["success"] == ok and not doc.HasPendingTransaction, reply
        results.append(reply)
        return reply

    try:
        if phase == "read":
            saved = json.loads((root / "reference.json").read_text())
            restored = call("read")
            for key, value in saved.items():
                assert restored[key] == value, key
            assert call("update", W=65)["values_mm"]["L"] == 105
        else:
            with patch.object(module, "recompute", side_effect=RuntimeError("Creation failure")):
                assert call("create", False)["mutation_outcome"] == "rolled_back"
                assert not doc.Objects
            initial = call("create")
            objects = list(doc.Objects)
            assert initial["values_mm"] == {"L": 100, "W": 60, "T": 5, "D": 6, "E": 10}
            assert initial["centers_mm"] == [[10, 10], [90, 10], [90, 50], [10, 50]]
            for length in ("10 cm", "100 mm", "10 см", "100 мм"):
                assert not call("update", L=length)["changed_objects"]
            for values, field in (({"L": "10 deg"}, "L"), ({"T": "=X"}, "T"), ({"E": 2}, "E"),
                                  ({"W": "=L", "L": "=W"}, "L"), ({"L": 120, "D": 22}, "D")):
                failed = call("update", False, **values)
                assert failed["field"] == field and failed["mutation_outcome"] == "not_started"
            assert call("read")["values_mm"] == initial["values_mm"]
            p2 = call("update", L=120, W=70, T=8, D=8, E=10)
            assert p2["centers_mm"] == [[10, 10], [110, 10], [110, 60], [10, 60]]
            assert abs(doc.PlateBase.Shape.Volume - 67200) < 1e-6
            back = call("update", **initial["values_mm"])
            for key in ("values_mm", "bindings", "expressions", "centers_mm"):
                assert back[key] == initial[key]
            assert doc.Objects == objects
            shifted = call("update", E=12)
            assert shifted["centers_mm"] == [[12, 12], [88, 12], [88, 48], [12, 48]]
            assert "PlateBase" not in shifted["changed_objects"]
            assert abs(doc.PlateBase.Shape.Volume - 30000) < 1e-6
            call("update", E=10, L="=W + E + E + E + E")
            before = call("read")
            history = list(doc.UndoNames)
            assert before["values_mm"]["L"] == 100

            def fail_after_recompute(target: Any) -> None:
                target.recompute()
                assert target.PlateParams.DimL.Value == 120
                raise RuntimeError("Injected recompute failure")

            with patch.object(module, "recompute", fail_after_recompute):
                failure = call("update", False, L=120, W=70, T=8, D=8)
                assert "Injected" in failure["error"] and failure["mutation_outcome"] == "rolled_back", failure
            assert call("read") == before and doc.Objects == objects
            assert list(doc.UndoNames) == history
            other = App.newDocument("Other")
            try:
                other.UndoMode = 1
                other.openTransaction("Prior edit")
                other.addObject("Part::Box", "UserBox")
                assert other.HasPendingTransaction
                denied = module.parameters(doc, "update", {"T": 9})
                results.append(denied)
                assert not denied["success"] and denied["mutation_outcome"] == "not_started"
                assert other.HasPendingTransaction and other.UserBox is not None
                assert module.parameters(doc, "read", {}) == before
                other.abortTransaction()
            finally:
                App.closeDocument(other.Name)
            doc.saveAs(str(path))
            (root / "reference.json").write_text(json.dumps({k: before[k] for k in (
                "schema", "bindings", "expressions", "values_mm", "centers_mm", "radius_mm")}))
        (root / (phase + ".json")).write_text(json.dumps(results, indent=2))
    finally:
        App.closeDocument(doc.Name)
    print("NATIVE_PARAMETERS_OK", phase)


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR), PHASE)
