"""Protocol boundary and geometric identity rules for FC-18."""

from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module as rpc_fixture

from freecad_mcp.freecad_client import FreeCADConnection

rpc_module = rpc_fixture


@pytest.mark.parametrize("operation", ["capture", "resolve", "reassign", "feature"])
def test_reference_admission(operation: str, rpc_module: Any) -> None:
    opts = {"reference": "Top"}
    calls = []
    listener = SimpleNamespace(
        get_rpc_status=lambda: {"protocol_version": 20},
        part_design=lambda *args: calls.append(args),
    )
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).part_design(operation, "Doc", opts)
        assert not calls and result["code"] == "UNSUPPORTED_REFERENCE"
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.part_design(operation, "Doc", opts)


def test_signatures(rpc_module: Any) -> None:
    from rpc_server.references import equivalent

    a = {"kind": "line", "ends": [[0.0, 0.0, 0.0], [1.0, 2.0, 3.0]]}
    b = {"kind": "line", "ends": [[1.0, 2.0, 3.0], [0.0, 0.0, 0.0000005]]}
    assert equivalent(a, b)
    assert equivalent({"boundary": [a, b]}, {"boundary": [b, a]})
    assert not equivalent({"boundary": [a]}, {"boundary": [a, b]})
    b["ends"][1][-1] = 0.000002
    assert not equivalent(a, b)
    assert not equivalent({"normal": [0.0, 0.0, 1.0]}, {"normal": [0.0, 0.0, -1.0]})
    assert not equivalent({"kind": "circle"}, {"kind": "arc"})


def test_no_fallback_to_index(rpc_module: Any, monkeypatch: Any) -> None:
    from rpc_server import design, references

    doc = SimpleNamespace(Name="Doc")
    for status in ("ambiguous", "lost", "found"):
        reply = {"status": status, "selected": None}
        if status == "found":
            reply["selected"] = {"local": {"kind": "circle"}, "subelement": "Edge5"}
        monkeypatch.setattr(references, "operate", lambda *args: reply)
        result = design.design(
            doc,
            "feature",
            {"body": "Body", "name": "Bevel", "kind": "Chamfer", "reference": "Rim", "index": 1},
        )
        assert (
            result["mutation_outcome"] == "not_started" and result["code"] == "REFERENCE_REQUIRED"
        )
