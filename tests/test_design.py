"""Protocol and preflight checks for Part Design."""
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [12, 22, "13", None, True])
def test_design_protocol(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               part_design=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).part_design("plate", "Doc", {})
    assert result["mutation_outcome"] == "not_started" and not calls


@pytest.mark.parametrize("protocol", [12, 13, 14, 15, 16, 17, 18, 19, 20, 21])
def test_sketch_compatibility(protocol: int) -> None:
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               sketch_operation=lambda *args: {"success": True})
    with running_server(listener) as (host, port):
        assert FreeCADConnection(host, port).sketch_operation("plate", "Doc", {})["success"]


def test_restricted_design(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.part_design("box", "Doc", {})


@pytest.mark.parametrize("side", [True, "20", 0, -1, float("inf"), float("nan")])
def test_invalid_box(rpc_module: Any, side: Any) -> None:
    from rpc_server.design import design
    result = design(SimpleNamespace(Name="Doc"), "box", {"side_mm": side})
    assert not result["success"] and result["mutation_outcome"] == "not_started"
    assert "side_mm" in result["error"]


def test_missing_body_and_nonempty_document(rpc_module: Any) -> None:
    from rpc_server.design import design
    doc = SimpleNamespace(Name="Doc", Objects=[object()], getObject=lambda _: None)
    for operation in ("plate", "inspect", "finish"):
        result = design(doc, operation, {"body": "Body"})
        assert not result["success"] and result["mutation_outcome"] == "not_started"


def test_reject_intermediate_and_stale(rpc_module: Any) -> None:
    from rpc_server.design import check_export
    pad = SimpleNamespace(Name="Pad", State=["Touched"])
    pocket = SimpleNamespace(Name="Pocket")
    body = SimpleNamespace(TypeId="PartDesign::Body", Name="Body", Tip=pocket,
                           Group=[pad, pocket], OutListRecursive=[pad])
    doc = SimpleNamespace(Objects=[body], getObject={"Pad": pad, "Pocket": pocket}.get)
    body.Document = doc
    with pytest.raises(ValueError, match="intermediate"):
        check_export(doc, "Pad")
    with pytest.raises(ValueError, match="invalid dependency"):
        check_export(doc, "Pocket")


@pytest.mark.parametrize("opts", [
    {"kind": "Hole", "profile": "Guide", "size_mm": False},
    {"kind": "Pocket", "size_mm": 4},
    {"kind": "Mirror", "source": "Pilot", "plane": "Z"},
    {"kind": "PolarPattern", "source": "Pilot", "axis": "Z", "count": 1},
    {"kind": "LinearPattern", "source": "Pilot", "axis": "X", "count": 3, "pitch_mm": 0},
    {"kind": "Revolution", "profile": "Ring", "axis": "XY"},
    {"kind": "Thickness", "index": 0, "size_mm": 2},
    {"kind": "Pad", "size_mm": 2, "resize": True, "profile": "Extra"},
    {"kind": "Sweep", "profile": "Circle"},
    {"kind": "Loft", "profile": "Circle", "section": "x.y"},
])
def test_feature_arguments(rpc_module: Any, opts: dict) -> None:
    from rpc_server.features import validate
    with pytest.raises(ValueError):
        validate(dict(body="Body", name="Feature", **opts))


def test_feature_needs_trusted_protocol_20(rpc_module: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": 19},
                               part_design=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).part_design("feature", "Doc", {})
    assert result["mutation_outcome"] == "not_started" and not calls
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.part_design("feature", "Doc", {})
