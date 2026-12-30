"""Issue and verify associative drawing snapshots from saved FreeCAD revisions."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import time
from typing import Any
from xml.etree import ElementTree

from .measurements import _shape
from .sheet_layout import DIRECTIONS, SheetError, plan, render

FILES = ("sheet.FCStd", "sheet.pdf", "sheet.svg", "template.svg", "bindings.json")


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def clean(x: float) -> float:
    return round(x, 6)


def measure(app: Any, doc: Any, profile: str) -> tuple:
    import Part

    if profile == "A3":
        from . import spatial

        recipe = json.loads(doc.SpatialRoot.SpatialRecipe)
        objects = spatial.check_tree(doc, recipe)
        result = spatial.solve(app, doc, recipe, False, objects)
        if not result["interference_free"] or len(result["instances"]) != 4:
            raise ValueError("Expected the interference-free bearing assembly.")
        items = result["instances"]
        shapes = [_shape(doc, r["object_name"], "world") for r in items]
        if len(result["bom"]) != 4:
            raise ValueError("A3 requires four distinct component rows.")
        bbox = Part.makeCompound(shapes).optimalBoundingBox(False, False)
        return shapes, bbox, {}, [], result
    shape = _shape(doc, "Body", "world")
    if len(shape.Solids) != 1:
        raise ValueError("Select one solid Body.")
    box = shape.optimalBoundingBox(False, False)
    holes = []
    for face in shape.Faces:
        surf = face.Surface
        if not isinstance(surf, Part.Cylinder) or abs(surf.Axis.z) < 0.999999:
            continue
        x, y = surf.Center.x, surf.Center.y
        if abs(face.ParameterRange[1] - face.ParameterRange[0] - math.tau) > 1e-5:
            continue
        line = Part.makeLine(
            app.Vector(x, y, box.ZMin - 1), app.Vector(x, y, box.ZMax + 1)
        )
        if line.distToShape(shape)[0] < surf.Radius - 1e-5:
            continue
        holes.append([clean(x), clean(y), clean(2 * surf.Radius)])
    holes.sort(key=lambda h: (h[0] > box.Center.x, h[1] > box.Center.y, *h))
    size = [clean(n) for n in (box.XLength, box.YLength, box.ZLength)]
    values = dict(zip(("Length", "Width", "Thickness"), size))
    if profile == "P3":
        if len(holes) != 4 or len({h[2] for h in holes}) != 1:
            raise SheetError(
                "LOST_REFERENCE",
                "Expected four equal through holes.",
                lost=["Diameter", "Hole coordinates"],
                candidates=holes,
            )
        if any(abs(q) > 1e-5 for q in (box.XMin, box.YMin, box.ZMin)):
            raise ValueError("P3 origin mismatch.")
        expected = Part.makeBox(*size)
        for x, y, d in holes:
            expected = expected.cut(
                Part.makeCylinder(d / 2, size[2], app.Vector(x, y, 0))
            )
        if expected.cut(shape).Volume + shape.cut(expected).Volume > 1e-5:
            raise ValueError("Expected a four-hole plate.")
        values["Ø through"] = holes[0][2]
        for i, (x, y, _) in enumerate(holes, 1):
            values[f"H{i}  X"] = x
            values[f"H{i}  Y"] = y
    elif profile == "P5":
        if (
            len({d for x, y, d in holes if x or y}) != 1
            or len(holes) != 7
            or not any(x == y == 0 for x, y, _ in holes)
        ):
            raise ValueError("Expected a flange with a central through bore.")
        values["Ø bore"] = next(d for x, y, d in holes if x == y == 0)
        values["6 x Ø"] = max(d for x, y, d in holes if x or y)
    elif profile == "P6":
        if len(holes) != 5 or len({d for _, _, d in holes}) != 1:
            raise ValueError("Expected a five-hole bracket.")
        values["5 x Ø"] = holes[0][2]
    else:
        raise ValueError("Unknown drawing profile.")
    return [shape], box, values, holes, None


def anchors(holes: list, size: list) -> dict:
    # Offsets from adjacent datum edges survive a change in plate size.
    mapping = {}
    for i, (x, y, _) in enumerate(holes, 1):
        key = ("R" if x > size[0] / 2 else "L") + ("T" if y > size[1] / 2 else "B")
        if key in mapping:
            raise SheetError("LOST_REFERENCE", "Ambiguous hole quadrant.", lost=[key])
        mapping[key] = [clean(min(x, size[0] - x)), clean(min(y, size[1] - y))]
    return mapping


def section(app: Any, shape: Any, box: Any) -> dict:
    import Part

    z = (box.ZMax + box.ZMin) / 2
    axis = Part.makeLine(app.Vector(box.XMin - 1, 0, z), app.Vector(box.XMax + 1, 0, z))
    spans = sorted(
        [clean(e.BoundBox.XMin), clean(e.BoundBox.XMax)]
        for e in shape.common(axis).Edges
    )
    if (
        len(spans) != 4
        or abs(box.XMin + box.XMax) > 1e-5
        or abs(box.YMin + box.YMax) > 1e-5
    ):
        raise ValueError("A-A requires three through voids along the central diameter.")
    return dict(
        name="A-A", plane="Y=0", direction=[0, 1, 0], material_mm=spans, hatch_deg=45
    )


def describe(app: Any, doc: Any, options: dict, digest: str) -> tuple:
    profile = options["profile"]
    rev = options["revision"]
    if not isinstance(rev, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,24}", rev):
        raise ValueError("Invalid revision.")
    shapes, box, values, holes, report = measure(app, doc, profile)
    size = [clean(x) for x in (box.XLength, box.YLength, box.ZLength)]
    data = dict(
        profile=profile,
        revision=rev,
        source_sha256=digest,
        size_mm=size,
        dimensions_mm=values,
        holes_mm=holes,
        bom=[],
        callouts=[],
    )
    if profile == "P3":
        data["anchors"] = anchors(holes, size)
    if profile == "P5":
        data["section"] = section(app, shapes[0], box)
    layout = plan(data, options["paper"], options["main_view"], options.get("scale"))
    data["layout"] = layout
    if report:
        data["bom"] = report["bom"]
        v = layout["views"][-1]
        horizontal, vertical = {"Top": (0, 1), "Front": (0, 2), "Right": (1, 2)}[
            v["name"]
        ]
        for shape, item in zip(shapes, report["instances"]):
            (position,) = [
                i
                for i, row in enumerate(data["bom"], 1)
                if item["instance"] in row["instances"]
            ]
            # Anchor on the projected lower silhouette of each coaxial component.
            bounds = shape.optimalBoundingBox(False, False)
            point = list(bounds.Center)
            point[vertical] = bounds.YMin if vertical == 1 else bounds.ZMin
            if item["name"] == "Shaft":
                point[horizontal] = bounds.XMin
            elif item["name"] == "Housing":
                point[horizontal] = bounds.XMax
            offset = [
                clean((point[j] - box.Center[j]) * layout["scale"])
                for j in (horizontal, vertical)
            ]
            data["callouts"].append(
                dict(
                    position=position,
                    instance=item["instance"],
                    name=item["name"],
                    anchor_mm=[v["x"] + offset[0], v["y"] - offset[1]],
                )
            )
        data["callouts"].sort(key=lambda c: c["anchor_mm"][0])
        if len({c["anchor_mm"][0] for c in data["callouts"]}) != 4:
            raise ValueError("Expected the axial X assembly orientation.")
    svg, data["zones"] = render(data)
    return data, shapes, svg


def projections(app: Any, gui: Any, folder: Path, data: dict, shapes: list) -> None:
    import TechDraw  # noqa: F401
    import TechDrawGui
    import Part

    doc = app.newDocument()
    try:
        sources = []
        for shape in shapes:
            obj = doc.addObject("Part::Feature", "Source")
            obj.Shape = shape.copy()
            obj.Visibility = False
            sources.append(obj)
        page = doc.addObject("TechDraw::DrawPage", "Page")
        template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
        template.Template = str(folder / "template.svg")
        page.Template = template
        page.addProperty("App::PropertyString", "DrawingBindings", "Source")
        page.DrawingBindings = json.dumps(data, sort_keys=True)
        doc.recompute()
        gui.getDocument(doc.Name).getObject(page.Name).doubleClicked()
        views = []
        layout = data["layout"]
        for row in layout["views"]:
            name = row["name"]
            v = doc.addObject("TechDraw::DrawViewPart", "Projection")
            v.ViewObject.FaceTransparency = 100
            v.Label = name
            v.Source = sources
            if data["profile"] == "A3":
                v.HardHidden = True
            if name == "Front" and "section" in data:
                # A planar section of the actual BREP, viewed along +Y.
                plane = Part.makePlane(
                    2 * data["size_mm"][0],
                    data["size_mm"][2] + 2,
                    app.Vector(-data["size_mm"][0], 0, -1),
                    app.Vector(0, -1, 0),
                    app.Vector(1, 0, 0),
                )
                cut = doc.addObject("Part::Feature", "SectionAA")
                cut.Shape = shapes[0].common(plane)
                if len(cut.Shape.Faces) != 4:
                    raise ValueError("Invalid A-A section.")
                # The hatch is only defined for rectangular material intervals.
                for face, (lo, hi) in zip(
                    sorted(cut.Shape.Faces, key=lambda face: face.BoundBox.XMin),
                    data["section"]["material_mm"],
                ):
                    bounds = face.BoundBox
                    if (
                        abs(bounds.XMin - lo) > 1e-5
                        or abs(bounds.XMax - hi) > 1e-5
                        or abs(face.Area - (hi - lo) * data["size_mm"][2]) > 1e-4
                    ):
                        raise ValueError("Unsupported section profile.")
                cut.Visibility = False
                v.Source = [cut]
                v.Label = "Section A-A"
            normal, axis = DIRECTIONS[name]
            v.Direction = app.Vector(*normal)
            v.XDirection = app.Vector(*axis)
            v.ScaleType = "Custom"
            v.Scale = layout["scale"]
            page.addView(v)
            v.X, v.Y = row["x"], layout["height"] - row["y"]
            views.append(v)
        doc.recompute()
        deadline = time.monotonic() + 15
        while not all(v.getVisibleEdges() for v in views):
            if time.monotonic() > deadline:
                raise RuntimeError("Projection timed out.")
            gui.updateGui()
            time.sleep(0.01)
        gui.updateGui()
        TechDrawGui.exportPageAsPdf(page, str(folder / "sheet.pdf"))
        TechDrawGui.exportPageAsSvg(page, str(folder / "sheet.svg"))
        doc.saveAs(str(folder / "sheet.FCStd"))
        if not (folder / "sheet.pdf").read_bytes().startswith(b"%PDF-"):
            raise ValueError("Invalid PDF.")
        ElementTree.parse(folder / "sheet.svg")
    finally:
        app.closeDocument(doc.Name)


def inside(value: str, roots: tuple) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("Expected an absolute project path.")
    path = path.resolve(strict=True)
    if not any(path.is_relative_to(r) for r in roots):
        raise ValueError("Outside project roots.")
    return path


def read(folder: Path) -> dict:
    if (folder / "manifest.json").is_symlink():
        raise ValueError("Invalid manifest path.")
    manifest = json.loads((folder / "manifest.json").read_bytes())
    for name in FILES:
        path = folder / name
        if path.is_symlink() or sha(path) != manifest["files"][name]:
            raise SheetError("DAMAGED_PACKAGE", f"Changed artifact: {name}")
    return json.loads((folder / "bindings.json").read_bytes())


def check_binding(data: dict, old: dict | None, confirm: dict | None) -> None:
    if old is not None and old["profile"] != data["profile"]:
        raise ValueError("Different source profile.")
    changes = {
        k: v
        for k, v in data.get("anchors", {}).items()
        if old and old["anchors"].get(k) != v
    }
    if changes and confirm != {
        "source_sha256": data["source_sha256"],
        "anchors": changes,
    }:
        raise SheetError(
            "LOST_REFERENCE",
            "Confirm replacement offsets measured from the adjacent edges.",
            lost=sorted(changes),
            candidate=dict(source_sha256=data["source_sha256"], anchors=changes),
        )
    if confirm and not changes:
        raise ValueError("Unexpected reassignment.")


def operation(app: Any, gui: Any, roots: tuple, action: str, opts: dict) -> dict:
    active = app.ActiveDocument
    opened = []
    output = None
    try:

        def load(path: Path) -> Any:
            if path.suffix.lower() != ".fcstd" or not path.is_file():
                raise ValueError("Expected a saved FCStd.")
            if any(
                d.FileName and Path(d.FileName).resolve() == path
                for d in app.listDocuments().values()
            ):
                raise ValueError("Close the saved input before publishing or checking.")
            doc = app.openDocument(str(path))
            opened.append(doc)
            doc.recompute()
            return doc

        folder = inside(opts["directory"], roots)
        source = inside(opts["source"], roots)
        rid = opts["issue_id"]
        if not folder.is_dir() or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", rid):
            raise ValueError("Invalid directory or issue ID.")
        target = folder / ("sheet-" + rid)
        verify = action == "sheet_verify"
        if target.is_symlink() or target.resolve().parent != folder:
            raise ValueError("Invalid package path.")
        if target.exists() and not verify:
            raise SheetError(
                "ALREADY_EXISTS", "Verify the existing issue before retrying."
            )
        prior = read(target) if verify else None
        options = dict(opts)
        if prior is not None:
            options.update(
                paper=prior["layout"]["paper"],
                main_view=prior["layout"]["main"],
                scale=prior["layout"]["scale"],
            )
        previous = opts.get("previous")
        old = read(inside(previous, roots)) if previous is not None else None
        if old and options["main_view"] == "Auto":
            options["main_view"] = old["layout"]["main"]
        digest = sha(source)
        if prior and prior["source_sha256"] != digest:
            raise SheetError("STALE_SOURCE", "Source file has changed.")
        data, shapes, svg = describe(app, load(source), options, digest)
        check_binding(data, old, opts.get("confirm"))
        if verify:
            if prior != data:
                raise SheetError(
                    "STALE_SOURCE", "Drawing differs from the requested revision."
                )
            sheet = load(target / "sheet.FCStd")
            if (
                json.loads(sheet.Page.DrawingBindings) != data
                or len(sheet.Page.Views) != 2
            ):
                raise ValueError("Drawing bindings changed.")
            for obj, row in zip(sheet.Page.Views, data["layout"]["views"]):
                normal, axis = DIRECTIONS[row["name"]]
                if (
                    math.dist(list(obj.Direction), normal) > 1e-6
                    or math.dist(list(obj.XDirection), axis) > 1e-6
                    or abs(obj.X.Value - row["x"]) > 1e-5
                    or abs(obj.Y.Value - data["layout"]["height"] + row["y"]) > 1e-5
                    or obj.Label
                    != (
                        "Section A-A"
                        if row["name"] == "Front" and "section" in data
                        else row["name"]
                    )
                    or abs(float(obj.Scale) - data["layout"]["scale"]) > 1e-7
                ):
                    raise ValueError("Projection mismatch.")
        else:
            output = Path(tempfile.mkdtemp(dir=folder, prefix=".draft-"))
            (output / "template.svg").write_text(svg, encoding="utf-8")
            (output / "bindings.json").write_text(
                json.dumps(data, indent=2), encoding="utf-8"
            )
            projections(app, gui, output, data, shapes)
            manifest = dict(
                files={name: sha(output / name) for name in FILES},
                previous_source=old["source_sha256"] if old else None,
                confirmed=opts.get("confirm"),
            )
            (output / "manifest.json").write_text(
                json.dumps(manifest, indent=2), encoding="utf-8"
            )
        if sha(source) != digest:
            raise SheetError("STALE_SOURCE", "Source changed during issue.")
        if output:
            output.rename(target)
            output = None
        return dict(
            success=True,
            ready=True,
            directory=str(target),
            sheet=data,
            mutation_outcome="verified" if verify else "published",
        )
    except Exception as exc:
        return dict(
            success=False,
            ready=False,
            error=str(exc),
            code=getattr(exc, "code", "SHEET_ERROR"),
            mutation_outcome="not_started" if not output else "unpublished",
            **getattr(exc, "details", {}),
        )
    finally:
        if output:
            shutil.rmtree(output, ignore_errors=True)
        for doc in reversed(opened):
            app.closeDocument(doc.Name)
        if active:
            app.setActiveDocument(active.Name)
