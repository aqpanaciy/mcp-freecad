"""Native assembly acceptance with fresh documents for creation, relocation and repair."""
import csv
import io
import json
import math
from pathlib import Path
import runpy
import shutil
import sys
from unittest.mock import patch

import FreeCAD as App
import Assembly  # noqa: F401
import JointObject


def verify(report: dict, names: list[str]) -> None:
    assert report["success"] and report["interference_free"], report
    assert len(report["pairs"]) == 6 and all(0 <= p["common_mm3"] <= 1e-4 for p in report["pairs"])
    assert report["solver"]["dof"] == 3 and not report["solver"]["conflicts"]
    for row, limits in zip(report["instances"], ([0, 40], [5, 35], [3, 5], [35, 37]), strict=True):
        assert math.dist(row["z_mm"], limits) < 1e-4 and math.hypot(*row["position_mm"][:2]) < 1e-4
    pairs = {frozenset(p["objects"]): p for p in report["pairs"]}
    fit = pairs[frozenset(names[:2])]
    for key, expected in (("radial_clearance_mm", .1), ("diametral_clearance_mm", .2), ("distance_mm", .1)):
        assert abs(fit[key] - expected) < 1e-4
    for ring in names[2:]:
        assert pairs[frozenset([names[1], ring])]["state"] == "contact"
    assert len(report["bom"]) == 3 and sorted(i["quantity"] for i in report["bom"]) == [1, 1, 2]
    assert [int(r["quantity"]) for r in csv.DictReader(io.StringIO(report["bom_csv"]))] == [1, 1, 2]


def run(root: Path, phase: str, generator: str) -> None:
    from rpc_server import assembly, catalog
    kit = root / "catalog"
    path = root / "A1.FCStd"
    evidence = {}
    if phase == "create":
        build = runpy.run_path(generator)["build"]
        build(kit)
        build(root / "later", "2")
        doc = App.newDocument("Stack")
    else:
        path = root / "moved" / ("Defect.FCStd" if phase == "repair" else "A1.FCStd")
        kit = path.parent / "catalog"
        doc = App.openDocument(str(path))
    doc.UndoMode = 1

    def call(action: str, key: str, ok: bool = True, **kwargs: object) -> dict:
        result = assembly.assembly_operation(App, None, (root,), action, dict(doc_name=doc.Name, **kwargs))
        evidence[key] = result
        assert result["success"] == ok, (key, result)
        assert not doc.HasPendingTransaction
        return result

    try:
        if phase == "create":
            for sku in ("SHAFT-10X40", "BUSHING-20X30", "WASHER-20X2", "WASHER-20X2"):
                item = next(i for i in catalog.manifest(kit) if i["sku"] == sku)
                result = catalog.catalog(App, None, (root,), "insert",
                                         dict(item, catalog_dir=str(kit), doc_name=doc.Name, position_mm=[0, 0, 0]))
                assert result["success"], result
        names = list(assembly.parts(doc))
        shaft, sleeve, lower, upper = names
        if phase == "create":
            opts = dict(shaft=shaft, offsets_mm={sleeve: 5, lower: 3, upper: 35})
            call("create", "missing", False, shaft=shaft, offsets_mm={})
            with patch.object(assembly, "report", side_effect=ValueError("injected")):
                assert call("create", "rollback", False, **opts)["mutation_outcome"] == "rolled_back"
            result = call("create", "created", **opts)
            verify(result, names)
            doc.saveAs(str(path))
            (root / "bom.csv").write_text(result["bom_csv"], encoding="utf-8")
            (root / "bom.json").write_text(json.dumps(result["bom"], indent=2))
        elif phase == "read":
            verify(call("inspect", "opened"), names)
            links = catalog.audit(doc, (root,), str(kit))
            assert links["success"] and len(links["links"]) == 4
            evidence["links"] = links
            for name in names[1:]:
                obj = doc.getObject(name)
                obj.Placement = App.Placement(App.Vector(.2, .1, 12), App.Rotation(App.Vector(1, 0, 0), 2))
                verify(call("solve", "perturbed_" + name), names)
            moved = call("joint", "axial", component=lower, enabled=True, radial_mm=0, offset_mm=2)
            assert math.dist(moved["instances"][2]["z_mm"], [2, 4]) < 1e-4
            verify(call("joint", "reset", component=lower, enabled=True, radial_mm=0, offset_mm=3), names)
            with patch.object(assembly, "report", side_effect=ValueError("injected")):
                for action, opts in (("solve", {}), ("joint", dict(component=sleeve, enabled=False, radial_mm=.3))):
                    failed = call(action, action + "_rollback", False, **opts)
                    assert failed["mutation_outcome"] == "rolled_back", failed
            verify(call("inspect", "restored"), names)
            outside = call("joint", "outside", component=sleeve, enabled=False, radial_mm=30)
            fit = outside["pairs"][0]
            assert fit["state"] == "clear" and "minimum_radial_gap_mm" not in fit
            result = call("joint", "shifted", component=sleeve, enabled=False, radial_mm=.3)
            collisions = [p for p in result["pairs"] if p["state"] == "penetration"]
            assert len(collisions) == 1 and set(collisions[0]["objects"]) == {shaft, sleeve}
            assert collisions[0]["common_mm3"] > 0
            assert abs(collisions[0]["minimum_radial_gap_mm"] + .2) < 1e-4
            doc.saveAs(str(path.parent / "Defect.FCStd"))
        else:
            assert not call("inspect", "defect")["interference_free"]
            verify(call("joint", "repaired", component=sleeve, enabled=True, radial_mm=0), names)
            original = call("inspect", "before")
            spec = dict(component=sleeve, catalog_dir=str(root / "later"))
            for sku in ("BUSHING-24X36", "BUSHING-20X30"):
                item = next(i for i in catalog.manifest(root / "later") if i["sku"] == sku)
                opts = dict(spec, sku=sku, revision="2", sha256=item["sha256"])
                if sku == "BUSHING-24X36":
                    call("replace", "incompatible", False, **opts)
                else:
                    with patch.object(assembly, "report", side_effect=ValueError("injected")):
                        assert call("replace", "rollback", False, **opts)["mutation_outcome"] == "rolled_back"
                assert call("inspect", "after_failure") == original
            changed = call("replace", "updated", **opts)
            verify(changed, names)
            assert changed["bom"][0]["revision"] == "2"
            assert changed["instances"][1]["instance"] == original["instances"][1]["instance"]
            doc.saveAs(str(path.parent / "Updated.FCStd"))
            import Part
            ring = doc.getObject(sleeve)
            original_shape, placement = ring.Shape.copy(), ring.Placement
            ring.Shape = Part.makeCylinder(10, 30).cut(Part.makeCylinder(5.1, 30, App.Vector(.3, 0, 0)))
            ring.Placement = placement
            doc.recompute()
            assert "off-axis" in call("inspect", "eccentric_bore", False)["error"]
            ring.Shape = original_shape
            ring.Placement = placement
            doc.recompute()
            joint = doc.Joints.newObject("App::FeaturePython", "ConflictingOffset")
            JointObject.Joint(joint, JointObject.JointTypes.index("Revolute"))
            joint.Detach1 = joint.Detach2 = True
            joint.Reference1 = (doc.getObject(shaft), ["Face1", "Face1"])
            joint.Reference2 = (doc.getObject(sleeve), ["Face1", "Face1"])
            joint.Placement1 = App.Placement(App.Vector(0, 0, 8), App.Rotation())
            conflict = call("solve", "conflict", False)
            assert set(conflict["conflicts"]) == {"Mate_" + sleeve, joint.Name}
    finally:
        App.closeDocument(doc.Name)
    if phase == "create":
        moved = root / "moved"
        moved.mkdir()
        shutil.move(str(kit), moved)
        path.rename(moved / path.name)
    (root / f"{phase}.json").write_text(json.dumps(evidence, indent=2))
    print("ASSEMBLY_OK", phase)


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR), PHASE, GENERATOR)
