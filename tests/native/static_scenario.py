"""FC-22 native snapshot, refusal and (where configured) solver checks."""

import os
import runpy
import sys
from pathlib import Path

import FreeCAD as App
import Part  # noqa: F401

sys.path.insert(0, globals()["ADDON_PATH"])
from rpc_server import static_study as static

root = Path(globals()["OUTPUT_DIR"]).resolve()
study = static.StaticStudy()
doc = App.newDocument("Static")
box = doc.addObject("Part::Box", "Box")
box.Length = 100
box.Width = box.Height = 10
doc.recompute()
spec = runpy.run_path(str(Path(__file__).with_name("static_cases.py")))[
    "specification"
]("B2")
opts = {
    "doc_name": doc.Name,
    "obj_name": box.Name,
    "spec": spec,
    "run_id": "B2",
    "output_dir": str(root),
}


def operation(action: str) -> dict:
    return study.operation(App, (root,), "static_" + action, opts)


try:
    obj, raw, inputs = static.snapshot(App, opts)
    assert obj is box and all(abs(a - 100) < 1e-8 for a in inputs["areas_mm2"]) and raw
    assert study.operation(App, (), "static_start", opts)["code"] == "OUTPUT_DIR"
    original = static.binary
    static.binary = lambda directory, name: root / "absent"
    assert operation("start")["code"] == "MISSING_SOLVER" and study.job is None
    static.binary = original
    # Some 26.3 distributions ship an unloadable Gmsh. Use an explicit verified
    # path there. FreeCAD 1.1.4 exercises the full solve with its own bundle.
    if os.environ.get("FREECAD_STATIC_GMSH") or App.Version()[:2] == ["1", "1"]:
        assert operation("start")["success"]
        study.job.thread.join(90)
        result = operation("inspect")
        assert result["success"] and result["suitable_for_comparison"], result
        assert abs(result["levels"][-1]["interior_axial_mpa"] - 10) < 0.1
        spec["material"]["young_mpa"] = 100000
        assert operation("inspect")["code"] == "STALE_RESULT"
        spec["material"]["young_mpa"] = 200000
        assert operation("inspect")["success"]
        field = Path(result["directory"]) / "3/solid.frd"
        field.write_bytes(b"corrupt")
        assert operation("inspect")["code"] == "STALE_RESULT"
        print("STATIC_FIELDS_OK")
    print("NATIVE_STATIC_OK")
finally:
    App.closeDocument(doc.Name)
