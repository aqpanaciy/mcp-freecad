"""Independent acceptance rules, failure paths and project policy."""
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from freecad_mcp import server, validation

P1 = dict(L=100, W=60, T=5, D=6, E=10)


@pytest.mark.parametrize("native", [True, False])
def test_mandatory_metrics_and_inclusive_limits(native: bool) -> None:
    expected = validation.references(P1, native)
    actual = {name: row[0] for name, row in expected.items()}
    assert validation.verdict(expected, actual)["success"]
    assert ("bindings" in expected) == native
    for name in expected:
        incomplete = actual.copy()
        del incomplete[name]
        assert not validation.verdict(expected, incomplete)["success"], name
    for sign in (-1, 1):
        tolerance = expected["thickness"][2]
        actual["thickness"] = 5 + sign*tolerance
        assert validation.verdict(expected, actual)["success"]
        actual["thickness"] += sign*1e-8
        assert not validation.verdict(expected, actual)["success"]
    assert not validation.verdict({}, {})["success"]


@pytest.mark.parametrize("value", [True, -1, 0, float("inf"), float("nan"), "1", None])
def test_invalid_spec(value: Any) -> None:
    with pytest.raises(ValueError):
        validation.validate_spec(dict(P1, T=value))


@pytest.mark.parametrize("changes", [dict(E=3), dict(E=27), dict(X=10)])
def test_bad_layout(changes: dict) -> None:
    with pytest.raises(ValueError):
        validation.validate_spec({**P1, **changes})


def test_project_policy(tmp_path: Path) -> None:
    path = tmp_path / "ok.step"
    path.touch()
    policy = dict(mode="trusted", project_roots=[str(tmp_path)])
    assert validation.checked_path(str(path), policy) == path.resolve()
    for bad in (dict(policy, mode="restricted"), dict(policy, project_roots=[])):
        with pytest.raises(PermissionError):
            validation.checked_path(str(path), bad)
    with pytest.raises(PermissionError):
        validation.checked_path(str(tmp_path / ".." / tmp_path.name / path.name), policy)


@pytest.mark.parametrize("run", [
    {"success": False, "timed_out": True, "error": "interrupted"},
    {"success": True},  # zero exit without output
    {"success": False, "crashed": True},
])
def test_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: dict) -> None:
    path = tmp_path / "release.step"
    policy = dict(mode="trusted", project_roots=[str(tmp_path)])
    conn = SimpleNamespace(get_rpc_status=lambda: {"access_policy": policy})
    monkeypatch.setattr(server, "get_freecad_connection", lambda: conn)
    monkeypatch.setattr(server.state, "rpc_host", "127.0.0.1")
    monkeypatch.setattr(server.state, "restricted_mode", False)
    monkeypatch.setattr(validation, "run_headless", lambda *args: run)
    for payload in (None, b"broken", b"END-ISO-10303-21;"):
        if payload:
            path.write_bytes(payload)
        response = server.validate_geometry(None, str(path), P1)
        payload_result = response.model_dump(by_alias=True)
        assert payload_result["isError"] and payload_result["structuredContent"]["status"] == "incomplete"
        assert not payload_result["structuredContent"]["success"]
    monkeypatch.setattr(server.state, "restricted_mode", True)
    assert "RESTRICTED_MODE" in server.validate_geometry(None, str(path), P1).content[0].text
