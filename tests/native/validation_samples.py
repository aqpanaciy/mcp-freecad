"""Produce independent defect fixtures and two released FC-06 plates."""
from pathlib import Path
import sys

import FreeCAD as App
import Part


def samples(root: Path, specs: dict[str, dict]) -> None:
    from rpc_server.design import design
    for name, spec in specs.items():
        doc = App.newDocument(name)
        doc.UndoMode = 1
        result = design(doc, "plate", {"values": spec})
        assert result["success"], result
        doc.saveAs(str(root / (name + ".FCStd")))
        doc.Body.Shape.exportStep(str(root / (name + ".step")))
        App.closeDocument(doc.Name)

    def defect(name: str) -> None:
        doc = App.openDocument(str(root / "P1.FCStd"))
        if name == "marker":
            doc.PlateParams.PlateBody = "Other"
        elif name == "unbound":
            doc.BaseSketch.setExpression("Constraints[11]", None)
        elif name == "extra":
            doc.addObject("PartDesign::Body", "Extra").newObject("PartDesign::AdditiveBox", "Box")
        elif name == "shifted":
            doc.HoleSketch.setExpression("Constraints[0]", "PlateParams.DimE + 1 mm")
        elif name == "thick":
            doc.PlateParams.DimT = 6
        elif name == "three":
            doc.HoleSketch.delGeometry(3)
        doc.recompute()
        assert doc.Body.Shape.isValid()
        doc.saveAs(str(root / (name + ".FCStd")))
        if name == "shifted":
            doc.Body.Shape.exportStep(str(root / "shifted.step"))
        App.closeDocument(doc.Name)

    for name in ("marker", "unbound", "extra", "shifted", "thick", "three"):
        defect(name)
    original = Part.read(str(root / "P1.step"))
    extra = Part.makeBox(.1, .1, 6, App.Vector(70, 30, -.5))
    original.cut(extra).exportStep(str(root / "square.step"))
    plate = Part.makeBox(100, 60, 5)
    for x, y in ((10, 10), (90, 10), (90, 50), (10, 50)):
        plate = plate.cut(Part.makeCylinder(3, 4 if x == y else 7, App.Vector(x, y, -1)))
    plate.exportStep(str(root / "blind.step"))
    print("SAMPLES_READY")


if "ADDON_PATH" in globals():
    sys.path.insert(0, ADDON_PATH)
    samples(Path(OUTPUT_DIR), SPECS)
