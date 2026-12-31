"""Draft-only FC-24 training profile. No automatic engineering approval."""

from __future__ import annotations
from contextlib import ExitStack
from pathlib import Path
import json
import re
import tempfile
from typing import Any
from xml.etree import ElementTree as ET

from . import eskd_forms as forms
from . import model_sheet as sheets
from .sheet_layout import SheetError, DIRECTIONS

U1 = {
    "tolerance_mm": "0.2",
    "hole_field": "H7",
    "upper_mm": "0.015",
    "fit": "H7/g6",
    "ra_um": "3.2",
}
COMMON = {"organization", "designation", "name", "sheet", "sheets", "scale"}


def field(v: Any) -> bool:
    return isinstance(v, str) and v.isprintable() and v.strip() == v and bool(v)


def validate(profile: str, m: dict, revision: str) -> None:
    if profile not in ("P3", "A3") or not re.fullmatch(r"[A-Za-z0-9_-]{1,6}", revision):
        raise ValueError("Expected P3 or A3 and a short revision.")
    if not isinstance(m, dict):
        raise ValueError("Expected metadata object.")
    fields = COMMON | ({"material", *U1} if profile == "P3" else {"parts"})
    missing = sorted(
        k for k in fields if not m.get(k) or isinstance(m[k], str) and not m[k].strip()
    )
    if missing:
        raise SheetError(
            "MISSING_FIELDS", "Provide required metadata.", missing=missing
        )
    if set(m) != fields or any(
        not field(m[k]) for k in fields - {"sheet", "sheets", "parts"}
    ):
        raise ValueError(
            "Invalid metadata. Approval and signature fields are prohibited."
        )
    if any(type(m[k]) is not int or m[k] != 1 for k in ["sheet", "sheets"]):
        raise ValueError("Only sheet 1 of 1 is supported.")
    if m["scale"] != ("1:1" if profile == "P3" else "4:1"):
        raise SheetError("SCALE", "Scale differs from the training template.")
    if profile == "P3" and any(m[k] != v for k, v in U1.items()):
        raise SheetError(
            "TRAINING_BRIEF", "Only the U1 tolerance, fit and Ra are supported."
        )
    if profile == "A3" and not isinstance(m["parts"], dict):
        raise ValueError("Expected parts keyed by SKU@revision.")


def section(app: Any, shapes: list, box: Any, report: dict, m: dict) -> tuple:
    import Part

    origin = box.Center
    plane = Part.makePlane(
        60,
        60,
        app.Vector(origin.x - 30, origin.y, origin.z - 30),
        app.Vector(0, -1, 0),
        app.Vector(1, 0, 0),
    )
    rows = []
    leaders = []
    cuts = []
    hatches = []
    if {r["sku"] for r in report["bom"]} != {
        "Housing",
        "Shaft",
        "BEARING-10",
        "Spacer",
    }:
        raise ValueError("Expected the U1 bearing assembly.")
    for item, shape in zip(report["instances"], shapes):
        instance = item["instance"]
        (row,) = [r for r in report["bom"] if instance in r["instances"]]
        key = row["sku"] + "@" + row["revision"]
        info = m["parts"].get(key)
        if (
            not isinstance(info, list)
            or len(info) != 2
            or not all(field(v) for v in info)
        ):
            raise SheetError(
                "MISSING_FIELDS",
                "Supply designation and name.",
                missing=["parts." + key],
            )
        if row["quantity"] != 1 or len(row["instances"]) != 1:
            raise ValueError("Expected four single items.")
        rows.append(dict(row, designation=info[0], name=info[1]))
        cut = shape.common(plane)
        if not cut.Faces:
            raise ValueError("Empty longitudinal section.")
        cuts.append(cut)
        if row["sku"] != "Shaft":
            for region in cut.Faces:
                bounds = region.optimalBoundingBox(False, False)
                if abs(region.Area - bounds.XLength * bounds.ZLength) > 1e-5:
                    raise ValueError("Expected rectangular axial regions.")
                hatches.append(
                    dict(
                        left=round(205 + 4 * (bounds.XMin - origin.x), 6),
                        top=round(117 - 4 * (bounds.ZMax - origin.z), 6),
                        width=round(bounds.XLength * 4, 6),
                        height=round(bounds.ZLength * 4, 6),
                        reverse=row["sku"] == "Spacer",
                        step=4 if row["sku"] == "Housing" else 3,
                    )
                )
        face = min(cut.Faces, key=lambda f: f.CenterOfMass.z)
        point = face.CenterOfMass
        if not face.isInside(point, 1e-6, False):
            raise ValueError("Unsupported section face.")
        if row["sku"] == "Shaft":
            point.x = face.BoundBox.XMin + 2
        if row["sku"] == "Housing":
            point.x = face.BoundBox.XMax - 2
        if not face.isInside(point, 1e-6, False):
            raise ValueError("Leader outside section.")
        leaders.append(
            dict(
                instance=instance,
                x=round(205 + 4 * (point.x - origin.x), 6),
                y=round(117 - 4 * (point.z - origin.z), 6),
            )
        )
    rows.sort(key=lambda r: r["designation"])
    if (
        m["designation"] in [r["designation"] for r in rows]
        or len(set(r["designation"] for r in rows)) != 4
        or len(set(c["x"] for c in leaders)) != 4
    ):
        raise SheetError("POSITION", "Ambiguous designation or leader.")
    for c in leaders:
        (c["position"],) = [
            i for i, r in enumerate(rows, 1) if c["instance"] in r["instances"]
        ]
    return cuts, rows, leaders, hatches


def design(app: Any, doc: Any, opts: dict, digest: str) -> dict:
    k = opts["profile"]
    m = opts["metadata"]
    shapes, box, values, holes, report = sheets.measure(app, doc, k)
    d = dict(
        profile=k,
        revision=opts["revision"],
        metadata=m,
        source_sha256=digest,
        template=forms.VERSION,
        dimensions_mm=values,
        holes_mm=holes,
        approval="pending",
    )

    def layout(scale: int, views: list, width: int = 420) -> dict:
        return dict(
            width=width,
            height=297,
            scale=scale,
            views=[dict(name=n, x=x, y=y) for n, x, y in views],
        )

    if k == "P3":
        if [values[q] for q in ["Length", "Width", "Thickness"]] != [
            150,
            90,
            12,
        ] or holes != [[x, y, 8] for x in (15, 135) for y in (15, 75)]:
            raise SheetError(
                "TRAINING_BRIEF", "Expected the U1 plate and four measured holes."
            )
        d["layout"] = layout(1, [("Front", 205, 55), ("Top", 205, 140)])
        return {"drawing": (d, shapes, forms.part(d))}
    if [round(n, 6) for n in (box.XLength, box.YLength, box.ZLength)] != [40] * 3:
        raise ValueError("Expected the reference assembly.")
    cuts, d["rows"], d["leaders"], d["hatches"] = section(app, shapes, box, report, m)
    d["layout"] = layout(4, [("Front", 205, 117)])
    spec = dict(d, layout=layout(1, [], 210))
    return {
        "drawing": (d, cuts, forms.assembly_sheet(d)),
        "specification": (spec, [], forms.specification(spec)),
    }


def audit(path: Path, svg: str, views: tuple = ()) -> None:
    """Compare rendered template elements independently of manifest hashes."""
    expected = ET.fromstring(svg)
    root = ET.parse(path).getroot()
    if any(root.get(k) != expected.get(k) for k in ("width", "height")):
        raise SheetError("FRAME", "Wrong page dimensions.")
    exported = path.name == "sheet.svg"
    factor = 10 if exported else 1
    width = int(expected.get("width").removesuffix("mm"))
    if (
        root.tag != expected.tag
        or root.get("viewBox") != f"0 0 {width * factor} {297 * factor}"
    ):
        raise SheetError("SCALE", "Unexpected SVG viewport.")
    # Only the template group has an inline style in the two supported exporters.
    for node in root.iter():
        if (
            node.tag.endswith("}style")
            or {"display", "visibility", "opacity", "clip-path", "mask", "filter"}
            & node.attrib.keys()
        ):
            raise SheetError("FRAME", "Unexpected SVG visibility override.")
        if "style" in node.attrib and not (
            exported
            and node.get("id") == "template.svg"
            and node.get("style") == "stroke: none;"
        ):
            raise SheetError("FRAME", "Unexpected SVG style.")
    if "transform" in root.attrib or "style" in root.attrib:
        raise SheetError("FRAME", "Transformed SVG root.")
    if exported:
        groups = root.findall("./{*}g")
        if (
            len(groups) != 1
            or groups[0].get("id") != "Page"
            or any(k in groups[0].attrib for k in ("transform", "style"))
        ):
            raise SheetError("FRAME", "Unexpected page transformation.")
        page = groups[0]
        if [child.get("id") for child in page] != ["template.svg", "DrawingContent"]:
            raise SheetError("FRAME", "Unexpected page structure.")
        layer, content = page
        positions = {f"matrix(1,0,0,1,{v['x'] * 10},{v['y'] * 10})" for v in views}
        if (
            "transform" in content.attrib
            or {g.get("transform") for g in content} != positions
            or any("transform" in child.attrib for g in content for child in g)
        ):
            raise SheetError("FRAME", "Unexpected projection transform.")
        if (
            layer.get("style") != "stroke: none;"
            or layer.get("transform") != "scale(10.000000, 10.000000)"
        ):
            raise SheetError("FRAME", "Missing or transformed template.")
    else:
        layer = root
    for node in expected:
        key = node.get("id")
        if not key:
            continue
        matches = [e for e in layer if e.get("id") == key]
        if len(matches) != 1 or not (matches[0].text or "").strip() and node.text:
            raise SheetError("MISSING_FIELDS", f"Missing {key}.")
        actual = matches[0]
        if node.text != actual.text:
            code = (
                "SCALE"
                if key == "scale"
                else "POSITION"
                if key.startswith(("leader", "position", "quantity", "item", "part"))
                else "METADATA"
            )
            raise SheetError(code, f"Mismatch in {key}.")
    if (
        any(len(child) for child in layer)
        or len(expected) != len(layer)
        or any(
            (a.tag, a.attrib, a.text) != (b.tag, b.attrib, b.text)
            for a, b in zip(expected, layer)
        )
    ):
        raise SheetError("FRAME", "Unexpected geometry or text placement.")


def operation(app: Any, gui: Any, roots: tuple, action: str, opts: dict) -> dict:
    active = app.ActiveDocument
    verify = action == "eskd_verify"
    try:
        with ExitStack() as stack:

            def load(path: Path) -> Any:
                if (
                    not path.is_file()
                    or path.suffix.lower() != ".fcstd"
                    or any(
                        d.FileName and Path(d.FileName).resolve() == path
                        for d in app.listDocuments().values()
                    )
                ):
                    raise ValueError("Select a closed FCStd file.")
                doc = app.openDocument(str(path))
                stack.callback(app.closeDocument, doc.Name)
                doc.recompute()
                return doc

            validate(opts["profile"], opts["metadata"], opts["revision"])
            source = sheets.inside(opts["source"], roots)
            folder = sheets.inside(opts["directory"], roots)
            if not folder.is_dir() or not re.fullmatch(
                "[a-zA-Z0-9_-]{1,48}", opts["issue_id"]
            ):
                raise ValueError("Invalid output directory or ID.")
            target = folder / ("draft-" + opts["issue_id"])
            if target.is_symlink() or target.resolve().parent != folder:
                raise ValueError("Invalid draft path.")
            if not verify and target.exists():
                raise SheetError("ALREADY_EXISTS", "Verify the existing draft.")
            digest = sheets.sha(source)
            if verify:
                path = target / "manifest.json"
                if path.is_symlink():
                    raise ValueError("Invalid manifest.")
                manifest = json.loads(path.read_bytes())
                if manifest["source_sha256"] != digest:
                    raise SheetError("STALE_SOURCE", "Source changed.")
                base = target
            else:
                work = Path(
                    stack.enter_context(
                        tempfile.TemporaryDirectory(dir=folder, prefix=".eskd-")
                    )
                )
                base = work / "draft"
                base.mkdir()
            pages = design(app, load(source), opts, digest)
            hashes = {}
            for name, (data, shapes, svg) in pages.items():
                page = base / name
                if page.is_symlink() or page.resolve().parent != base.resolve():
                    raise ValueError("Invalid page path.")
                if not verify:
                    page.mkdir()
                    (page / "template.svg").write_text(svg, encoding="utf-8")
                    (page / "bindings.json").write_text(
                        json.dumps(data, indent=2), encoding="utf-8"
                    )
                    sheets.projections(app, gui, page, data, shapes)
                for file in sheets.FILES:
                    if (page / file).is_symlink():
                        raise ValueError("Invalid artifact.")
                    hashes[name + "/" + file] = sheets.sha(page / file)
                audit(page / "template.svg", svg)
                audit(page / "sheet.svg", svg, tuple(data["layout"]["views"]))
                if json.loads((page / "bindings.json").read_bytes()) != data:
                    raise SheetError("METADATA", "Bindings differ from model or brief.")
                if verify:
                    native = load(page / "sheet.FCStd").Page
                    layout = data["layout"]
                    if json.loads(native.DrawingBindings) != data or len(
                        native.Views
                    ) != len(layout["views"]):
                        raise SheetError("METADATA", "Native page mismatch.")
                    for v, row in zip(native.Views, layout["views"]):
                        normal, axis = DIRECTIONS[row["name"]]
                        if abs(float(v.Scale) - layout["scale"]) > 1e-7:
                            raise SheetError("SCALE", "Native scale mismatch.")
                        if (
                            abs(v.X.Value - row["x"]) > 1e-5
                            or abs(v.Y.Value - 297 + row["y"]) > 1e-5
                            or tuple(v.Direction) != normal
                            or tuple(v.XDirection) != axis
                        ):
                            raise SheetError("FRAME", "Native projection mismatch.")
            record = dict(
                template=forms.VERSION,
                source_sha256=digest,
                approval="pending",
                files=hashes,
            )
            if sheets.sha(source) != digest:
                raise SheetError("STALE_SOURCE", "Source changed.")
            if verify:
                if manifest != record:
                    raise SheetError("DAMAGED_PACKAGE", "Manifest mismatch.")
            else:
                (base / "manifest.json").write_text(
                    json.dumps(record, indent=2), encoding="utf-8"
                )
                base.rename(target)
            return dict(
                success=True,
                ready=False,
                expert_review_required=True,
                approval="pending",
                directory=str(target),
                pages=list(pages),
                sheet=pages["drawing"][0],
                mutation_outcome="verified" if verify else "drafted",
            )
    except Exception as exc:
        return dict(
            success=False,
            ready=False,
            error=str(exc),
            code=getattr(exc, "code", "DRAFT_ERROR"),
            mutation_outcome="unpublished" if not verify else "unchanged",
            **getattr(exc, "details", {}),
        )
    finally:
        if active:
            app.setActiveDocument(active.Name)
