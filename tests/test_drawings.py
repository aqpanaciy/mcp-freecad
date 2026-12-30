"""Drawing protocol, independent DXF group checks and package mismatch handling."""
import json
from pathlib import Path
from types import SimpleNamespace
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [16, 19, "17", None, True])
def test_protocol(protocol):
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               drawing_package=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).drawing_package("export", {})
    assert result["code"] == "UNSUPPORTED_DRAWING" and not calls


def test_restricted(rpc_module):
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.drawing_package("export", {})


@pytest.mark.parametrize("rev,x,y,r", [("P1", 100, 60, 3), ("P2", 120, 70, 4)])
def test_profile(rpc_module, rev, x, y, r):
    from rpc_server.drawings import profile
    centers = [(10,10), (x-10,10), (x-10,y-10), (10,y-10)]
    raw = profile(dict(size=[x,y,5,2*r], centers=centers)).decode().splitlines()
    tags = list(zip(map(int,raw[::2]), raw[1::2]))
    assert tags[tags.index((9,"$INSUNITS"))+1] == (70,"4")
    entities = tags[tags.index((2,"ENTITIES"))+1:tags.index((0,"EOF"))-1]
    assert [v for k,v in entities if k==0] == ["LWPOLYLINE"]+["CIRCLE"]*4
    assert [v for k,v in entities if k==8] == ["OUTLINE"]+["HOLES"]*4
    assert (70,"1") in entities and (90,"4") in entities
    assert [float(v) for k,v in entities if k==10] == [0,x,x,0,10,x-10,x-10,10]
    assert [float(v) for k,v in entities if k==20] == [0,0,y,y,10,10,y-10,y-10]
    assert [float(v) for k,v in entities if k==40] == [r]*4


def test_tampered_bom_even_with_updated_file_hash(rpc_module, tmp_path: Path):
    from rpc_server.drawings import attachments, manifest, template, verify
    data = dict(revision="A1", bom=[dict(position=1, sku="SHAFT-10X40", quantity=1, revision="1")])
    (tmp_path/"sheet.svg").write_bytes(template(data).encode())
    for name in ("sheet.pdf", "sheet.FCStd"):
        (tmp_path/name).write_bytes(b"fixture")
    bom = tmp_path/"bom.json"
    bom.write_bytes(attachments(data)["bom.json"])
    record = tmp_path/"manifest.json"
    record.write_text(json.dumps(manifest(tmp_path, data)))
    assert verify(tmp_path, data)["model"] == data
    bom.write_bytes(bom.read_bytes().replace(b'"1"', b'"2"'))
    record.write_text(json.dumps(manifest(tmp_path, data)))
    with pytest.raises(ValueError, match="bom.json"):
        verify(tmp_path, data)


def test_output_boundary_and_failed_export(rpc_module, tmp_path, monkeypatch):
    from rpc_server import drawings
    app = SimpleNamespace(listDocuments=lambda: {"Doc": object()}, ActiveDocument=None)
    opts = dict(doc_name="Doc", revision="P1", directory=str(tmp_path))
    assert not drawings.drawing(app, None, (), "export", opts)["success"]
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(drawings, "model", lambda *args: (dict(revision="P1"), []))

    def fail(*args):
        raise RuntimeError("projection failure")

    monkeypatch.setattr(drawings, "draw", fail)
    result = drawings.drawing(app, None, (tmp_path,), "export", opts)
    assert not result["success"] and result["mutation_outcome"] == "partial_or_unknown"
    assert not (Path(result["directory"])/"manifest.json").exists()
