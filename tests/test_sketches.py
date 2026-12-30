"""Protocol admission and preflight for Sketcher tools."""
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [11, 22, "12", None, True])
def test_require_sketch_protocol(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               sketch_operation=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).sketch_operation("plate", "Doc", {})
    assert result["mutation_outcome"] == "not_started" and not calls


@pytest.mark.parametrize("protocol", [11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21])
def test_plate_compatibility(protocol: int) -> None:
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               plate_parameters=lambda *args: {"success": True})
    with running_server(listener) as (host, port):
        assert FreeCADConnection(host, port).plate_parameters("read", "Doc", {})["success"]


def test_rollback_roundoff_only(rpc_module: Any) -> None:
    from rpc_server.sketches import restored
    old = {"end": [100.0, 60.0], "dof": 0}
    assert restored(old, {"end": [100.0, 60.00000000000001], "dof": 0})
    assert not restored(old, {"end": [100.0, 60.000001], "dof": 0})
    assert not restored(old, {"end": [100.0, 60.0], "dof": 1})


def test_restricted_sketches(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.sketch_operation("create", "Doc", {})


@pytest.mark.parametrize("lines,circles,construction", [
    ([], [], []), ([[0, 0, 0, 0]], [], []), ([[0, 0, 1]], [], []),
    ([], [[0, 0, -1]], []), ([], [[0, 0, True]], []), ([], [[0, 0, float("inf")]], []),
    ([[0, 0, 1, 1]], [], [-1]), ([], [[0, 0, 1]], [1]), ([], [[0, 0, 1]], [False]),
])
def test_invalid_geometry(rpc_module: Any, lines: list, circles: list, construction: list) -> None:
    from rpc_server.sketches import validate_geometry
    with pytest.raises(ValueError):
        validate_geometry(lines, circles, construction)


@pytest.fixture
def sketch(rpc_module: Any) -> Any:
    from rpc_server.sketches import CIRCLE, LINE
    return SimpleNamespace(GeometryCount=4, Geometry=[
        SimpleNamespace(TypeId=t) for t in (LINE, LINE, CIRCLE, CIRCLE)])


@pytest.mark.parametrize("kind,options,expected", [
    ("Horizontal", {"first": 0}, (0,)),
    ("Vertical", {"first": 1}, (1,)),
    ("Coincident", {"first": 0, "first_pos": 1, "second": -1, "second_pos": 1}, (0, 1, -1, 1)),
    ("Coincident", {"first": 0, "first_pos": 2, "second": 1, "second_pos": 1}, (0, 2, 1, 1)),
    ("Equal", {"first": 2, "second": 3}, (2, 3)),
    ("DistanceX", {"first": 2, "first_pos": 3, "value_mm": 4}, (2, 3, 4.0)),
    ("DistanceY", {"first": 1, "value_mm": -2}, (1, -2.0)),
    ("Diameter", {"first": 3, "value_mm": 8}, (3, 8.0)),
])
def test_constraint_mapping(sketch: Any, kind: str, options: dict, expected: tuple) -> None:
    from rpc_server.sketches import constraint_args
    assert constraint_args(sketch, dict(kind=kind, **options)) == (kind, *expected)


@pytest.mark.parametrize("options", [
    dict(kind="Block", first=0), dict(kind="Horizontal", first=3), dict(kind="Vertical", first=-1),
    dict(kind="Vertical", first=True), dict(kind="Horizontal", first=4), dict(kind="Equal", first=0, second=2),
    dict(kind="Equal", first=2, second=2), dict(kind="Diameter", first=0, value_mm=2),
    dict(kind="Diameter", first=2, value_mm=0), dict(kind="DistanceX", first=2, value_mm=10),
    dict(kind="Coincident", first=0, first_pos=3, second=1, second_pos=1),
])
def test_invalid_constraint(sketch: Any, options: dict) -> None:
    from rpc_server.sketches import constraint_args
    with pytest.raises(ValueError):
        constraint_args(sketch, options)


@pytest.mark.parametrize("opts", [
    {"arcs": [[0, 0, 0, 0, 90]]}, {"arcs": [[0, 0, 1, 0, 360]]},
    {"arcs": [[0, 0, 1, float("nan"), 90]]}, {"ellipses": [[0, 0, 1, 2, 0]]},
    {"ellipses": [[0, 0, 2, 0, 30]]}, {"offset_mm": [1, 2]},
    {"bsplines": [[[0,0], [1,1], [1,1], [2,0]]]},
    {"bsplines": [[[0,0], [1,1], [2,1], [0,0]]]},
    {"bsplines": [[[0,0], [1,1], [2,1], [False,0]]]},
    {"bsplines": [[[0,0], [1,1], [2,1]]]},
])
def test_bad_curve_inputs(rpc_module: Any, opts: dict) -> None:
    from rpc_server.sketches import validate_geometry
    with pytest.raises(ValueError):
        validate_geometry([], [[0,0,2]], [], **opts)


def test_legacy_addon_cannot_ignore_new_arguments() -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": 18},
                               sketch_operation=lambda *args: calls.append(args) or {"success":True})
    with running_server(listener) as (host, port):
        client = FreeCADConnection(host, port)
        for opts in ({"arcs": [[0,0,5,0,90]]}, {"require_closed": True}, {"offset_mm":[1,2,3]},
                     {"parameter": "Bore"}, {"kind": "Radius"}):
            result = client.sketch_operation("create", "Doc", opts)
            assert result["mutation_outcome"] == "not_started" and not calls
        assert client.sketch_operation("inspect", "Doc", {"name":"Legacy"})["success"]
        assert len(calls) == 1
