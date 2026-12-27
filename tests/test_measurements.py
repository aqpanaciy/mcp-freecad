"""Protocol, document scope and typed MCP responses for measurements."""
import json
from types import SimpleNamespace
from typing import Any

import pytest

from freecad_mcp import server
from freecad_mcp.freecad_client import FreeCADConnection
from freecad_mcp.server_state import ServerState
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [8, None, "9", True])
def test_old_measurement_protocol_is_rejected_before_query(protocol: object) -> None:
    calls = []
    listener = SimpleNamespace(
        get_rpc_status=lambda: {"protocol_version": protocol},
        measure_geometry=lambda *args: calls.append(args),
    )
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).measure_geometry("inspect_shape", "Doc", "Box")
    assert result["code"] == "UNSUPPORTED_MEASUREMENT"
    assert not calls


def test_restricted_measurements_check_scope_before_read(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    doc = rpc_module.FreeCAD.getDocument("Doc")
    doc.Name = "Doc"
    doc.getObject = lambda _: pytest.fail("unscoped read")
    args = ["measure_distance", "Doc", "Box", "world", "Other"]
    assert rpc.restricted_call("measure_geometry", args)["code"] == "RESTRICTED_MODE"
    assert rpc.measure_geometry(*args)["code"] == "RESTRICTED_MODE"
    rpc._policy.created.append(doc)
    doc.getObject = lambda _: None
    assert rpc.restricted_call("measure_geometry", args)["code"] == "OBJECT_NOT_FOUND"
    assert rpc.measure_geometry("inspect_shape", "Missing", "Box")["code"] == "DOCUMENT_NOT_FOUND"


@pytest.mark.parametrize(("op", "kwargs", "expected"), [
    ("inspect_shape", {"frame": "local"}, ("local", None, None)),
    ("measure_distance", {"other_obj_name": "B"}, ("world", "B", None)),
    ("get_mass_properties", {"density_kg_m3": 7850}, ("world", None, 7850)),
])
def test_mcp_measurement_contract(monkeypatch: pytest.MonkeyPatch, op: str, kwargs: dict,
                                  expected: tuple) -> None:
    calls = []
    result = {"success": True, "volume": 600.0, "units": {"volume": "mm³"}, "mass": None}
    conn = SimpleNamespace(measure_geometry=lambda *args: calls.append(args) or result)
    monkeypatch.setattr(server, "get_freecad_connection", lambda: conn)
    monkeypatch.setattr(server, "state", ServerState())
    reply = getattr(server, op)(None, "Doc", "Box", **kwargs).model_dump(by_alias=True)
    assert calls == [(op, "Doc", "Box", *expected)]
    assert not reply["isError"]
    assert reply["structuredContent"] == json.loads(reply["content"][0]["text"]) == result
    assert type(reply["structuredContent"]["volume"]) is float


def test_missing_object_is_a_structured_tool_error(monkeypatch: pytest.MonkeyPatch) -> None:
    result = {"success": False, "code": "OBJECT_NOT_FOUND", "error": "Removed"}
    monkeypatch.setattr(server, "get_freecad_connection", lambda: SimpleNamespace(
        measure_geometry=lambda *args: result))
    monkeypatch.setattr(server, "state", ServerState())
    reply = server.inspect_shape(None, "Doc", "Removed").model_dump(by_alias=True)
    assert reply["isError"] and reply["structuredContent"] == result
