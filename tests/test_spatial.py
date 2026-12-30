"""Spatial joint and hierarchy validation without a GUI."""

from copy import deepcopy
from typing import Any
from xmlrpc.client import Fault

import pytest
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.fixture
def spatial(request: pytest.FixtureRequest) -> Any:
    request.getfixturevalue("rpc_module")
    from rpc_server import spatial

    return spatial


def node(name: str = "Rod", joint: str = "Slider") -> dict:
    return {"name": name, "joint": joint, "part": {}, "parent": "Root"}


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Root"},
        {"name": "Rod"},
        {"name": "bad/path"},
        {"parent": "Rod"},
        {"parent": "NoSuchGroup"},
        {"module": "Empty"},
        {"value": 1},
        {"joint": "Ball"},
    ],
)
def test_bad_structure(spatial: Any, change: dict) -> None:
    with pytest.raises(ValueError):
        spatial.inputs([node(), dict(node("Other"), **change)])


def test_parent_first(spatial: Any) -> None:
    group = {"name": "Module", "parent": "Root", "module": "Unit", "joint": "Fixed"}
    children = [dict(node("A"), parent="Module"), dict(node("B"), parent="Module")]
    spatial.inputs([group, *children])
    for rows in (
        [group, node(), node("Other")],
        [*children, group],
        [],
        [group, children[0]],
    ):
        with pytest.raises(ValueError):
            spatial.inputs(rows)


@pytest.mark.parametrize(
    "kind,key",
    [
        ("Fixed", "translation_mm"),
        ("Fixed", "rotation_deg"),
        ("Revolute", "translation_mm"),
        ("Slider", "rotation_deg"),
    ],
)
def test_dof(spatial: Any, kind: str, key: str) -> None:
    rows = [node("Joint", kind)]
    with pytest.raises(ValueError, match="Joint"):
        spatial.drive(rows, [{"id": "Move", "joint": "Joint", key: 5}])
    assert "value" not in rows[0]


@pytest.mark.parametrize("amount", [True, None, "1", float("inf"), float("nan")])
def test_invalid_motion(spatial: Any, amount: Any) -> None:
    with pytest.raises(ValueError):
        spatial.drive(
            [node()], [{"id": "Go", "joint": "Rod", "translation_mm": amount}]
        )


def test_simultaneous_commands(spatial: Any) -> None:
    rows = [node(), node("Disk", "Revolute")]
    saved = deepcopy(rows)
    slide = {"id": "A", "joint": "Rod", "translation_mm": -4}
    turn = {"id": "B", "joint": "Disk", "rotation_deg": 30}
    for conflict in [
        dict(slide, id="C", translation_mm=2),
        dict(turn, id="A"),
        dict(turn, id="D", joint="Unknown"),
    ]:
        with pytest.raises(ValueError):
            spatial.drive(rows, [slide, turn, conflict])
        assert rows == saved
    spatial.drive(rows, [slide, turn])
    assert [r["value"] for r in rows] == [-4, 30]


@pytest.mark.parametrize("op", ["spatial_create", "spatial_drive"])
def test_direct_restriction(request: pytest.FixtureRequest, op: str) -> None:
    rpc = request.getfixturevalue("rpc_module").FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.assembly_operation(op, {})
