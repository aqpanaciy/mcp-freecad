"""Exercise FC-24 training sheets via a real FreeCAD MCP session."""

from pathlib import Path
from typing import Any
import hashlib
import json
import runpy
import shutil
import xml.etree.ElementTree as ET

PART = {
    "organization": "Учебное бюро",
    "designation": "УЧ.024.001",
    "name": "Пластина",
    "material": "Сталь 45 ГОСТ 1050-2013",
    "tolerance_mm": "0.2",
    "hole_field": "H7",
    "upper_mm": "0.015",
    "fit": "H7/g6",
    "ra_um": "3.2",
    "scale": "1:1",
    "sheet": 1,
    "sheets": 1,
}
ASSEMBLY = {
    "organization": "Учебное бюро",
    "designation": "УЧ.024.000",
    "name": "Опора",
    "scale": "4:1",
    "sheet": 1,
    "sheets": 1,
    "parts": {
        "Shaft@1": ["УЧ.024.011", "Вал"],
        "Housing@1": ["УЧ.024.012", "Корпус"],
        "Spacer@1": ["УЧ.024.013", "Втулка"],
        "BEARING-10@1": ["УЧ.024.014", "Модель подшипника 10"],
        "BEARING-10@2": ["УЧ.024.015", "Модель подшипника 11"],
    },
}


async def exercise(call: Any, root: Path, kit: Path, readback: bool) -> None:
    publish = "publish_eskd_draft"
    verify = "verify_eskd_draft"
    if not readback:
        spatial = runpy.run_path(str(Path(__file__).with_name("spatial_cases.py")))
        doc = "DraftAssembly"
        await call("create_document", name=doc)
        try:
            await call(
                "create_spatial_assembly",
                doc_name=doc,
                nodes=spatial["design"](kit, "A3"),
                catalog_dir=str(kit),
            )
            await call(
                "drive_spatial_assembly",
                doc_name=doc,
                position_mm=[10, 20, 30],
                rotation=[0, 1, 0, 90],
                drives=[spatial["drive"]("Shaft", 35, True)],
            )
            await call(
                "save_document_copy", doc_name=doc, path=str(root / "Before.FCStd")
            )
            await call(
                "replace_assembly_component",
                doc_name=doc,
                component="UnitBearing",
                catalog_dir=str(kit),
                **spatial["pin"](kit, "BEARING-10", "2"),
            )
            await call(
                "save_document_copy", doc_name=doc, path=str(root / "After.FCStd")
            )
        finally:
            await call("close_document", doc_name=doc, discard_changes=True)
    records = []
    for stem, revision, profile, metadata in [
        ("Plate90", "U1", "P3", PART),
        ("Before", "A1", "A3", ASSEMBLY),
        ("After", "A2", "A3", ASSEMBLY),
    ]:
        args = dict(
            source=str(root / (stem + ".FCStd")),
            directory=str(root),
            revision=revision,
            profile=profile,
            issue_id=stem,
            metadata=metadata,
        )
        if not readback:
            made = json.loads(await call(publish, **args))
            assert (
                made["success"] and not made["ready"] and made["approval"] == "pending"
            )
            assert "ALREADY_EXISTS" in await call(publish, **args, error=True)
        checked = json.loads(await call(verify, **args))
        assert (
            checked["success"]
            and not checked["ready"]
            and checked["expert_review_required"]
        )
        if not readback:
            assert checked["sheet"] == made["sheet"]
        if profile == "A3":
            d = checked["sheet"]
            assert len(d["rows"]) == len(d["leaders"]) == 4
            (row,) = [r for r in d["rows"] if r["sku"] == "BEARING-10"]
            (mark,) = [c for c in d["leaders"] if c["instance"] in row["instances"]]
            assert d["rows"][mark["position"] - 1] == row
            records.append((row, mark))
        if not readback and profile == "P3":
            bad = dict(args, issue_id="Missing", metadata=dict(metadata, material=" "))
            assert "MISSING_FIELDS" in await call(publish, **bad, error=True)
            assert not (root / "draft-Missing").exists()
            assert "Outside project roots" in await call(
                publish, **dict(args, directory=str(root.parent)), error=True
            )
    (a, c), (b, e) = records
    assert (
        a["revision"] == "1"
        and b["revision"] == "2"
        and a["designation"] != b["designation"]
    )
    assert c["instance"] == e["instance"] and c["x"] != e["x"]
    if readback:
        return
    for code, key, value in [
        ("SCALE", "scale", "1:1"),
        ("MISSING_FIELDS", "name", ""),
        ("FRAME", "designation", "450"),
        ("POSITION", "leader1", "99"),
        ("SCALE", "viewBox", "0 0 8400 5940"),
        ("FRAME", "Page", "translate(2000,0)"),
        ("METADATA", "organization", "Other"),
        ("FRAME", "col0", "rotate(0 23 12.5)"),
        ("MISSING_FIELDS", "change16", ""),
        ("FRAME", "divider", "186"),
        ("FRAME", "DrawingContent", "none"),
    ]:
        issue = code + "-" + key
        package = root / ("draft-" + issue)
        shutil.copytree(root / "draft-After", package)
        artifact = (
            "specification" if key in ("col0", "divider") else "drawing"
        ) + "/sheet.svg"
        path = package / artifact
        svg = ET.parse(path)
        node = svg.getroot() if key == "viewBox" else svg.find(f".//*[@id='{key}']")
        if key == "divider":
            node = svg.find(".//{*}line[@x1='185'][@y1='267']")
        assert node is not None
        if key == "viewBox":
            node.set("viewBox", value)
        elif key == "DrawingContent":
            node.set("display", value)
        elif key == "divider":
            node.set("x1", value)
            node.set("x2", value)
        elif key in ("Page", "col0"):
            node.set("transform", value)
        elif key == "designation":
            node.set("x", value)
        else:
            node.text = value
        svg.write(path, encoding="utf-8")
        manifest = package / "manifest.json"
        hashes = json.loads(manifest.read_bytes())
        hashes["files"][artifact] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(hashes))
        result = json.loads(
            await call(verify, **dict(args, issue_id=issue), error=True)
        )
        assert result["code"] == code and not result["ready"], result
