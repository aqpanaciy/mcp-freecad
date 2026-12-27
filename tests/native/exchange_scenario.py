"""Exercise file exchange across independent FreeCADCmd processes."""
import math
from pathlib import Path
import sys
from zipfile import ZipFile
from typing import Any

import FreeCAD as App
import Mesh


def run(root: Path, phase: str) -> None:
    from rpc_server.exchange import exchange

    def call(operation: str, filename: str, **kwargs: Any) -> dict:
        return exchange(App, None, (root,), operation, dict(path=str(root / filename), **kwargs))

    if phase == "write":
        doc = App.newDocument("Source")
        try:
            b = doc.addObject("Part::Box", "Block")
            b.Length, b.Width, b.Height = 20, 10, 3
            b.Placement = App.Placement(App.Vector(30, 40, 0), App.Rotation(App.Vector(0, 0, 1), 90))
            c = doc.addObject("Part::Cylinder", "Round")
            c.Radius, c.Height = 10, 20
            doc.recompute()
            options = dict(doc_name=doc.Name, overwrite=False)
            for op, path, extra in (
                ("save_document_copy", "Две детали.FCStd", {}),
                ("export_step", "selected.stp", {"obj_name": "Block"}),
                ("export_stl", "round.stl", {"obj_name": "Round", "linear_deflection_mm": 0.01}),
            ):
                result = call(op, path, **options, **extra)
                assert result["success"], result
                before = (root / path).read_bytes()
                assert not call(op, path, **options, **extra)["success"]
                assert before == (root / path).read_bytes()
            assert not doc.FileName
        finally:
            App.closeDocument(doc.Name)
    else:
        with ZipFile(root / "Две детали.FCStd") as src, ZipFile(root / "missing.FCStd", "w") as dst:
            for entry in src.namelist():
                if not entry.endswith(".brp"):
                    dst.writestr(entry, src.read(entry))
        before = set(App.listDocuments())
        failure = call("open_document", "missing.FCStd")
        assert not failure["success"] and failure["mutation_outcome"] == "not_started", failure
        with ZipFile(root / "Две детали.FCStd") as src, ZipFile(root / "corrupt.FCStd", "w") as dst:
            for entry in src.namelist():
                dst.writestr(entry, b"broken" if entry.endswith(".brp") else src.read(entry))
        failure = call("open_document", "corrupt.FCStd")
        assert not failure["success"] and failure["mutation_outcome"] == "rolled_back", failure
        (root / "broken.step").write_bytes((root / "selected.stp").read_bytes()[:-30])
        assert not call("import_step", "broken.step")["success"]
        assert set(App.listDocuments()) == before
        opened = call("open_document", "Две детали.FCStd")
        assert opened["success"], opened
        doc = App.getDocument(opened["document_name"])
        try:
            assert [(o.Name, o.TypeId) for o in doc.Objects] == [("Block", "Part::Box"), ("Round", "Part::Cylinder")]
            assert math.isclose(doc.Block.Shape.Volume, 600, rel_tol=1e-6)
            assert math.isclose(doc.Round.Shape.Volume, 2000 * math.pi, rel_tol=1e-6)
        finally:
            App.closeDocument(doc.Name)
        result = call("import_step", "selected.stp")
        assert result["success"], result
        doc = App.getDocument(result["document_name"])
        try:
            shape = doc.getObject(result["object_name"]).Shape
            assert len(shape.Solids) == 1 and math.isclose(shape.Volume, 600, rel_tol=1e-5)
            b = shape.optimalBoundingBox(False)
            assert all(abs(a - v) < 0.001 for a, v in zip(
                (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax), (20, 40, 0, 30, 60, 3)))
        finally:
            App.closeDocument(doc.Name)
        mesh = Mesh.Mesh(str(root / "round.stl"))
        assert mesh.CountFacets and mesh.isSolid() and math.isclose(mesh.Volume, 2000 * math.pi, rel_tol=0.005)
        assert all(abs(v - 20) < 0.05 for v in (mesh.BoundBox.XLength, mesh.BoundBox.YLength, mesh.BoundBox.ZLength))
    print("NATIVE_EXCHANGE_OK", phase)


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    run(Path(OUTPUT_DIR), PHASE)
