"""Static study refusal, mesh and worker lifecycle tests."""

import json
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any
from xmlrpc.client import Fault

import pytest
from test_rpc_handlers import rpc_module as rpc_fixture

rpc_module = rpc_fixture

specification = runpy.run_path(str(Path(__file__).parent / "native/static_cases.py"))[
    "specification"
]


@pytest.mark.parametrize(
    "change,code",
    [
        ({"material": {}}, "INVALID_MATERIAL"),
        ({"material": {"young_mpa": True, "poisson": 0.3}}, "INVALID_MATERIAL"),
        ({"fixed_face": "Face1"}, "INVALID_SUPPORT"),
        ({"support": None}, "UNRESTRAINED"),
        ({"support": "axial"}, "INVALID_LOAD"),
        ({"loaded_face": "Y_MAX"}, "INVALID_FACE"),
        ({"load": "10 kN Z"}, "INVALID_LOAD"),
        ({"load": "NaN N X"}, "INVALID_LOAD"),
        ({"sizes_mm": [2, 2, 1]}, "INVALID_MESH"),
        ({"sizes_mm": [3, 2, True]}, "INVALID_MESH"),
        ({"sizes_mm": [3, 2, float("nan")]}, "INVALID_MESH"),
        ({"analysis": "plastic"}, "UNSUPPORTED_ANALYSIS"),
        ({"contact": True}, "UNSUPPORTED_ANALYSIS"),
        ({"control_mm": [1, 2]}, "INVALID_CONTROL"),
        ({"revision": ""}, "INVALID_REVISION"),
    ],
)
def test_invalid_spec(rpc_module: Any, change: dict, code: str) -> None:
    from rpc_server.static_study import StaticStudy

    study = StaticStudy()
    opts = {"run_id": "invalid", "spec": dict(specification("B1"), **change)}
    result = study.operation(None, (), "static_start", opts)
    assert result["code"] == code and study.job is None


def test_restricted(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    for action in ("static_start", "static_cancel", "static_inspect"):
        with pytest.raises(Fault, match="RESTRICTED_MODE"):
            rpc.beam_study(action, {})


def test_snapshot(rpc_module: Any) -> None:
    from rpc_server.static_study import validate

    spec = specification("P6")
    snapshot = validate(spec)
    spec["material"]["young_mpa"] = 1
    spec["sizes_mm"].clear()
    spec["control_mm"].clear()
    assert snapshot == validate(specification("P6"))


@pytest.mark.parametrize(
    "flag", ["no_refinement", "displacement_not_converged", "unbalanced_forces"]
)
def test_quality(rpc_module: Any, flag: str) -> None:
    from rpc_server.static_study import quality

    rows = [
        {"elements": i, "displacement_mm": 1.0, "balance_error": 0.001}
        for i in [3, 4, 5]
    ]
    assert quality(rows)["suitable_for_comparison"]
    rows[-1].update(
        {
            "no_refinement": {"elements": 4},
            "displacement_not_converged": {"displacement_mm": 1.03},
            "unbalanced_forces": {"balance_error": 0.011},
        }[flag]
    )
    assert quality(rows)["reasons"] == [flag]


def test_mesh(rpc_module: Any, tmp_path: Path) -> None:
    from rpc_server.static_mesh import read_mesh, surface

    points = dict(
        enumerate(
            [(0, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0.5, 0), (0, 0.5, 0.5), (0, 0, 0.5)]
        )
    )
    assert list(surface(points, [list(points)], 0, 0, 0.5).values()) == [
        0,
        0,
        0,
        1 / 3,
        1 / 3,
        1 / 3,
    ]
    with pytest.raises(ValueError):
        surface(points, [list(points)], 0, 0, 0.6)
    path = tmp_path / "solid.msh"
    path.write_text("$Nodes\n80001\n")
    with pytest.raises(ValueError):
        read_mesh(path)


@pytest.mark.parametrize("code", ["TIMEOUT", "SOLVER_ERROR", "CANCELLED"])
def test_worker_reaps_child(
    rpc_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    from rpc_server.static_study import StaticJob, StaticStudy

    original = subprocess.Popen
    children = []

    def launch(argv: list, **kwargs: Any) -> Any:
        body = (
            "raise SystemExit(7)"
            if code == "SOLVER_ERROR"
            else "import time;time.sleep(30)"
        )
        proc = original([sys.executable, "-c", body], **kwargs)
        children.append(proc)
        if code == "CANCELLED":
            job.cancel.set()
        return proc

    monkeypatch.setattr(subprocess, "Popen", launch)
    job = StaticJob(tmp_path, specification("B2"), tmp_path, 2, "test")
    monkeypatch.setattr(job, "solve", lambda *_: job.execute(tmp_path, "ccx", []))
    study = StaticStudy()
    study.job = job
    job.thread.start()
    job.thread.join(8)
    assert (
        not job.thread.is_alive()
        and len(children) == 1
        and children[0].poll() is not None
    )
    result = study.operation(None, (), "static_inspect", {"run_id": "test"})
    assert result["code"] == code and not result["success"] and "levels" not in result
    assert json.loads((tmp_path / "report.json").read_text()) == result
