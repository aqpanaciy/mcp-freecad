"""Create the original, simplified FC-08 kit in a new directory using FreeCADCmd."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

import FreeCAD as App
import Part


def build(root: Path, revision: str = "1") -> None:
    if not revision.isdecimal():
        raise ValueError("Expected a numeric revision.")
    if root.exists():
        raise FileExistsError(root)
    items = []
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        folder = Path(tmp) / "kit"
        folder.mkdir()
        license_file = Path(__file__).resolve().parents[1] / "LICENSE"
        (folder / "LICENSE").write_bytes(license_file.read_bytes())
        for family, outer, bore, length in (
            ("shaft", 10, 0, 40), ("shaft", 12, 0, 50),
            ("bushing", 20, 10.2, 30), ("bushing", 24, 12.2, 36),
            ("washer", 20, 10.2, 2), ("washer", 24, 12.2, 3),
        ):
            sku = f"{family.upper()}-{outer}X{length}"
            entry = dict(sku=sku, revision=revision, family=family, unit="mm",
                         dimensions=dict(outer=outer, bore=bore, length=length),
                         material="Steel (unspecified grade)", source="freecad-mcp / FC-08",
                         terms="MIT; simplified model, no standard compliance claimed",
                         mates=dict(start=[0, 0, 0], end=[0, 0, length], axis=[0, 0, 1]))
            path = folder / f"{sku}-r{revision}.FCStd"
            doc = App.newDocument("CatalogSource")
            try:
                doc.License = "MIT"
                doc.LicenseURL = "https://opensource.org/license/mit"
                shape = Part.makeCylinder(outer/2, length)
                if bore:
                    shape = shape.cut(Part.makeCylinder(bore/2, length))
                obj = doc.addObject("Part::Feature", "Component")
                obj.Label = sku
                obj.addProperty("App::PropertyString", "CatalogSpec", "Catalog")
                obj.CatalogSpec = json.dumps(entry, sort_keys=True)
                obj.Shape = shape
                doc.recompute()
                if not shape.isValid() or len(shape.Solids) != 1:
                    raise ValueError(sku)
                doc.saveAs(str(path))
            finally:
                App.closeDocument(doc.Name)
            items.append(dict(entry, file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        (folder / "manifest.json").write_text(json.dumps(dict(schema=1, items=items), indent=2), encoding="utf-8")
        folder.rename(root)
    print("CATALOG_READY", root)


if "FC08_OUTPUT" in os.environ:
    build(Path(os.environ["FC08_OUTPUT"]), os.environ.get("FC08_REVISION", "1"))
