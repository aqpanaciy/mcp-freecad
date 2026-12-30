"""FC-22 acceptance through typed MCP, including recovery by caller-supplied ID."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from pathlib import Path
from typing import Any


def specification(case: str) -> dict:
    axis = "Z" if case == "P6" else "X"
    spec = {
        "analysis": "linear_static",
        "revision": case + "-01",
        "material": {"young_mpa": 200000, "poisson": 0.3},
        "support": "axial" if case in ("B2", "P6") else "clamp",
        "fixed_face": axis + "_MIN",
        "loaded_face": axis + "_MAX",
        "load": {
            "B1": "-10 N Z",
            "Double": "-20 N Z",
            "B2": "1000 N X",
            "P6": "10000 N Z",
            "Short": "-10 N Z",
        }[case],
        "sizes_mm": [5, 4, 3] if case == "P6" else [6, 4, 3],
    }
    if case == "P6":
        spec["control_mm"] = [40, 10, 22]
    if case == "Short":
        spec.update(sizes_mm=[12, 6, 0.9], control_mm=[10, 10, 10])
        spec["material"]["poisson"] = 0.4989
    return spec


async def exercise(call: Any, folder: Path, part: bool) -> None:
    root = folder / "allowed"
    history = []

    async def invoke(action: str, key: str, error: bool = False, **kw: Any) -> dict:
        reply = json.loads(
            await call(action + "_static_study", run_id=key, error=error, **kw)
        )
        if reply.get("state") != "running":
            history.append([action, key, kw, reply])
            (folder / ("static-part.json" if part else "static-boxes.json")).write_text(
                json.dumps(history, indent=2)
            )
        return reply

    for name in ["P6"] if part else ["B1", "Double", "B2", "Short"]:
        spec = specification(name)
        if part:
            doc = json.loads(
                await call("open_document", path=str(root / "BracketChanged.FCStd"))
            )["document_name"]
        else:
            doc = "Study" + name
            await call("create_document", name=doc)
        args = {
            "doc_name": doc,
            "obj_name": "Body" if part else "Box",
            "output_dir": str(root),
        }
        try:
            if not part:
                length = {"Short": 10, "B2": 100}.get(name, 200)
                await call(
                    "create_object",
                    doc_name=doc,
                    obj_name="Box",
                    obj_type="Part::Box",
                    obj_properties={"Length": length, "Width": 10, "Height": 10},
                )
                await call(
                    "save_document_copy",
                    doc_name=doc,
                    path=str(root / ("Static" + name + ".FCStd")),
                )
            if name == "B1":
                for field, value, code in [
                    ("material", None, "INVALID_MATERIAL"),
                    ("fixed_face", "X_MAX", "INVALID_SUPPORT"),
                    ("support", None, "UNRESTRAINED"),
                    ("load", "10 Pa Z", "INVALID_LOAD"),
                    ("sizes_mm", [3, 2, 0], "INVALID_MESH"),
                    ("analysis", "nonlinear", "UNSUPPORTED_ANALYSIS"),
                ]:
                    bad = dict(spec)
                    if value is None:
                        del bad[field]
                    else:
                        bad[field] = value
                    assert (await invoke("start", "invalid", True, spec=bad, **args))[
                        "code"
                    ] == code
                assert (
                    await invoke(
                        "start",
                        "outside",
                        True,
                        spec=spec,
                        **dict(args, output_dir=str(folder)),
                    )
                )["code"] == "OUTPUT_DIR"
                await invoke("start", "stop", spec=spec, **args)
                assert (await invoke("start", "overlap", True, spec=spec, **args))[
                    "code"
                ] == "BUSY"
                assert (await invoke("cancel", "stop", True))["code"] == "CANCELLED"
            # Ignore the start response and recover via the preallocated ID.
            await invoke("start", name, spec=spec, **args)
            while True:
                result = await invoke("inspect", name, spec=spec)
                if result["state"] == "completed":
                    break
                await asyncio.sleep(0.35)
            path = Path(result["directory"])
            assert json.loads((path / "report.json").read_text()) == {
                k: v for k, v in result.items() if k != "stale"
            }
            assert (
                hashlib.sha256((path / "model.brep").read_bytes()).hexdigest()
                == result["inputs"]["model_sha256"]
            )
            rows = result["levels"]
            assert len(rows) == 3
            if name == "Short":
                assert (
                    not result["suitable_for_comparison"]
                    and "displacement_not_converged" in result["reasons"]
                )
                continue
            assert result["suitable_for_comparison"] and not result["stale"], result
            area = 980 - 0.5 - (1 - math.pi / 4) * 2.25 - 5 * math.pi * 2.25
            target = {
                "B1": -0.16,
                "Double": -0.32,
                "B2": 0.005,
                "P6": 10000 * 22 / (200000 * area),
            }[name]
            for row in rows:
                assert (
                    row["balance_error"] <= 0.01
                    and (path / row["fields"]).stat().st_size
                )
                assert abs(row["displacement_mm"] / target - 1) <= (
                    0.01 if name == "B2" else 0.05
                )
                if name == "B2":
                    assert abs(row["interior_axial_mpa"] / 10 - 1) <= 0.01
            if name == "B1":
                base = rows[-1]["displacement_mm"]
                assert (await invoke("start", name, True, spec=spec, **args))[
                    "code"
                ] == "DUPLICATE_ID"
                for change in (
                    {"material": {"young_mpa": 190000, "poisson": 0.3}},
                    {"load": "-11 N Z"},
                    {"fixed_face": "Y_MIN", "loaded_face": "Y_MAX"},
                ):
                    assert (
                        await invoke("inspect", name, True, spec=dict(spec, **change))
                    )["code"] == "STALE_RESULT"
                await call(
                    "edit_object",
                    doc_name=doc,
                    obj_name="Box",
                    obj_properties={"Length": 201},
                    include_screenshot=False,
                )
                assert (await invoke("inspect", name, True, spec=spec))[
                    "code"
                ] == "STALE_RESULT"
            if name == "Double":
                assert abs(rows[-1]["displacement_mm"] / base / 2 - 1) <= 0.01
        finally:
            await call("close_document", doc_name=doc, discard_changes=True)
