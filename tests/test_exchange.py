"""Protocol and fault injection for the trusted file tools."""
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault
from zipfile import ZipFile

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [9, 13, None, "10", True])
def test_exchange_refuses_mismatch(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               exchange_file=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).exchange_file("close_document", {})
    assert result["mutation_outcome"] == "not_started" and not calls


def test_restricted_wire_block(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.exchange_file("close_document", {})


@pytest.fixture
def rpc(rpc_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("FREECAD_MCP_PROJECT_ROOTS", raising=False)
    doc = rpc_module.FreeCAD.getDocument("Doc")
    doc.FileName = ""
    return rpc_module.FreeCADRPC({"project_roots": [str(tmp_path)]})


@pytest.mark.parametrize("name", ["wrong.step", "../outside.FCStd", "relative.FCStd", "a:stream.FCStd"])
def test_invalid_destination(rpc: Any, tmp_path: Path, name: str) -> None:
    path = name if name.startswith("relative") else str(tmp_path / name)
    result = rpc.exchange_file("save_document_copy", dict(doc_name="Doc", path=path, overwrite=True))
    assert not result["success"] and result["mutation_outcome"] == "not_started"


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("failure", ["interrupted", "cleanup", "invalid", "write_denied"])
def test_failed_export(rpc: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                       existing: bool, failure: str) -> None:
    from rpc_server import exchange
    target = tmp_path / "part.step"
    if existing:
        target.write_bytes(b"original")
    unlink = Path.unlink

    def interrupt(doc: Any, operation: str, options: dict, temp: Path) -> dict:
        if failure == "write_denied":
            raise PermissionError("write denied")
        temp.write_bytes(b"incomplete")
        if failure == "invalid":
            exchange.check_archive(temp)
        raise InterruptedError("export interrupted")

    def denied(path: Path, **kwargs: Any) -> None:
        raise PermissionError("cleanup denied")

    monkeypatch.setattr(exchange, "write_checked", interrupt)
    if failure == "cleanup":
        monkeypatch.setattr(Path, "unlink", denied)
    result = rpc.exchange_file("export_step", dict(doc_name="Doc", obj_name="Box",
                                                   path=str(target), overwrite=True))
    assert not result["success"] and result["mutation_outcome"] == "not_published"
    assert target.read_bytes() == b"original" if existing else not target.exists()
    if failure == "cleanup":
        left = Path(result["temporary_path"])
        assert result["code"] == "CLEANUP_FAILED" and left.read_bytes() == b"incomplete"
        unlink(left)
        left.parent.rmdir()
    assert not list(tmp_path.glob(".fc-mcp-*"))


def test_no_clobber_and_explicit_replacement(rpc: Any, rpc_module: Any, tmp_path: Path) -> None:
    target = tmp_path / "doc.FCStd"

    def save(path: str) -> None:
        if not target.exists():
            target.write_bytes(b"other writer")
        with ZipFile(path, "w") as archive:
            archive.writestr("Document.xml", "<Document><Objects/><ObjectData/></Document>")

    rpc_module.FreeCAD.getDocument("Doc").Objects = []
    rpc_module.FreeCAD.getDocument("Doc").saveCopy = save
    args = dict(doc_name="Doc", path=str(target), overwrite=False)
    assert not rpc.exchange_file("save_document_copy", args)["success"]
    assert target.read_bytes() == b"other writer"
    args["overwrite"] = True
    assert rpc.exchange_file("save_document_copy", args)["success"]
    with ZipFile(target) as archive:
        assert archive.read("Document.xml") == b"<Document><Objects/><ObjectData/></Document>"


def test_failed_import_closes_only_new_document(rpc: Any, rpc_module: Any, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    from rpc_server import exchange
    app = rpc_module.FreeCAD
    path = tmp_path / "part.step"
    path.touch()
    monkeypatch.setattr(exchange, "read_step", lambda _: object())
    closed = []
    app.newDocument = lambda _: SimpleNamespace(Name="StepImport001", addObject=None)
    app.closeDocument = closed.append
    result = rpc.exchange_file("import_step", {"path": str(path)})
    assert result["mutation_outcome"] == "rolled_back" and closed == ["StepImport001"]
