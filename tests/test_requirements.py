from pathlib import Path
from types import SimpleNamespace

import pytest

from freecad_mcp import requirements as req
from freecad_mcp import server

ROW = {
    "id": "width",
    "object": "$model",
    "frame": "world",
    "quantity": "size_x",
    "unit": "mm",
    "expected": 10,
    "tolerance": 0.1,
    "required": True,
}


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"quantity": "axis_angle", "index": 1, "unit": "deg"},
        {"quantity": "volume", "unit": "mm3", "relative": True, "tolerance": 0.01},
    ],
)
@pytest.mark.parametrize(
    "actual,ok", [(9.91, True), (9.9, True), (10.1, True), (10.100001, False)]
)
def test_boundary(changes: dict, actual: float, ok: bool) -> None:
    rows = [dict(ROW, **changes)]
    req.validate(rows)
    report = req.compare(rows, {"width": actual})
    assert report["success"] is ok
    assert report["checks"][0]["limit"] == 0.1


def test_relative_zero() -> None:
    rows = [dict(ROW, relative=True, expected=0)]
    req.validate(rows)
    assert req.compare(rows, {"width": 0})["success"]
    assert not req.compare(rows, {"width": 1e-14})["success"]


@pytest.mark.parametrize(
    "change",
    [
        {"unit": "deg"},
        {"unit": "cm"},
        {"tolerance": -1},
        {"tolerance": float("nan")},
        {"expected": True},
        {"required": "yes"},
        {"index": 1},
        {"quantity": "diameter", "index": 0},
        {"frame": "local"},
        {
            "quantity": "resized_volume",
            "unit": "mm3",
            "parameter": "Body.Label",
            "value_mm": 10,
        },
    ],
)
def test_invalid(change: dict) -> None:
    with pytest.raises(ValueError):
        req.validate([dict(ROW, **change)])


def test_missing_or_duplicate() -> None:
    with pytest.raises(ValueError):
        req.validate([dict(ROW, required=False)])
    with pytest.raises(ValueError):
        req.validate([ROW, ROW])
    with pytest.raises(ValueError):
        req.validate([])
    with pytest.raises(ValueError):
        req.compare([ROW], {})


@pytest.mark.parametrize("required", [True, False])
def test_unsupported(required: bool) -> None:
    rows = [
        ROW,
        dict(
            ROW,
            id="history",
            quantity="solver",
            expected=True,
            tolerance=0,
            unit="exact",
            required=required,
        ),
    ]
    req.validate(rows)
    result = req.compare(rows, {"width": 10, "history": None})
    assert result["checks"][1]["verdict"] == "unsupported"
    assert result["success"] is not required
    assert result["warnings"] == ([] if required else ["history"])


@pytest.mark.parametrize(
    "run",
    [
        {"success": False, "timed_out": True},
        {"success": False, "crashed": True},
        {"success": True},
    ],
)
def test_reader_failure_and_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: dict
) -> None:
    path = tmp_path / "file.step"
    policy = {"mode": "trusted", "project_roots": [str(tmp_path)]}
    conn = SimpleNamespace(get_rpc_status=lambda: {"access_policy": policy})
    monkeypatch.setattr(server, "get_freecad_connection", lambda: conn)
    monkeypatch.setattr(server.state, "rpc_host", "127.0.0.1")
    monkeypatch.setattr(server.state, "restricted_mode", False)
    calls = []

    def mock(*args: object) -> dict:
        calls.append(args)
        return run

    monkeypatch.setattr(req, "run_headless", mock)
    step = b"ISO-10303-21;\nEND-ISO-10303-21;"
    for payload in [b"bad", b"END-ISO-10303-21;", step + b"junk", step + step, step]:
        path.write_bytes(payload)
        response = server.verify_requirements(None, str(path), [ROW]).model_dump(
            by_alias=True
        )
        assert (
            response["isError"]
            and response["structuredContent"]["status"] == "incomplete"
        )
    policy["project_roots"] = []
    denied = server.verify_requirements(None, str(path), [ROW])
    assert denied.model_dump(by_alias=True)["isError"]
    monkeypatch.setattr(server.state, "restricted_mode", True)
    assert (
        "RESTRICTED_MODE"
        in server.verify_requirements(None, str(path), [ROW]).content[0].text
    )
    assert len(calls) == 1
