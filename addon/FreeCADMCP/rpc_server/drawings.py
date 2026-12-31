"""Revision-bound TechDraw sheets for the FC plate and shaft benchmarks."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import tempfile
import time
from typing import Any

PLATES = {"P1": (100, 60, 5, 6, 10), "P2": (120, 70, 8, 8, 10)}
ASSEMBLY = {"BUSHING-20X30": (1, [5]), "SHAFT-10X40": (1, [0]), "WASHER-20X2": (2, [3, 35])}


def profile(data: dict) -> bytes:
    """R2010 modelspace, millimetres. Keep all labels on the sheet."""
    x, y = data["size"][:2]
    lines = []

    def emit(*values: Any) -> None:
        lines.extend(map(str, values))

    emit(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1024", 9, "$INSUNITS", 70, 4,
         9, "$MEASUREMENT", 70, 1, 9, "$EXTMIN", 10, 0, 20, 0, 30, 0,
         9, "$EXTMAX", 10, x, 20, y, 30, 0, 0, "ENDSEC")
    emit(0, "SECTION", 2, "TABLES", 0, "TABLE", 2, "LAYER", 5, "A0", 100, "AcDbSymbolTable", 70, 3)
    for i, layer in enumerate(("0", "OUTLINE", "HOLES"), 1):
        emit(0, "LAYER", 5, f"A{i}", 330, "A0", 100, "AcDbSymbolTableRecord",
             100, "AcDbLayerTableRecord", 2, layer, 70, 0, 62, 4 if i == 3 else 7, 6, "Continuous")
    emit(0, "ENDTAB", 0, "ENDSEC", 0, "SECTION", 2, "ENTITIES")
    emit(0, "LWPOLYLINE", 5, "B0", 100, "AcDbEntity", 8, "OUTLINE", 100, "AcDbPolyline", 90, 4, 70, 1)
    for u, v in [(0, 0), (x, 0), (x, y), (0, y)]:
        emit(10, u, 20, v)
    for i, (u, v) in enumerate(data["centers"], 1):
        emit(0, "CIRCLE", 5, f"B{i}", 100, "AcDbEntity", 8, "HOLES", 100, "AcDbCircle",
             10, u, 20, v, 30, 0, 40, data["size"][3]/2)
    emit(0, "ENDSEC", 0, "EOF")
    return ("\r\n".join(lines)+"\r\n").encode("ascii")


def model(app: Any, doc: Any, revision: str) -> tuple[dict, list]:
    from rpc_server import assembly, parameters
    from rpc_server.measurements import _shape

    if doc.HasPendingTransaction or any("Invalid" in o.State for o in doc.Objects):
        raise ValueError("Finish edits and resolve invalid features first.")
    if revision in PLATES:
        values = parameters.snapshot(doc)["values_mm"]
        size = list(PLATES[revision])
        if [values[k] for k in "LWTDE"] != size:
            raise ValueError("Model dimensions disagree with the requested revision.")
        import Part
        length, width, thickness, diameter, margin = size
        centers = [[margin, margin], [length-margin, margin],
                   [length-margin, width-margin], [margin, width-margin]]
        shape = _shape(doc, "Body", "world")
        expected = Part.makeBox(length, width, thickness)
        for x, y in centers:
            expected = expected.cut(Part.makeCylinder(diameter/2, thickness, app.Vector(x, y, 0)))
        if (not shape.isValid() or len(shape.Faces) != 10 or
                shape.cut(expected).Volume + expected.cut(shape).Volume > 1e-6):
            raise ValueError("Solid differs from the specified four-hole profile.")
        return dict(revision=revision, size=size, centers=centers), [shape]
    if revision != "A1":
        raise ValueError("Expected P1, P2 or A1.")
    report = assembly.report(app, doc, assembly.parts(doc), None)
    rows = report["bom"]
    if (not report["interference_free"] or not all(j["enabled"] for j in report["joints"])
            or [r["sku"] for r in rows] != sorted(ASSEMBLY)):
        raise ValueError("Expected a complete interference-free A1 assembly.")
    for i, row in enumerate(rows, 1):
        qty, z = ASSEMBLY[row["sku"]]
        stations = sorted(o["position_mm"][2] for o in report["instances"] if o["sku"] == row["sku"])
        if row["revision"] != "1" or row["quantity"] != qty or math.dist(z, stations) > 1e-5:
            raise ValueError("Incorrect A1 component revision, count or placement.")
        row["position"] = i
    return dict(revision=revision, bom=rows), [
        _shape(doc, item["object_name"], "world") for item in report["instances"]]


def template(data: dict) -> str:
    """A4 landscape. Coordinates in paper mm measured from the top left."""
    rev = data["revision"]
    ink, accent = "#172f46", "#006e75"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" viewBox="0 0 297 210">']

    def label(x, y, value, size=4, color=ink):
        svg.append(f'<text x="{x}" y="{y}" font-family="Arial" font-size="{size}" fill="{color}">{value}</text>')

    def line(x, y, u, v, weight=.25):
        svg.append(f'<line x1="{x}" y1="{y}" x2="{u}" y2="{v}" stroke="{accent}" stroke-width="{weight}"/>')

    def dim(x, y, u, v, value, tx, ty):
        line(x, y, u, v)
        for a, b in [(x, y), (u, v)]:
            line(a-1.3, b+1.3, a+1.3, b-1.3, .45)
        label(tx, ty, value, 4.5, accent)

    label(13, 18, "SHAFT ASSEMBLY" if rev == "A1" else "MOUNTING PLATE", 7)
    label(251, 18, "REV   "+rev, 6, accent)
    line(13, 24, 284, 24, .65)
    line(13, 184, 284, 184, .65)
    label(13, 195, "FC   /   11", 4, accent)
    label(70, 195, "UNITS   mm")
    label(145, 195, "SCALE   3:1" if rev == "A1" else "SCALE   1:1")
    label(247, 195, "A4    /    01")
    if rev == "A1":
        # Side view at 3:1. Shaft extends 3 mm beyond the stack at both ends.
        for x, y, u, v, pos in [(97, 96, 123, 80, 1), (80, 44, 107, 34, 2),
                                  (43, 52, 22, 43, 3), (43, 148, 22, 158, 3)]:
            line(x, y, u, v, .4)
            svg.append(f'<circle cx="{u}" cy="{v}" r="5" fill="white" stroke="{accent}" stroke-width=".4"/>')
            label(u-1.3, v+1.6, pos, 4.5)
        label(49, 175, "SIDE   /   3:1", 3.8, accent)
        label(246, 109, "ISO   /   2:1", 3.8, accent)
        for y in [116, 130, 145, 160, 175]:
            line(141, y, 284, y)
        for x, title in zip([144, 164, 242, 267], ["POS", "COMPONENT", "REV", "QTY"]):
            label(x, 125, title, 3.6, accent)
        for i, row in enumerate(data["bom"]):
            for x, key in zip([146, 164, 245, 271], ["position", "sku", "revision", "quantity"]):
                label(x, 140+15*i, row[key])
    else:
        length, width, t, d, e = data["size"]
        x, y = 92-length/2, 88-width/2
        for a in (x, x+length):
            line(a, y-2, a, 34)
        dim(x, 37, x+length, 37, length, 88, 34)
        for b in (y, y+width):
            line(x-2, b, 15, b)
        dim(18, y, 18, y+width, width, 20, 90)
        for a in (153-t/2, 153+t/2):
            line(x+length+1, a, 164, a)
        dim(160, 153-t/2, 160, 153+t/2, t, 164, 154.5)
        label(x, 136, "TOP", 3.6, accent)
        label(x, 169, "FRONT", 3.6, accent)
        label(186, 36, "ISOMETRIC   /   1:2", 3.8, accent)
        label(186, 112, f"4 × Ø{d}   THROUGH", 5.2)
        line(186, 118, 284, 118)
        label(186, 128, "HOLE CENTERS   /   LOWER LEFT", 3.6, accent)
        label(186, 142, f"X     {e}   /   {length-e}", 4.5)
        label(235, 142, f"Y     {e}   /   {width-e}", 4.5)
        line(186, 151, 284, 151)
        label(186, 164, f"PLATE    {length} × {width} × {t}", 4.5)
    return "".join(svg)+"</svg>"


def draw(app: Any, gui: Any, folder: Path, data: dict, shapes: list) -> None:
    import TechDraw  # noqa: F401
    import TechDrawGui

    svg = folder/"sheet.svg"
    svg.write_text(template(data), encoding="utf-8")
    doc = app.newDocument()
    try:
        sources = []
        for shape in shapes:
            obj = doc.addObject("Part::Feature", "Snapshot")
            obj.Shape = shape.copy()
            sources.append(obj)
        page = doc.addObject("TechDraw::DrawPage", "Page")
        tpl = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
        tpl.Template = str(svg)
        page.Template = tpl
        doc.recompute()
        gui.getDocument(doc.Name).getObject(page.Name).doubleClicked()
        views = []

        def view(name, normal, axis, x, y, scale):
            v = doc.addObject("TechDraw::DrawViewPart", name)
            v.Source = sources
            v.Direction = app.Vector(*normal)
            v.XDirection = app.Vector(*axis)
            v.ScaleType = "Custom"
            v.Scale = scale
            page.addView(v)
            v.X, v.Y = x, 210-y
            views.append(v)

        if data["revision"] == "A1":
            view("Side", (0, -1, 0), (1, 0, 0), 70, 100, 3)
            view("Iso", (1, -1, 1), (1, 1, 0), 210, 70, 2)
        else:
            view("Top", (0, 0, 1), (1, 0, 0), 92, 88, 1)
            view("Front", (0, -1, 0), (1, 0, 0), 92, 153, 1)
            view("Iso", (1, -1, 1), (1, 1, 0), 232, 69, .5)
        doc.recompute()
        deadline = time.monotonic()+10
        while not all(v.getVisibleEdges() for v in views):
            if time.monotonic() > deadline:
                raise RuntimeError("TechDraw projections not ready.")
            gui.updateGui()
            time.sleep(.01)
        gui.updateGui()
        TechDrawGui.exportPageAsPdf(page, str(folder/"sheet.pdf"))
        doc.saveAs(str(folder/"sheet.FCStd"))
        if not (folder/"sheet.pdf").read_bytes().startswith(b"%PDF-"):
            raise ValueError("TechDraw PDF export failed.")
    finally:
        app.closeDocument(doc.Name)


def attachments(data: dict) -> dict[str, bytes]:
    if "bom" in data:
        return {"bom.json": json.dumps(data["bom"], indent=2, allow_nan=False).encode()}
    return {"plate.dxf": profile(data)}


def manifest(folder: Path, data: dict) -> dict:
    names = ["sheet.svg", "sheet.pdf", "sheet.FCStd", *attachments(data)]
    hashes = {}
    for name in names:
        file = folder/name
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 32*1024**2:
            raise ValueError(f"Invalid sheet file: {name}")
        hashes[name] = hashlib.sha256(file.read_bytes()).hexdigest()
    return dict(model=data, sha256=hashes)


def verify(folder: Path, data: dict) -> dict:
    current = manifest(folder, data)
    record = folder/"manifest.json"
    if record.is_symlink() or record.stat().st_size > 65536 or json.loads(record.read_bytes()) != current:
        raise ValueError("Drawing set changed or source revision mismatch.")
    expected = dict(attachments(data), **{"sheet.svg": template(data).encode()})
    for name, content in expected.items():
        if (folder/name).read_bytes() != content:
            raise ValueError(f"{name} disagrees with the source model.")
    return current


def drawing(app: Any, gui: Any, roots: tuple[Path, ...], action: str, opts: dict) -> dict:
    if action in ("eskd_publish", "eskd_verify"):
        from .eskd import operation as draft
        return draft(app, gui, roots, action, opts)
    if action in ("sheet_export", "sheet_verify"):
        from .model_sheet import operation
        return operation(app, gui, roots, action, opts)
    result = dict(success=False, mutation_outcome="not_started")
    try:
        path = Path(opts["directory"])
        if not path.is_absolute():
            raise ValueError("Expected an absolute directory.")
        path = path.resolve(strict=True)
        if not path.is_dir() or not any(path.is_relative_to(root) for root in roots):
            raise ValueError("Select a directory under configured project roots.")
        doc = app.listDocuments()[opts["doc_name"]]
        data, shapes = model(app, doc, opts["revision"])
        if action == "export":
            path = Path(tempfile.mkdtemp(prefix=data["revision"]+"-", dir=path))
            result.update(directory=str(path), mutation_outcome="partial_or_unknown")
            active = app.ActiveDocument
            try:
                draw(app, gui, path, data, shapes)
            finally:
                if active:
                    app.setActiveDocument(active.Name)
            if model(app, doc, opts["revision"])[0] != data:
                raise ValueError("Model changed during export.")
            for name, content in attachments(data).items():
                (path/name).write_bytes(content)
            record = manifest(path, data)
            (path/"manifest.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
            result["mutation_outcome"] = "published"
        elif action != "verify":
            raise ValueError("Expected export or verify.")
        result.update(verify(path, data), success=True, directory=str(path))
    except Exception as exc:
        result.update(code="DRAWING_ERROR", error=str(exc))
    return result
