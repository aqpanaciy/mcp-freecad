"""Exercise failures on an isolated local catalog."""

import json
import runpy
from pathlib import Path
from unittest.mock import patch

import FreeCAD as App


def exercise(root: Path, script: str) -> None:
    module = runpy.run_path(script)
    api = module["catalog"]
    publish = module["publish"]
    entries = module["samples"]()
    folder = root / "items"
    publish(folder, entries[:-1])
    index = folder / "manifest.json"
    baseline = index.read_bytes()
    records = api.manifest(folder)
    first = next(i for i in records if i["sku"] == "WASHER-8")
    doc = App.newDocument("Pins")
    doc.UndoMode = 1
    pin = {
        "catalog_dir": str(folder),
        "doc_name": doc.Name,
        "sku": first["sku"],
        "revision": "1",
        "sha256": first["sha256"],
        "position_mm": [0, 0, 0],
    }

    def insert() -> dict:
        return api.catalog(App, None, (root,), "insert", pin)

    log = []
    for inputs in (
        [entries[0]],
        [dict(entries[-1], source="")],
        [dict(entries[-1], terms="")],
    ):
        try:
            publish(folder, inputs)
        except ValueError as exc:
            log.append(str(exc))
        else:
            raise AssertionError("Invalid publication")
        assert index.read_bytes() == baseline
    with patch.object(module["os"], "replace", side_effect=OSError("index failure")):
        try:
            publish(folder, entries[-1:])
        except OSError as exc:
            log.append(str(exc))
        else:
            raise AssertionError("Expected failed update")
    assert index.read_bytes() == baseline and api.manifest(folder) == records
    assert {p.name for p in folder.glob("*.FCStd")} == {r["file"] for r in records}
    source = folder / first["file"]
    saved = source.read_bytes()
    for problem in ("duplicate", "outside", "substitute", "missing"):
        if problem == "duplicate":
            index.write_text(json.dumps({"schema": 2, "items": records + [first]}))
        if problem == "outside":
            index.write_text(
                json.dumps({"schema": 2, "items": [dict(first, file="../other.FCStd")]})
            )
        if problem == "substitute":
            source.write_bytes((folder / records[0]["file"]).read_bytes())
        if problem == "missing":
            pin["revision"] = "99"
        result = insert()
        assert (
            not result["success"]
            and result["mutation_outcome"] == "not_started"
            and not doc.Objects
        ), result
        log.append([problem, result])
        index.write_bytes(baseline)
        source.write_bytes(saved)
        pin["revision"] = "1"
    with patch.object(App, "Placement", side_effect=ValueError("injected")):
        result = insert()
        assert result["mutation_outcome"] == "rolled_back" and not doc.Objects, result
        log.append(result)
    inserted = insert()
    assert inserted["success"] and len(doc.Objects) == 1, inserted
    replace = module["os"].replace

    def interrupted(source: Path, target: Path) -> None:
        replace(source, target)
        raise OSError("lost completion")

    with patch.object(module["os"], "replace", side_effect=interrupted):
        try:
            publish(folder, entries[-1:])
        except OSError as exc:
            log.append(str(exc))
        else:
            raise AssertionError("Expected interrupted caller")
    for row in api.manifest(folder):
        api.component(folder, row, row["sha256"])
    assert len(api.manifest(folder)) == 16
    audit = api.catalog(App, None, (root,), "audit", pin)
    assert audit["success"] and audit["links"][0]["instance"] == inserted["instance"]
    assert (
        doc.Objects[0].CatalogRevision == "1"
        and doc.Objects[0].Shape.BoundBox.ZLength == 2
    )
    log.extend([inserted, audit])
    (root / "publication.json").write_text(json.dumps(log, indent=2))
    App.closeDocument(doc.Name)
    print("PUBLICATION_OK")


if "OUTPUT_DIR" in globals():
    exercise(Path(globals()["OUTPUT_DIR"]), globals()["GENERATOR"])
