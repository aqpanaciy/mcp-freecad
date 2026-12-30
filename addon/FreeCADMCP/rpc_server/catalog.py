"""Revision-pinned, self-contained catalog components for the GUI thread."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def directory(raw: str, roots: tuple[Path, ...]) -> Path:
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or ":" in str(path)[len(path.anchor):]:
        raise PermissionError("Expected an absolute project directory.")
    path = path.resolve()
    if not any(path.is_relative_to(r) for r in roots):
        raise PermissionError("Catalog outside project_roots.")
    if not path.is_dir():
        raise FileNotFoundError(f"Missing catalog: {path}")
    return path


def read_file(root: Path, name: str) -> bytes:
    file = root / name
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or file.is_reserved()
            or file.is_symlink() or file.resolve(strict=True).parent != root or not file.is_file()):
        raise ValueError(f"Invalid catalog file: {name}")
    return file.read_bytes()


def unique_fields(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return result


def manifest(root: Path, name: str = "manifest.json") -> list[dict]:
    data = json.loads(read_file(root, name), object_pairs_hook=unique_fields)
    if type(data["schema"]) is not int or data["schema"] not in (1, 2) or not isinstance(data["items"], list):
        raise ValueError("Unsupported catalog schema.")
    seen = set()
    files = set()
    for item in data["items"]:
        key = item["sku"], item["revision"]
        if key in seen or not all(isinstance(s, str) and s.strip() for s in key):
            raise ValueError(f"Duplicate or invalid identity: {key}")
        seen.add(key)
        if data["schema"] == 2:
            from rpc_server.catalog_v2 import validate_spec
            validate_spec({k: v for k, v in item.items() if k not in ("file", "sha256")})
            filename = item["file"]
            if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.FCStd", filename)
                    or filename.casefold() in files or Path(filename).is_reserved()
                    or not re.fullmatch("[a-f0-9]{64}", item["sha256"])):
                raise ValueError(f"Invalid file or digest: {key}")
            files.add(filename.casefold())
            continue
        if "kind" in item:
            raise ValueError("Extended records require schema 2.")
        if (item["family"] not in ("shaft", "bushing", "washer") or item["unit"] != "mm"
                or not item["file"].lower().endswith(".fcstd")
                or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
                or not all(isinstance(item[k], str) and item[k].strip() for k in ("source", "terms", "material"))):
            raise ValueError(f"Invalid metadata: {key}")
        outer, bore, length = (item["dimensions"][k] for k in ("outer", "bore", "length"))
        if (not all(type(n) in (float, int) and math.isfinite(n) for n in (outer, bore, length))
                or not 0 <= bore < outer or length <= 0 or (bore == 0) != (item["family"] == "shaft")
                or item["mates"] != dict(start=[0, 0, 0], end=[0, 0, length], axis=[0, 0, 1])):
            raise ValueError(f"Invalid dimensions or mates: {key}")
    if data["schema"] == 1:
        return data["items"]
    return sorted(data["items"], key=lambda i: (i["sku"], i["revision"]))


def legacy(app: Any) -> list[dict]:
    """Expose available provenance without guessing dimensions or licensing."""
    from rpc_server.parts_library import get_parts_list
    root = (Path(app.getUserAppDataDir()) / "Mod" / "parts_library").resolve()
    items = []
    for name in sorted(get_parts_list()):
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Invalid parts_library entry: {name}")
        checksum = digest(path.read_bytes())
        items.append(dict(sku=Path(name).as_posix(), revision=checksum, family="parts_library",
                          dimensions=None, mates=None, unit=None, material=None, source="parts_library",
                          terms=None, file=Path(name).as_posix(), sha256=checksum))
    return items


def component(root: Path, item: dict, checksum: str) -> Any:
    """Read only the checked bytes, never merge a document into the active GUI."""
    import Part
    if item["sha256"] != checksum:
        raise ValueError("Manifest differs from pinned SHA-256.")
    raw = read_file(root, item["file"])
    if digest(raw) != checksum:
        raise ValueError(f"SHA-256 mismatch: {item['file']}")
    with ZipFile(BytesIO(raw)) as archive:
        if len(set(archive.namelist())) != len(archive.infolist()) or archive.testzip():
            raise ValueError("Corrupt catalog archive.")
        xml = ElementTree.fromstring(archive.read("Document.xml"))
        objects = xml.findall("./Objects/Object")
        if len(objects) != 1 or objects[0].get("type") != "Part::Feature" or objects[0].get("name") != "Component":
            raise ValueError("Expected a single Component feature.")
        props = xml.find("./ObjectData/Object[@name='Component']/Properties")
        placement = props.find("./Property[@name='Placement']/PropertyPlacement")
        transform = [float(placement.attrib[k]) for k in ("Px", "Py", "Pz", "Q0", "Q1", "Q2", "Q3")]
        if transform != [0, 0, 0, 0, 0, 0, 1]:
            raise ValueError("Source must use the catalog origin and axis.")
        spec = props.find("./Property[@name='CatalogSpec']/String")
        if json.loads(spec.attrib["value"]) != {k: v for k, v in item.items() if k not in ("file", "sha256")}:
            raise ValueError("Source metadata differs from manifest.")
        ref = props.find("./Property[@name='Shape']/Part").attrib["file"]
        shape = Part.Shape()
        shape.importBrepFromString(archive.read(ref).decode("ascii"))
    if "kind" in item:
        from rpc_server.catalog_v2 import geometry
        reference = geometry(item)
    else:
        dims = item["dimensions"]
        radius, bore, length = dims["outer"]/2, dims["bore"]/2, dims["length"]
        reference = Part.makeCylinder(radius, length)
        if bore:
            reference = reference.cut(Part.makeCylinder(bore, length))
    if (not shape.isValid() or len(shape.Solids) != 1 or not shape.Solids[0].isClosed()
            or not math.isclose(shape.Volume, reference.Volume, rel_tol=1e-6)
            or shape.cut(reference).Volume > 1e-6 or reference.cut(shape).Volume > 1e-6):
        raise ValueError("Source geometry differs from manifest.")
    return shape


def audit(doc: Any, roots: tuple[Path, ...], raw: str) -> dict:
    failure = None
    try:
        root = directory(raw, roots)
        items = manifest(root)
    except PermissionError:
        raise
    except Exception as exc:
        items = []
        failure = str(exc)
    by_key = {(i["sku"], i["revision"]): i for i in items}
    links = []
    for obj in doc.Objects:
        if "CatalogInstance" not in obj.PropertiesList:
            continue
        key = obj.CatalogSKU, obj.CatalogRevision
        row = dict(instance=obj.CatalogInstance, object_name=obj.Name, sku=key[0], revision=key[1],
                   sha256=obj.CatalogSHA256, position_mm=list(obj.Placement.Base))
        try:
            if failure:
                raise ValueError(failure)
            if key not in by_key:
                raise ValueError("Revision missing from manifest.")
            component(root, by_key[key], obj.CatalogSHA256)
            row.update(resolved=True, file=by_key[key]["file"])
        except Exception as exc:
            row.update(resolved=False, error=str(exc))
        links.append(row)
    return dict(links=links, success=failure is None and all(link["resolved"] for link in links),
                manifest_error=failure)


def catalog(app: Any, gui: Any, roots: tuple[Path, ...], operation: str, opts: dict) -> dict:
    result = dict(success=False, mutation_outcome="not_started")
    try:
        if operation not in ("search", "search_filtered", "insert", "audit"):
            raise ValueError("Unknown catalog operation.")
        sku, revision = opts.get("sku"), opts.get("revision")
        if operation == "insert":
            result.update(sku=sku, revision=revision)
            if not sku or not revision or not opts.get("sha256"):
                raise ValueError("Pin sku, revision and sha256.")
        if operation == "audit":
            result.update(audit(app.listDocuments()[opts["doc_name"]], roots, opts["catalog_dir"]))
            if not result["success"]:
                result.update(code="UNRESOLVED_COMPONENTS", error=result["manifest_error"] or "See unresolved links.")
            return result
        searching = operation in ("search", "search_filtered")
        if searching and opts.get("catalog_dir") is None:
            items = legacy(app)
        else:
            root = directory(opts["catalog_dir"], roots)
            items = manifest(root)
        if searching:
            from rpc_server.catalog_v2 import positive
            if opts.get("size") is not None and not positive(opts["size"]):
                raise ValueError("Expected a positive nominal size.")
            hits = [i for i in items if all(opts.get(k) is None or opts[k] == i.get(k)
                                            for k in ("sku", "family", "revision", "kind", "size", "unit"))]
            return dict(success=True, mutation_outcome="not_started", items=hits,
                        match="unique" if len(hits) == 1 else "ambiguous" if hits else "missing")
        docs = app.listDocuments()
        doc = docs[opts["doc_name"]]
        item = next((i for i in items if i["sku"] == sku and i["revision"] == revision), None)
        if item is None:
            raise ValueError("Exact catalog revision not found.")
        position = opts["position_mm"]
        if (not isinstance(position, (list, tuple)) or len(position) != 3
                or not all(type(n) in (int, float) and math.isfinite(n) for n in position)):
            raise ValueError("Expected three finite coordinates in mm.")
        if not doc.UndoMode or any(d.HasPendingTransaction or (gui and gui.getDocument(n).getInEdit() is not None)
                                   for n, d in docs.items()):
            raise ValueError("Enable undo and finish pending edits and transactions.")
        shape = component(root, item, opts["sha256"])
        instance = uuid4().hex
        before = list(doc.Objects)
        doc.openTransaction("Insert catalog component")
        result["mutation_outcome"] = "partial_or_unknown"
        try:
            obj = doc.addObject("Part::Feature", "Component")
            obj.Shape = shape
            obj.Label = f"{sku} r{revision}"
            for prop, value in (("Instance", instance), ("SKU", sku), ("Revision", revision),
                                ("SHA256", item["sha256"]), ("Spec", json.dumps(item, sort_keys=True))):
                name = "Catalog" + prop
                obj.addProperty("App::PropertyString", name, "Catalog")
                setattr(obj, name, value)
                obj.setEditorMode(name, 1)
            obj.Placement = app.Placement(app.Vector(*position), app.Rotation())
            doc.recompute()
            if (not obj.Shape.isValid() or len(obj.Shape.Solids) != 1 or obj.CatalogInstance != instance
                    or math.dist(position, list(obj.Placement.Base)) > 1e-6
                    or any("Invalid" in o.State for o in doc.Objects)):
                raise ValueError("Inserted component did not recompute.")
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Transaction remains open.")
        except Exception:
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            if not doc.HasPendingTransaction and doc.Objects == before:
                result["mutation_outcome"] = "rolled_back"
            raise
        result.update(success=True, mutation_outcome="committed", instance=instance, object_name=obj.Name,
                      position_mm=list(obj.Placement.Base), sha256=item["sha256"])
    except Exception as exc:
        result.update(code="CATALOG_ERROR", error=str(exc))
    return result
