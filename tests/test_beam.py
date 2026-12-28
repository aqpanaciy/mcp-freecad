"""Protocol, deck and failure contracts for FC-10."""
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401

OPTIONS = dict(young_mpa=200000, poisson=.3, fixed_face="X_MIN", load="10 N", refinement=2)


@pytest.mark.parametrize("protocol", [15, 18, "16", None, True])
def test_beam_protocol(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               beam_study=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).beam_study("start", {})
    assert result["code"] == "UNSUPPORTED_BEAM" and not calls


def test_restricted(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.beam_study("start", {})


@pytest.mark.parametrize("field,value,code", [
    ("load", val, "INVALID_LOAD") for val in [10, "10", "0 N", "10 kN", "-1 N", True, "NaN N"]
] + [
    ("young_mpa", None, "INVALID_MATERIAL"), ("poisson", .5, "INVALID_MATERIAL"),
    ("poisson", float("nan"), "INVALID_MATERIAL"), ("fixed_face", None, "INVALID_SUPPORT"),
    ("refinement", None, "INVALID_MESH"), ("refinement", True, "INVALID_MESH"),
    ("refinement", 7, "INVALID_MESH"),
])
def test_invalid_input(rpc_module: Any, field: str, value: Any, code: str) -> None:
    from rpc_server.beam import BeamStudy
    result = BeamStudy().operation(None, (), "start", {**OPTIONS, field: value})
    assert result["code"] == code and result["mutation_outcome"] == "not_started"


@pytest.mark.parametrize("n", [1, 2, 4])
def test_deck(rpc_module: Any, tmp_path: Path, n: int) -> None:
    from rpc_server.beam import deck, parameters
    params = parameters(dict(OPTIONS, refinement=n))
    info = deck(tmp_path, dict(params, dimensions_mm=[200,10,10]))
    lines = (tmp_path/"beam.inp").read_text().splitlines()
    assert lines[lines.index("*ELASTIC")+1] == "200000,0.3"
    assert lines[lines.index("*BOUNDARY")+1] == "ROOT,1,3"
    mesh = (tmp_path/"mesh.inc").read_text().splitlines()
    start = mesh.index("*ELEMENT,TYPE=C3D8I,ELSET=BEAM")
    assert len(mesh)-start-1 == info["elements"] == 20*n**3
    nodes = {int(r[0]): float(r[1]) for r in (s.split(",") for s in mesh[1:start])}
    assert len(nodes) == info["nodes"] == (20*n+1)*(n+1)**2
    assert {i for i,x in nodes.items() if x == 0} == set(range(1, (n+1)**2+1))
    loads = lines[lines.index("*CLOAD")+1:lines.index("*NODE PRINT,NSET=TIP")]
    ids, dofs, forces = zip(*(line.split(",") for line in loads))
    assert set(map(int,ids)) == {i for i,x in nodes.items() if x == 200}
    assert set(dofs) == {"3"} and max(map(float,forces)) < 0 and sum(map(float,forces)) == -10


def test_missing_solver_and_roots(rpc_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rpc_server import beam
    doc = SimpleNamespace(Name="Doc", getObject=lambda _: SimpleNamespace(Name="Box"))
    app = SimpleNamespace(getHomePath=lambda: str(tmp_path), listDocuments=lambda: {"Doc": doc},
                          Version=lambda: ["26","3","0"])
    monkeypatch.setattr(beam, "dimensions", lambda obj: [200,10,10])
    study = beam.BeamStudy()
    opts = dict(OPTIONS, doc_name="Doc", obj_name="Box", output_dir=str(tmp_path))
    assert study.operation(app, (), "start", opts)["code"] == "MISSING_SOLVER"
    (tmp_path/"bin").mkdir()
    for name in ("ccx.exe", "ccx"):
        (tmp_path/"bin"/name).touch()
    for roots in [(), (tmp_path/"bin",)]:
        assert study.operation(app, roots, "start", opts)["code"] == "OUTPUT_DIR"
    assert not list(tmp_path.glob("beam-*")) and study.job is None


@pytest.mark.parametrize("row", ["", "2 0 0 NaN", "1 0 0 -.16", "2 0 0"])
def test_invalid_output(rpc_module: Any, tmp_path: Path, row: str) -> None:
    from rpc_server.beam import results
    (tmp_path/"beam.dat").write_text(f"displacements for set TIP\n{row}\nforces for set ROOT\n1 0 0 10")
    with pytest.raises(ValueError):
        results(tmp_path, dict(end_nodes=1, nodes=2))
