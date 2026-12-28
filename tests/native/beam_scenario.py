"""Exercise genuine CalculiX success, failure and cancellation in FreeCADCmd."""
from pathlib import Path
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server import beam

doc = App.newDocument("Beam")
box = doc.addObject("Part::Box", "Box")
box.Length = 200
box.Width = box.Height = 10
doc.recompute()
study = beam.BeamStudy()
root = Path(tempfile.mkdtemp()).resolve()
opts = dict(doc_name=doc.Name, obj_name=box.Name, load="10 N", fixed_face="X_MIN",
            young_mpa=200000, poisson=.3, refinement=2, output_dir=str(root))


def start():
    run = study.operation(App, (root,), "start", opts)
    assert run["success"], run
    return dict(run_id=run["run_id"])


def inspect(key):
    study.job.thread.join(30)
    assert not study.job.thread.is_alive()
    return study.operation(App, (root,), "inspect", key)


first = inspect(start())
assert first["success"] and abs(first["mean_tip_z_mm"]+.16) < .008, first
key = start()
second = inspect(key)
assert second["input_sha256"] == first["input_sha256"]
assert second["mean_tip_z_mm"] == first["mean_tip_z_mm"]
assert len(doc.Objects) == 1
box.Width = 11
doc.recompute()
assert inspect(key)["code"] == "STALE_RESULT"
box.Width = 10
doc.recompute()
original = beam.deck


def broken(folder, params):
    info = original(folder, params)
    (folder/"beam.inp").write_text("*NODE\ninvalid\n")
    return info


beam.deck = broken
failed = inspect(start())
assert failed["code"] == "SOLVER_ERROR" and "mean_tip_z_mm" not in failed, failed
beam.deck = original
opts["refinement"] = 6
key = start()
assert study.operation(App, (root,), "start", opts)["code"] == "BUSY"
study.operation(App, (root,), "cancel", key)
assert inspect(key)["code"] == "INTERRUPTED"
App.closeDocument(doc.Name)
print("NATIVE_BEAM_OK")
