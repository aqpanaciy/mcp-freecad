"""Native FC-08 catalog acceptance across independent FreeCAD processes."""
import hashlib
import json
import math
from pathlib import Path
import runpy
import shutil
import sys
from unittest.mock import patch

import FreeCAD as App
import Part


def run(root: Path, phase: str, generator: str) -> None:
    from rpc_server.catalog import catalog

    kit = root / "kit"
    moved = root / "relocated"
    assembly = root / "A1.FCStd"
    evidence = []
    if phase == "create":
        build = runpy.run_path(generator)["build"]
        build(kit)
        build(root / "later", "2")
    elif phase == "insert":
        dimensions = {"SHAFT-10X40": (10, 0, 40), "SHAFT-12X50": (12, 0, 50),
                      "BUSHING-20X30": (20, 10.2, 30), "BUSHING-24X36": (24, 12.2, 36),
                      "WASHER-20X2": (20, 10.2, 2), "WASHER-24X3": (24, 12.2, 3)}
        items = json.loads((kit / "manifest.json").read_text())["items"]
        assert {i["sku"] for i in items} == set(dimensions)
        for i in items:
            outer, bore, length = dimensions[i["sku"]]
            source = kit / i["file"]
            doc = App.openDocument(str(source))
            doc.recompute()
            shape = doc.Component.Shape
            assert len(doc.Objects) == 1 and len(shape.Solids) == 1 and shape.isValid()
            assert doc.License == "MIT"
            box = shape.optimalBoundingBox(False)
            assert math.dist([box.XLength, box.YLength, box.ZLength], [outer, outer, length]) < 1e-4
            assert math.isclose(shape.Volume, math.pi*(outer**2-bore**2)*length/4, rel_tol=1e-6)
            diameters = sorted(round(f.Surface.Radius*2, 6) for f in shape.Faces
                               if isinstance(f.Surface, Part.Cylinder))
            assert diameters == ([bore, outer] if bore else [outer])
            if bore:
                axis = Part.makeLine(App.Vector(0, 0, -1), App.Vector(0, 0, length+1))
                assert abs(axis.distToShape(shape)[0] - bore/2) < 1e-4
            evidence.append(dict(sku=i["sku"], diameters=diameters, length=box.ZLength, volume=shape.Volume))
            App.closeDocument(doc.Name)
        doc = App.newDocument("A1")
        doc.UndoMode = 1
        for sku, z in (("SHAFT-10X40", 0), ("BUSHING-20X30", 5), ("WASHER-20X2", 3), ("WASHER-20X2", 35)):
            item = next(i for i in items if i["sku"] == sku)
            opts = dict(doc_name=doc.Name, catalog_dir=str(kit), sku=sku, revision="1",
                        sha256=item["sha256"], position_mm=[0, 0, z])
            result = catalog(App, None, (root,), "insert", opts)
            assert result["success"], result
            evidence.append(result)
        first, second = doc.Objects[-2:]
        assert first.CatalogInstance != second.CatalogInstance and first.CatalogSpec == second.CatalogSpec
        first.Placement = App.Placement(App.Vector(0, 0, 1), App.Rotation())
        assert second.Placement.Base.z == 35
        first.Placement = App.Placement(App.Vector(0, 0, 3), App.Rotation())
        doc.recompute()
        before = list(doc.Objects)
        with patch.object(App, "Placement", side_effect=ValueError("injected placement failure")):
            failed = catalog(App, None, (root,), "insert", opts)
            assert failed["mutation_outcome"] == "rolled_back" and before == doc.Objects, failed
            evidence.append(failed)
        assert not doc.HasPendingTransaction
        doc.saveAs(str(assembly))
        App.closeDocument(doc.Name)
        for i in items:
            assert hashlib.sha256((kit / i["file"]).read_bytes()).hexdigest() == i["sha256"]
        kit.rename(moved)
        later = root / "later"
        data = json.loads((moved / "manifest.json").read_text())
        newer = json.loads((later / "manifest.json").read_text())["items"]
        for i in newer:
            shutil.copyfile(later / i["file"], moved / i["file"])
        data["items"] += newer
        (moved / "manifest.json").write_text(json.dumps(data))
    else:
        doc = App.openDocument(str(assembly))
        doc.UndoMode = 1
        doc.recompute()
        opts = dict(doc_name=doc.Name, catalog_dir=str(moved))
        for incomplete in (kit, root):
            failed = catalog(App, None, (root,), "audit", dict(opts, catalog_dir=str(incomplete)))
            assert not failed["success"] and len(failed["links"]) == 4 and failed["manifest_error"]
            assert not any(link["resolved"] for link in failed["links"])
            evidence.append(failed)
        links = catalog(App, None, (root,), "audit", opts)
        assert links["success"] and len(links["links"]) == 4, links
        evidence.append(links)
        old = json.loads((root / "insert.json").read_text())[6:10]
        for row, original in zip(links["links"], old):
            assert all(row[k] == original[k] for k in ("instance", "sku", "revision", "sha256", "position_mm"))
        pin = dict(opts, sku="WASHER-20X2")
        matches = catalog(App, None, (root,), "search", pin)
        assert matches["match"] == "ambiguous" and len(matches["items"]) == 2
        evidence.append(matches)
        unique = catalog(App, None, (root,), "search", dict(pin, revision="1"))
        assert unique["match"] == "unique" and len(unique["items"]) == 1
        washer = unique["items"][0]
        source = moved / washer["file"]
        broken = root / "broken"
        shutil.copytree(moved, broken)
        target = broken / source.name
        target.rename(broken / "absent")
        pin.update(catalog_dir=str(broken), revision="1", sha256=washer["sha256"], position_mm=[0, 0, 0])
        before = list(doc.Objects)
        for missing in (True, False):
            if not missing:
                shutil.copyfile(moved / "WASHER-20X2-r2.FCStd", target)
            failure = catalog(App, None, (root,), "insert", pin)
            assert not failure["success"] and failure["sku"] == pin["sku"] and failure["revision"] == "1"
            assert failure["mutation_outcome"] == "not_started" and doc.Objects == before
            audit = catalog(App, None, (root,), "audit", pin)
            assert not audit["success"] and sum(not row["resolved"] for row in audit["links"]) == 2
            evidence.extend([failure, audit])
        App.closeDocument(doc.Name)
    (root / f"{phase}.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print("CATALOG_OK", phase)


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR), PHASE, GENERATOR)
