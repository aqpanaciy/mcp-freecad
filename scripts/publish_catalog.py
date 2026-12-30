"""Append local schema 2 records using FreeCADCmd. See docs/catalog.md."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import FreeCAD as App

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addon/FreeCADMCP"))
from rpc_server import catalog, catalog_v2


def samples() -> list[dict]:
    records = []

    def add(kind: str, size: int, revision: str = "1", **dimensions: float) -> None:
        records.append(
            {
                "sku": f"{kind.upper()}-{size}",
                "revision": revision,
                "family": catalog_v2.FAMILIES[kind],
                "kind": kind,
                "size": size,
                "unit": "mm",
                "material": "unspecified"
                if kind == "bearing"
                else "steel (grade unspecified)",
                "dimensions": dimensions,
                "source": "mcp-freecad / original FC-20 teaching geometry",
                "terms": "MIT (see LICENSE)",
                "model": "simplified",
            }
        )

    for n in (6, 8, 10):
        add("bolt", n, length=30, flats=2 * n, head_height=n)
        add("nut", n, length=n, flats=2 * n, bore=n + 0.2)
        add("washer", n, length=2, outer=2 * n, bore=n + 0.5)
    for n in (10, 15, 20):
        add("bearing", n, length=n, outer=2 * n + 2)
    for n in (20, 30, 40):
        add("square_tube", n, length=100, wall=2)
    add("washer", 8, "2", length=2.5, outer=16, bore=8.5)
    return records


def write_component(folder: Path, spec: dict) -> dict:
    path = folder / (uuid4().hex + ".FCStd")
    doc = App.newDocument("CatalogSource")
    try:
        if spec["terms"] == "MIT (see LICENSE)":
            doc.License = "MIT"
            doc.LicenseURL = "https://opensource.org/license/mit"
        obj = doc.addObject("Part::Feature", "Component")
        obj.Label = spec["sku"]
        obj.addProperty("App::PropertyString", "CatalogSpec", "Catalog")
        obj.CatalogSpec = json.dumps(spec, sort_keys=True)
        obj.Shape = catalog_v2.geometry(spec)
        doc.recompute()
        doc.saveAs(str(path))
    finally:
        App.closeDocument(doc.Name)
    return dict(spec, file=path.name, sha256=catalog.digest(path.read_bytes()))


def publish(directory: Path, records: list[dict]) -> None:
    if not isinstance(records, list) or not records:
        raise ValueError("Supply a nonempty array of new specifications.")
    for spec in records:
        catalog_v2.validate_spec(spec)
    root = directory.resolve()
    root.mkdir(exist_ok=True)
    index = root / "manifest.json"
    lock = root / ".publish.lock"
    with lock.open("x"):
        pass
    try:
        previous = catalog.manifest(root) if index.exists() else []
        if (
            index.exists()
            and json.loads(catalog.read_file(root, index.name))["schema"] != 2
        ):
            raise ValueError("Use a separate directory for schema 2.")
        keys = {(i["sku"], i["revision"]) for i in previous}
        for spec in records:
            key = spec["sku"], spec["revision"]
            if key in keys:
                raise ValueError(f"Duplicate key {key}")
            keys.add(key)
        for item in previous:
            catalog.component(root, item, item["sha256"])
        with tempfile.TemporaryDirectory(dir=root) as staging:
            stage = Path(staging)
            additions = [write_component(stage, spec) for spec in records]
            for item in additions:
                catalog.component(stage, item, item["sha256"])
            items = sorted(
                previous + additions, key=lambda i: (i["sku"], i["revision"])
            )
            candidate = stage / index.name
            candidate.write_text(
                json.dumps({"schema": 2, "items": items}, indent=2), encoding="utf-8"
            )
            catalog.manifest(stage)
            with ExitStack() as rollback:

                def create(name: str, data: bytes) -> None:
                    path = root / name
                    with path.open("xb") as stream:
                        rollback.callback(path.unlink, missing_ok=True)
                        stream.write(data)
                    if catalog.read_file(root, name) != data:
                        raise ValueError("Published file mismatch.")

                if any(i["terms"] == "MIT (see LICENSE)" for i in items):
                    license_data = (ROOT / "LICENSE").read_bytes()
                    if not (root / "LICENSE").exists():
                        create("LICENSE", license_data)
                    if catalog.read_file(root, "LICENSE") != license_data:
                        raise ValueError("Conflicting LICENSE.")
                for item in additions:
                    name = item["file"]
                    raw = catalog.read_file(stage, name)
                    if catalog.digest(raw) != item["sha256"]:
                        raise ValueError("Staged file checksum mismatch.")
                    create(name, raw)
                try:
                    os.replace(candidate, index)
                finally:
                    # Once the atomic rename consumed the candidate, even an
                    # interrupted caller must preserve all published files.
                    if not candidate.exists():
                        rollback.pop_all()
    finally:
        lock.unlink()
    print("CATALOG_PUBLISHED", len(items))


if "FC20_OUTPUT" in os.environ:
    source = os.environ.get("FC20_RECORDS")
    rows = (
        json.loads(Path(source).read_bytes(), object_pairs_hook=catalog.unique_fields)
        if source
        else samples()
    )
    publish(Path(os.environ["FC20_OUTPUT"]), rows)
