"""GUI-thread document operations and validated, same-volume publication."""
from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

from rpc_server.measurements import _properties, _shape

STEP = (".step", ".stp")
FORMATS = {"open_document": (".fcstd",), "save_document_copy": (".fcstd",),
           "import_step": STEP, "export_step": STEP, "export_stl": (".stl",)}


def project_path(raw: str, roots: tuple[Path, ...], operation: str) -> Path:
    if not roots:
        raise PermissionError("Set project_roots or FREECAD_MCP_PROJECT_ROOTS in FreeCAD and restart RPC.")
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or ":" in str(path)[len(path.anchor):]:
        raise PermissionError("Expected an absolute project path without traversal or streams.")
    if path.suffix.lower() not in FORMATS[operation]:
        raise ValueError(f"Expected extension {FORMATS[operation]}.")
    if path.is_symlink() or path.is_reserved():
        raise PermissionError("Unsupported link or device.")
    path = path.parent.resolve(strict=True) / path.name
    if not any(path.is_relative_to(root) for root in roots):
        raise PermissionError("Outside configured project_roots.")
    if path.exists() and not path.is_file():
        raise ValueError("Expected a regular file.")
    return path


def check_archive(path: Path) -> set[str]:
    """FreeCAD can silently accept an archive with missing BRep entries."""
    with ZipFile(path) as archive:
        entries = set(archive.namelist())
        if len(entries) != len(archive.infolist()) or archive.testzip():
            raise ValueError("Duplicate or corrupt FCStd entry.")
        tree = ElementTree.fromstring(archive.read("Document.xml"))
        if tree.tag != "Document" or tree.find("Objects") is None or tree.find("ObjectData") is None:
            raise ValueError("Invalid FCStd document structure.")
        trees = [tree]
        if "GuiDocument.xml" in entries:
            trees.append(ElementTree.fromstring(archive.read("GuiDocument.xml")))
        for xml in trees:
            for node in xml.iter():
                ref = node.get("file")
                if ref and ref not in entries:
                    raise ValueError(f"Missing FCStd entry: {ref}")
        # A saved empty Part::Feature legitimately has a zero-byte BRep.
        expected = set()
        for obj in tree.findall("./ObjectData/Object"):
            part = obj.find("./Properties/Property[@name='Shape']/Part")
            if part is not None and part.get("file") and archive.getinfo(part.attrib["file"]).file_size:
                expected.add(obj.attrib["name"])
        return expected


def read_step(path: Path) -> Any:
    import Part
    # OCCT can recover a partial model from a truncated exchange file.
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 4096))
        if b"END-ISO-10303-21;" not in stream.read().upper():
            raise ValueError("Missing STEP end marker.")
    shape = Part.read(str(path))
    if shape.isNull() or not shape.isValid():
        raise ValueError("Invalid STEP shape.")
    _properties(shape, None)
    return shape


def write_checked(doc: Any, operation: str, options: dict[str, Any], temp: Path) -> dict[str, Any]:
    if operation == "save_document_copy":
        from rpc_server import parameters
        if any(obj.Name == parameters.TABLE and hasattr(obj, "PlateBody") for obj in doc.Objects):
            parameters.snapshot(doc)
        doc.saveCopy(str(temp))
        expected = check_archive(temp)
        for obj in doc.Objects:
            if (obj.isDerivedFrom("Part::Feature") and not obj.Shape.isNull()
                    and obj.Name not in expected):
                raise ValueError(f"Missing shape in saved copy: {obj.Name}")
        return {}
    from rpc_server.design import check_export
    check_export(doc, options["obj_name"])
    shape = _shape(doc, options["obj_name"], "world")
    props = _properties(shape, None)
    if props["solid_count"] != 1:
        raise ValueError("Select exactly one solid.")
    if operation == "export_step":
        shape.exportStep(str(temp))
        restored = read_step(temp)
        if len(restored.Solids) != 1 or not math.isclose(restored.Volume, props["volume"], rel_tol=1e-5):
            raise ValueError("STEP volume or solid count changed.")
        return {"volume_mm3": restored.Volume}
    import Mesh
    import MeshPart
    deviation = options["linear_deflection_mm"]
    if type(deviation) not in (int, float) or not math.isfinite(deviation) or deviation <= 0:
        raise ValueError("Expected positive finite linear_deflection_mm.")
    mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=float(deviation),
                                  AngularDeflection=0.3, Relative=False)
    mesh.write(str(temp))
    restored = Mesh.Mesh(str(temp))
    if not restored.CountFacets or not restored.isSolid() or not math.isfinite(restored.Volume) or restored.Volume <= 0:
        raise ValueError("STL is empty or not a closed positive-volume mesh.")
    return {"triangles": restored.CountFacets, "volume_mm3": restored.Volume, "length_unit": "mm",
            "linear_deflection_mm": float(deviation)}


def publish(doc: Any, operation: str, options: dict[str, Any], path: Path) -> dict[str, Any]:
    overwrite = options["overwrite"]
    if type(overwrite) is not bool:
        raise ValueError("Expected boolean overwrite.")
    if path.exists() and not overwrite:
        raise FileExistsError("Destination exists. Set overwrite=true to replace.")
    folder = Path(tempfile.mkdtemp(dir=path.parent, prefix=".fc-mcp-"))
    temp = folder / ("output" + path.suffix.lower())
    result: dict[str, Any] = {"success": False, "mutation_outcome": "not_published"}
    try:
        details = write_checked(doc, operation, options, temp)
        if overwrite:
            os.replace(temp, path)
        elif os.name == "nt":
            os.rename(temp, path)  # On Windows rename never replaces an existing file.
        else:
            os.link(temp, path)  # Atomic no-clobber, even if a concurrent writer won.
        result.update(details, success=True, mutation_outcome="published", path=str(path))
    except Exception as exc:
        result.update(code="WRITE_FAILED", error=str(exc))
    finally:
        try:
            temp.unlink(missing_ok=True)
            folder.rmdir()
        except OSError as exc:
            result.update(success=False, code="CLEANUP_FAILED", temporary_path=str(temp),
                          error=f"{result.get('error', '')} Cleanup failed: {exc}")
    return result


def exchange(app: Any, gui: Any, roots: tuple[Path, ...], operation: str,
             options: dict[str, Any]) -> dict[str, Any]:
    outcome = "not_started"
    try:
        docs = app.listDocuments()
        if operation == "close_document":
            name = options["doc_name"]
            doc = docs[name]
            view = gui.getDocument(name)
            discard = options["discard_changes"]
            if type(discard) is not bool or type(view.Modified) is not bool:
                raise ValueError("Unknown close policy or document state.")
            if doc.HasPendingTransaction is not False or view.getInEdit() is not None:
                raise ValueError("Finish the active edit or transaction first.")
            if not discard and (view.Modified or not doc.FileName):
                raise ValueError("Unsaved changes. Explicit discard_changes=true required.")
            outcome = "partial_or_unknown"
            app.closeDocument(name)
            if name in app.listDocuments():
                raise RuntimeError("Document remains open.")
            return {"success": True, "document_name": name, "mutation_outcome": "closed"}

        path = project_path(options["path"], roots, operation)
        if any(d.FileName and Path(d.FileName).resolve() == path for d in docs.values()):
            raise ValueError("File already open. Choose a separate copy.")
        if operation not in ("open_document", "import_step"):
            return publish(docs[options["doc_name"]], operation, options, path)
        if not path.is_file():
            raise FileNotFoundError(path)
        if operation == "open_document":
            expected = check_archive(path)
            outcome = "partial_or_unknown"
            doc = app.openDocument(str(path))
            if doc is None or doc.Name in docs or Path(doc.FileName).resolve() != path:
                raise RuntimeError("FreeCAD did not open a new document at the requested path.")
            name = doc.Name
            try:
                if getattr(doc, "Partial", False) or any(doc.getObject(key).Shape.isNull() for key in expected):
                    raise ValueError("Incomplete document or unreadable shape.")
            except Exception:
                app.closeDocument(name)
                if name not in app.listDocuments():
                    outcome = "rolled_back"
                raise
            return {"success": True, "document_name": name, "path": str(path), "mutation_outcome": "opened"}

        shape = read_step(path)
        outcome = "partial_or_unknown"
        doc = app.newDocument("StepImport")
        name = doc.Name
        try:
            obj = doc.addObject("Part::Feature", "Imported")
            obj.Shape = shape
            doc.recompute()
            _shape(doc, obj.Name, "world")
            return {"success": True, "document_name": name, "object_name": obj.Name,
                    "path": str(path), "mutation_outcome": "imported"}
        except Exception:
            app.closeDocument(name)
            if name not in app.listDocuments():
                outcome = "rolled_back"
            raise
    except Exception as exc:
        return {"success": False, "code": type(exc).__name__, "error": str(exc), "mutation_outcome": outcome}
