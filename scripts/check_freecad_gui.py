"""Opt-in Windows desktop check. Run with the Python environment under test."""
import argparse
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from typing import Any
from xmlrpc.client import Fault, ServerProxy

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from freecad_mcp.freecad_client import _TimeoutTransport

ROOT = Path(__file__).resolve().parents[1]
ADDRESS = ("127.0.0.1", int(os.environ.get("FC_TEST_PORT", "9875")))


def check_offline() -> None:
    with socket.socket() as sock:
        sock.settimeout(1)
        if sock.connect_ex(ADDRESS) == 0:
            raise RuntimeError(f"RPC port {ADDRESS[1]} is in use")


def compare_measurements(expected: Any, actual: Any, path: str = "") -> None:
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and expected.keys() == actual.keys(), path
        for key, value in expected.items():
            compare_measurements(value, actual[key], path + "." + key)
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(expected) == len(actual), path
        for i, value in enumerate(expected):
            compare_measurements(value, actual[i], f"{path}[{i}]")
    elif type(expected) in (float, int):
        assert type(actual) is type(expected), path
        if path.endswith((".volume", ".mass", ".area")):
            assert math.isclose(expected, actual, rel_tol=1e-6), path
        else:
            assert abs(expected - actual) <= 1e-4, path
    else:
        assert actual == expected, path


async def check_drawing(call: Any, root: Path, doc: str, rev: str) -> dict:
    opts = dict(doc_name=doc, revision=rev)
    bad = await call("export_drawing_package", directory=str(root.parent), error=True, **opts)
    assert json.loads(bad)["mutation_outcome"] == "not_started"
    result = json.loads(await call("export_drawing_package", directory=str(root), **opts))
    path = Path(result["directory"])
    assert result["mutation_outcome"] == "published" and path.parent == root
    checked = await call("verify_drawing_package", directory=str(path), **opts)
    assert json.loads(checked)["sha256"] == result["sha256"]
    if rev == "A1":
        changed = shutil.copytree(path, root/"tampered")
        rows = json.loads((changed/"bom.json").read_bytes())
        rows[0]["revision"] = "2"
        (changed/"bom.json").write_text(json.dumps(rows))
        bad = await call("verify_drawing_package", directory=str(changed), error=True, **opts)
        assert json.loads(bad)["code"] == "DRAWING_ERROR"
    return result


async def check_beam(call: Any, folder: Path) -> None:
    root = folder / "allowed" / "B1"
    root.mkdir()
    history = []

    async def invoke(action: str, error: bool = False, **kwargs: Any) -> dict:
        data = json.loads(await call(action + "_beam_study", error=error, **kwargs))
        history.append(data)
        (folder/"beam.json").write_text(json.dumps(history, indent=2))
        return data

    obj = dict(doc_name="BeamTest", obj_name="Box")
    await call("create_document", name="BeamTest")
    await call("create_object", **obj, obj_type="Part::Box",
               obj_properties=dict(Length=200, Width=10, Height=10))
    await call("save_document_copy", doc_name="BeamTest", path=str(root/"B1.FCStd"))
    opts = dict(**obj, output_dir=str(root), young_mpa=200000, poisson=.3,
                fixed_face="X_MIN", load="10 N", refinement=1)
    for key, code in [("load", "INVALID_LOAD"), ("young_mpa", "INVALID_MATERIAL"),
                      ("fixed_face", "INVALID_SUPPORT"), ("refinement", "INVALID_MESH")]:
        bad = dict(opts)
        if key == "load":
            bad[key] = "10"
        else:
            del bad[key]
        assert (await invoke("start", True, **bad))["code"] == code
    assert not list(root.glob("beam-*"))
    run = await invoke("start", **dict(opts, refinement=6))
    stopped = await invoke("cancel", True, run_id=run["run_id"])
    assert stopped["code"] == "INTERRUPTED" and "mean_tip_z_mm" not in stopped
    rows = []
    for n, force in [(1,10), (2,10), (4,10), (4,10), (4,20)]:
        run = await invoke("start", **dict(opts, refinement=n, load=f"{force} N"))
        while True:
            result = await invoke("inspect", run_id=run["run_id"])
            if result["state"] == "completed":
                break
            await asyncio.sleep(.1)
        assert result["balance_error"] <= .01 and result["mean_tip_z_mm"] < 0
        rows.append(result)
    assert rows[0]["elements"] < rows[1]["elements"] < rows[2]["elements"]
    assert abs(rows[2]["mean_tip_z_mm"] / -.16 - 1) <= .05
    assert abs(rows[1]["mean_tip_z_mm"] / rows[2]["mean_tip_z_mm"] - 1) <= .02
    assert rows[2]["input_sha256"] == rows[3]["input_sha256"]
    assert rows[2]["mean_tip_z_mm"] == rows[3]["mean_tip_z_mm"]
    assert rows[3]["mesh_sha256"] == rows[4]["mesh_sha256"]
    assert abs(rows[4]["mean_tip_z_mm"] / rows[3]["mean_tip_z_mm"] / 2 - 1) <= .01
    assert (await invoke("inspect", True, run_id=rows[3]["run_id"]))["code"] == "UNKNOWN_RUN"
    await call("edit_object", **obj, obj_properties={"Length": 210}, include_screenshot=False)
    stale = await invoke("inspect", True, run_id=run["run_id"])
    assert stale["stale"] and "mean_tip_z_mm" not in stale
    await call("close_document", doc_name="BeamTest", discard_changes=True)


async def check_assembly(call: Any, folder: Path, phase: str) -> None:
    root = folder / "allowed"
    kit = root / "relocated"
    saved = root / "A1.FCStd"
    history = []

    async def invoke(tool: str, **args: Any) -> dict:
        value = json.loads(await call(tool, **args))
        history.append(value)
        return value

    if phase == "trusted":
        doc = "Stack"
        await call("create_document", name=doc)
        names = []
        for sku in ("SHAFT-10X40", "BUSHING-20X30", "WASHER-20X2", "WASHER-20X2"):
            pin = dict(catalog_dir=str(kit), sku=sku, revision="1")
            item = (await invoke("search_components", **pin))["items"][0]
            inserted = await invoke("insert_component", doc_name=doc, **pin, sha256=item["sha256"])
            names.append(inserted["object_name"])
        result = await invoke("create_assembly", doc_name=doc, shaft=names[0],
                              offsets_mm=dict(zip(names[1:], [5, 3, 35])))
        assert result["solver"]["return_code"] == 0 and result["interference_free"]
        drawing = await check_drawing(call, root, doc, "A1")
        assert drawing["model"]["bom"] == [dict(row, position=i) for i, row in enumerate(result["bom"], 1)]
        await call("save_document_copy", doc_name=doc, path=str(saved))
    else:
        doc = (await invoke("open_document", path=str(saved)))["document_name"]
        data = await invoke("inspect_assembly", doc_name=doc)
        assert len(data["pairs"]) == 6 and data["interference_free"] and data["solver"]["dof"] == 3
        assert [row["quantity"] for row in data["bom"]] == [1, 1, 2]
        sleeve = data["instances"][1]["object_name"]
        assert (await invoke("solve_assembly", doc_name=doc))["solver"]["return_code"] == 0
        args = dict(doc_name=doc, component=sleeve)
        bad = await invoke("set_assembly_joint", **args, enabled=True, radial_mm=.3, error=True)
        assert bad["conflicts"] and bad["mutation_outcome"] == "not_started"
        defect = await invoke("set_assembly_joint", **args, enabled=False, radial_mm=.3)
        assert not defect["interference_free"] and defect["pairs"][0]["common_mm3"] > 0
        await call("save_document_copy", doc_name=doc, path=str(root / "Defect.FCStd"))
        restored = await invoke("set_assembly_joint", **args, enabled=True)
        assert restored["interference_free"] and restored["solver"]["dof"] == 3
        for sku in ("BUSHING-24X36", "BUSHING-20X30"):
            pin = dict(catalog_dir=str(root / "later"), sku=sku, revision="2")
            item = (await invoke("search_components", **pin))["items"][0]
            bad_size = sku == "BUSHING-24X36"
            updated = await invoke("replace_assembly_component", **args, **pin, sha256=item["sha256"],
                                   error=bad_size)
            if bad_size:
                assert updated["mutation_outcome"] == "not_started"
                assert (await invoke("inspect_assembly", doc_name=doc))["bom"] == data["bom"]
            else:
                assert updated["bom"][0]["revision"] == "2"
    await call("close_document", doc_name=doc, discard_changes=True)
    (folder / f"assembly-{phase}.json").write_text(json.dumps(history, indent=2))


async def check_catalog(call: Any, folder: Path, phase: str) -> None:
    root = folder / "allowed"
    kit = root / "kit"
    moved = root / "relocated"
    saved = root / "Instances.FCStd"
    history = []

    async def invoke(tool: str, **args: Any) -> dict:
        value = json.loads(await call(tool, **args))
        history.append(value)
        return value

    if phase == "trusted":
        doc = "Instances"
        await call("create_document", name=doc)
        legacy = await invoke("search_components")
        assert any(i["family"] == "parts_library" and i["file"] == "Legacy.FCStd" for i in legacy["items"])
        denied = await invoke("search_components", catalog_dir=str(folder), error=True)
        assert denied["mutation_outcome"] == "not_started"
        hits = await invoke("search_components", catalog_dir=str(kit), family="washer")
        assert hits["match"] == "ambiguous" and len(hits["items"]) == 2
        pin = dict(catalog_dir=str(kit), sku="WASHER-20X2", revision="1")
        exact = await invoke("search_components", **pin)
        assert exact["match"] == "unique"
        item = exact["items"][0]
        bad = await invoke("insert_component", doc_name=doc, **pin, sha256="0"*64, error=True)
        assert bad["mutation_outcome"] == "not_started"
        washers = [await invoke("insert_component", **pin, doc_name=doc, sha256=item["sha256"],
                                position_mm=[0, 0, z]) for z in (3, 35)]
        assert washers[0]["instance"] != washers[1]["instance"]
        await call("edit_object", doc_name=doc, obj_name=washers[0]["object_name"],
                   obj_properties={"Placement": {"Base": {"z": 4}}}, include_screenshot=False)
        audit = await invoke("audit_component_links", doc_name=doc, catalog_dir=str(kit))
        assert [row["position_mm"][2] for row in audit["links"]] == [4, 35]
        assert hashlib.sha256((kit / item["file"]).read_bytes()).hexdigest() == item["sha256"]
        await call("save_document_copy", doc_name=doc, path=str(saved))
        await call("close_document", doc_name=doc, discard_changes=True)
        kit.rename(moved)
    else:
        doc = (await invoke("open_document", path=str(saved)))["document_name"]
        previous = json.loads((folder / "catalog-trusted.json").read_text())[-1]
        audit = await invoke("audit_component_links", doc_name=doc, catalog_dir=str(moved))
        assert audit == previous
        broken = root / "substituted"
        shutil.copytree(moved, broken)
        shutil.copyfile(broken / "WASHER-24X3-r1.FCStd", broken / "WASHER-20X2-r1.FCStd")
        bad = await invoke("audit_component_links", doc_name=doc, catalog_dir=str(broken), error=True)
        assert len(bad["links"]) == 2 and not any(i["resolved"] for i in bad["links"])
        await call("close_document", doc_name=doc, discard_changes=True)
    (folder / f"catalog-{phase}.json").write_text(json.dumps(history, indent=2))


async def check_curves(call: Any, folder: Path, phase: str) -> None:
    path = str(folder / "allowed" / "AdvancedSketch.FCStd")
    history = []
    name = "AdvancedSketch"

    async def invoke(tool: str, **args: Any) -> dict:
        value = json.loads(await call(tool, doc_name=name, **args))
        history.append(value)
        return value

    if phase == "trusted":
        await call("create_document", name=name)
        await invoke(
            "create_sketch",
            name="Curves",
            plane="YZ",
            offset_mm=[7, -3, 11],
            arcs=[[3, 2, 5, 0, 90]],
            ellipses=[[25, 10, 8, 3, 30]],
            bsplines=[[[0, 0], [4, 12], [12, 8], [16, 0]]],
        )
        await invoke(
            "create_sketch",
            name="Slot",
            lines=[[0, -5, 30, -5], [30, 5, 0, 5], [0, 0, 30, 0]],
            construction=[2],
            arcs=[[30, 0, 5, -90, 180], [0, 0, 5, 90, 180]],
            require_closed=True,
        )
        for changes in ({"arcs": [[0, 0, 0, 0, 90]]}, {"bsplines": [[[0, 0], [1, 1]]]}):
            bad = await invoke("create_sketch", name="Rejected", error=True, **changes)
            assert bad["mutation_outcome"] == "not_started"
        for lines in ([[0, 0, 10, 0]], [[0, 0, 3, 3], [3, 3, 0, 3], [0, 3, 3, 0], [3, 0, 0, 0]]):
            bad = await invoke(
                "create_sketch", name="Rejected", lines=lines, require_closed=True, error=True
            )
            assert bad["mutation_outcome"] == "rolled_back"
        await invoke(
            "create_named_parameters",
            definitions={"Bore": {"dimension": "length", "value": 5, "positive": True}},
        )
        await invoke("create_sketch", name="Linked", circles=[[0, 0, 5]])
        await invoke(
            "add_sketch_constraint",
            name="Linked",
            kind="Coincident",
            first=0,
            first_pos=3,
            second=-1,
            second_pos=1,
        )
        await invoke(
            "add_sketch_constraint", name="Linked", kind="Radius", first=0, parameter="Bore"
        )
        await invoke("update_named_parameters", values={"Bore": "7 mm"})
        bad = await invoke(
            "add_sketch_constraint", name="Linked", kind="Radius", first=0, value_mm=8, error=True
        )
        assert (
            bad["diagnostics"]["solver_state"] == "conflict"
            and bad["mutation_outcome"] == "rolled_back"
        )
        await invoke("save_document_copy", path=path)
    else:
        name = json.loads(await call("open_document", path=path))["document_name"]
    curves = await invoke("inspect_sketch", name="Curves", require_closed=False)
    assert curves["dof"] > 0 and not curves["solid_ready"]
    arc, ellipse, curve = curves["geometry"]
    assert math.dist(arc["world"]["start"], [7, 5, 13]) < 1e-6
    assert math.dist(ellipse["world"]["center"], [7, 22, 21]) < 1e-6
    assert math.dist(curve["samples"][2], [8, 7.5, 0]) < 1e-6
    slot = await invoke("inspect_sketch", name="Slot")
    assert slot["contour_count"] == 1 and abs(slot["area_mm2"] - 300 - 25 * math.pi) < 1e-4
    state = await invoke("inspect_sketch", name="Linked")
    assert (
        state["fully_constrained"]
        and len(state["constraints"]) == 2
        and abs(state["area_mm2"] - 49 * math.pi) < 1e-5
    )
    await invoke("close_document", discard_changes=True)
    (folder / ("curves-" + phase + ".json")).write_text(json.dumps(history, indent=2))


async def check_named(call: Any, folder: Path, phase: str) -> None:
    history = []
    path = str(folder / "allowed" / "NamedPlate.FCStd")

    async def invoke(tool: str, **args: Any) -> dict:
        value = json.loads(await call(tool, **args))
        history.append(value)
        return value

    if phase == "trusted":
        doc, other = "NamedPlate", "NamedOther"
        await call("create_document", name=doc)
        await call("create_document", name=other)
        await invoke("create_cube_body", doc_name=other, side_mm=20)
        await invoke(
            "create_part_design_plate", doc_name=doc, values=dict(L=150, W=90, T=12, D=8, E=15)
        )
        defs = {
            k: {"dimension": "length", "value": v}
            for k, v in {
                "Span": "15 cm",
                "Margin": "5 mm",
                "Clear": "=Span-Margin",
                "Half": "=Clear/2",
            }.items()
        }
        independent = await invoke("create_named_parameters", doc_name=other, definitions=defs)
        defs.update(
            X2={"dimension": "length", "value": "=L-E"},
            Y2={"dimension": "length", "value": "=W-E"},
            A={"dimension": "area", "value": "=L*W"},
        )
        initial = await invoke(
            "create_named_parameters", doc_name=doc, definitions=defs, bind_plate=True
        )
        assert independent["parameters"]["Span"]["id"] != initial["parameters"]["Span"]["id"]
        await invoke(
            "update_named_parameters", doc_name=other, values={"Span": "0.2 m", "Margin": "1 cm"}
        )
        rows = (await invoke("get_named_parameters", doc_name=other))["parameters"]
        assert rows["Clear"]["value"] == 190 and rows["Half"]["value"] == 95
        assert (await invoke("get_named_parameters", doc_name=doc))["parameters"] == initial[
            "parameters"
        ]
        for values, reason in [
            ({"W": 110, "T": 0}, "positive"),
            ({"Clear": "=Half"}, "Cycle"),
            ({"Half": "=Span/0"}, "zero"),
            ({"Half": "=Unknown"}, "Missing"),
        ]:
            result = await invoke(
                "update_named_parameters", doc_name=doc, values=values, error=True
            )
            assert result["mutation_outcome"] == "not_started" and reason in result["error"]
        rename = await invoke(
            "update_named_parameters",
            doc_name=doc,
            values={"W": 110},
            rename={"Span": "Other"},
            error=True,
        )
        assert rename["mutation_outcome"] == "not_started"
        assert (await invoke("get_named_parameters", doc_name=doc))["parameters"] == initial[
            "parameters"
        ]
        used = await invoke("update_named_parameters", doc_name=other, remove=["Span"], error=True)
        assert "Clear" in used["consumers"]
        await invoke("update_named_parameters", doc_name=doc, values={"W": "11 cm"})
        await call("save_document_copy", doc_name=doc, path=path)
        await call("close_document", doc_name=other, discard_changes=True)
    else:
        doc = (await invoke("open_document", path=path))["document_name"]
    state = await invoke("get_named_parameters", doc_name=doc)
    rows = state["parameters"]
    assert [rows[k]["value"] for k in ("X2", "Y2", "A")] == [135, 95, 16500]
    assert math.isclose(state["plate"]["volume_mm3"], (150 * 110 - math.pi * 64) * 12)
    assert sorted(h["center_mm"] for h in state["plate"]["holes"]) == [
        [15, 15],
        [15, 95],
        [135, 15],
        [135, 95],
    ]
    if phase == "readback":
        assert rows == json.loads((folder / "named-trusted.json").read_bytes())[-1]["parameters"]
    await call("close_document", doc_name=doc, discard_changes=True)
    (folder / ("named-" + phase + ".json")).write_text(json.dumps(history, indent=2))


async def check_references(call: Any, folder: Path, phase: str) -> None:
    """Remove a central support and require confirmation between two equal alternatives."""
    file = str(folder / "allowed" / "References.FCStd")
    doc = "References"
    history = []

    async def invoke(tool: str, **kw: Any) -> dict:
        data = json.loads(await call(tool, doc_name=doc, **kw))
        history.append([tool, kw, data])
        (folder / f"references-{phase}.json").write_text(json.dumps(history, indent=2))
        return data

    async def resolve(name: str) -> dict:
        return await invoke("resolve_geometry_reference", obj_name="Body", reference=name)

    if phase == "trusted":
        await call("create_document", name=doc)
        await invoke(
            "create_sketch",
            name="Outline",
            circles=[[20, 15, 3], [10, 15, 3], [30, 15, 3]],
            lines=[[0, 0, 40, 0], [40, 0, 40, 30], [40, 30, 0, 30], [0, 30, 0, 0]],
        )
        await invoke(
            "set_part_design_feature", name="Block", kind="Pad", profile="Outline", size_mm=10
        )
        for key, label in (
            ("Wall", "Face5"),
            ("Rim", "Edge14"),
            ("Corner", "Vertex1"),
            ("Top", "Face9"),
        ):
            data = await invoke(
                "capture_geometry_reference", obj_name="Body", reference=key, subelement=label
            )
            assert data["status"] == "found"
        assert math.dist((await resolve("Rim"))["selected"]["local"]["center"], [20, 15, 0]) < 1e-6
        await invoke("create_sketch", name="Guide", circles=[[20, 15, 5]], offset_mm=[0, 0, 10])
        await invoke(
            "set_part_design_feature", name="Enlarge", kind="Hole", profile="Guide", size_mm=10
        )
        await invoke("save_document_copy", path=file)
    else:
        doc = json.loads(await call("open_document", path=file))["document_name"]
    try:
        assert (await resolve("Corner"))["status"] == "found"
        assert (await resolve("Top"))["status"] == "lost"
        wall = await resolve("Wall")
        peers = [c for c in wall["candidates"] if c["match"] == "similar"]
        assert wall["status"] == "ambiguous" and len(peers) == 2
        assert sorted(round(c["local"]["center"][0]) for c in peers) == [10, 30]
        rim = await resolve("Rim")
        assert rim["status"] == "ambiguous" and not rim["selected"]
        (chosen,) = [
            c for c in rim["candidates"] if math.dist(c["local"]["center"], [10, 15, 0]) < 1e-6
        ]
        feature = dict(kind="Chamfer", name="Bevel", reference="Rim", size_mm=0.5)
        before = await invoke("inspect_body")
        blocked = await invoke("set_part_design_feature", error=True, **feature)
        assert blocked["mutation_outcome"] == "not_started"
        for choice, confirm in [(chosen["choice"], False), (peers[0]["choice"], True)]:
            denied = await invoke(
                "reassign_geometry_reference",
                obj_name="Body",
                reference="Rim",
                choice=choice,
                confirm=confirm,
                error=True,
            )
            assert denied["mutation_outcome"] == "not_started"
        assert before == await invoke("inspect_body") and rim == await resolve("Rim")
        accepted = await invoke(
            "reassign_geometry_reference",
            obj_name="Body",
            reference="Rim",
            choice=chosen["choice"],
            confirm=True,
        )
        assert accepted["record"]["history"][0]["old"] == rim["record"]["current"]
        assert accepted["record"]["history"][0]["new"] == accepted["record"]["current"]
        await invoke(
            "reassign_geometry_reference",
            obj_name="Body",
            reference="Rim",
            choice=chosen["choice"],
            confirm=True,
            error=True,
        )
        if phase == "trusted":
            await invoke("save_document_copy", path=str(folder / "allowed" / "Accepted.FCStd"))
        result = await invoke("set_part_design_feature", **feature)
        assert result["tip"] == "Bevel" and result["features"][-1]["edges"] == [
            chosen["subelement"]
        ]
    finally:
        await call("close_document", doc_name=doc, discard_changes=True)
    if phase == "readback":
        doc = json.loads(
            await call("open_document", path=str(folder / "allowed" / "Accepted.FCStd"))
        )["document_name"]
        try:
            restored = await resolve("Rim")
            assert len(restored["record"]["history"]) == 1
            assert math.dist(restored["selected"]["local"]["center"], [10, 15, 0]) < 1e-6
        finally:
            await call("close_document", doc_name=doc, discard_changes=True)


async def check_features(call: Any, folder: Path, phase: str) -> None:
    """Run the same feature matrix over stdio, including reopen in another GUI."""
    import runpy

    cases = runpy.run_path(str(ROOT / "tests/native/feature_cases.py"))
    drawings = runpy.run_path(str(ROOT / "tests/native/requirement_cases.py"))
    loop = asyncio.get_running_loop()
    read = phase == "readback"
    for case in cases["CASES"]:
        file = folder / "allowed" / (case + ".FCStd")
        if read:
            doc = json.loads(await call("open_document", path=str(file)))["document_name"]
        else:
            doc = case
            await call("create_document", name=doc)
        log = []

        def invoke(tool: str, error: bool = False, **kw: Any) -> dict:
            request = call(tool, doc_name=doc, error=error, **kw)
            data = json.loads(asyncio.run_coroutine_threadsafe(request, loop).result())
            log.append([tool, kw, data])
            return data

        try:
            await asyncio.to_thread(cases["exercise"], invoke, case, read)
            changed = read and case in drawings["TREES"]
            if changed:
                file = file.with_stem(case + "Changed")
            if not read or changed:
                await call("save_document_copy", doc_name=doc, path=str(file))
                await call("export_step", doc_name=doc, obj_name="Body", path=str(file.with_suffix(".step")))
            if changed or (not read and case == "Flange"):
                for source in (file, file.with_suffix(".step")):
                    rows = drawings["targets"](case, source == file, read)
                    result = json.loads(await call("verify_requirements", path=str(source), requirements=rows))
                    assert result["status"] == "accepted" and not result["warnings"]
                    source.with_suffix(source.suffix + ".json").write_text(json.dumps(result, indent=2))
        finally:
            (folder / (case + "-" + phase + ".json")).write_text(json.dumps(log, indent=2))
            await call("close_document", doc_name=doc, discard_changes=True)


async def check_design(call: Any, folder: Path, phase: str) -> None:
    root = folder / "allowed"
    history = []

    async def invoke(tool: str, **args: Any) -> dict:
        value = json.loads(await call(tool, **args))
        history.append(value)
        return value

    async def check(doc: str, l: int, w: int, t: int, d: int) -> None:
        data = await invoke("inspect_body", doc_name=doc)
        assert data["tip"] == "Pocket" and data["solid_count"] == 1
        assert [f["name"] for f in data["features"]] == ["BaseSketch", "Pad", "HoleSketch", "Pocket"]
        assert math.isclose(data["volume_mm3"], (l*w - math.pi*d*d)*t, rel_tol=1e-6)
        assert math.dist(data["center_mm"], [l/2, w/2, t/2]) < 1e-4
        assert math.dist(data["bounds_mm"], [0, 0, 0, l, w, t]) < 1e-4
        centers = [[10, 10], [l-10, 10], [l-10, w-10], [10, w-10]]
        for hole, center in zip(data["holes"], centers, strict=True):
            assert hole["through"] and math.dist(hole["center_mm"], center) < 1e-4
            assert abs(hole["diameter_mm"]-d) < 1e-4 and math.dist(hole["rim_z_mm"], [0, t]) < 1e-4

    cube = str(root / "Cube.FCStd")
    if phase == "trusted":
        doc = "Design"
        await call("create_document", name=doc)
        bad = await invoke("create_part_design_plate", doc_name=doc, values={"T": 0}, error=True)
        assert bad["mutation_outcome"] == "not_started"
        await invoke("create_part_design_plate", doc_name=doc)
        await check(doc, 100, 60, 5, 6)
        p1_sheet = await check_drawing(call, root, doc, "P1")
        await call("save_document_copy", doc_name=doc, path=str(root / "DesignP1.FCStd"))
        await call("export_step", doc_name=doc, obj_name="Body", path=str(root / "Body.step"))
        await call("export_step", doc_name=doc, obj_name="Pad", path=str(root / "Pad.step"), error=True)
        assert not (root / "Pad.step").exists()
        await invoke("update_plate_parameters", doc_name=doc, values=dict(L=120, W=70, T=8, D=8))
        await check(doc, 120, 70, 8, 8)
        stale = await call("verify_drawing_package", doc_name=doc, revision="P1",
                           directory=p1_sheet["directory"], error=True)
        assert json.loads(stale)["code"] == "DRAWING_ERROR"
        await check_drawing(call, root, doc, "P2")
        await call("save_document_copy", doc_name=doc, path=str(root / "DesignP2.FCStd"))
        await call("export_step", doc_name=doc, obj_name="Body", path=str(root / "BodyP2.step"))
        await invoke("update_plate_parameters", doc_name=doc, values=dict(L=100, W=60, T=5, D=6))
        bad = await invoke("update_plate_parameters", doc_name=doc, values={"T": 0}, error=True)
        assert bad["mutation_outcome"] == "not_started"
        await check(doc, 100, 60, 5, 6)
        await call("close_document", doc_name=doc, discard_changes=True)
        await call("create_document", name="Seed")
        await invoke("create_cube_body", doc_name="Seed", side_mm=20)
        await call("save_document_copy", doc_name="Seed", path=cube)
        await call("close_document", doc_name="Seed", discard_changes=True)
        for kind, size in (("Chamfer", 1), ("Fillet", 2)):
            doc = (await invoke("open_document", path=cube))["document_name"]
            args = dict(doc_name=doc, body="Cube", kind=kind, edge_index=1)
            finish = await invoke("set_edge_finish", **args, size_mm=size)
            assert finish["volume_mm3"] < 8000 and finish["tip"] == kind
            await call("save_document_copy", doc_name=doc, path=str(root / (kind + ".FCStd")))
            if kind == "Fillet":
                fail = await invoke("set_edge_finish", **args, size_mm=25, error=True)
                assert fail["mutation_outcome"] == "rolled_back"
                current = await invoke("inspect_body", doc_name=doc, body="Cube")
                assert current["tip"] == kind and math.isclose(current["volume_mm3"], finish["volume_mm3"])
            await call("close_document", doc_name=doc, discard_changes=True)
    else:
        p1 = dict(L=100, W=60, T=5, D=6, E=10)
        p2 = dict(L=120, W=70, T=8, D=8, E=10)
        for file, spec in (("DesignP1.FCStd", p1), ("Body.step", p1),
                           ("DesignP2.FCStd", p2), ("BodyP2.step", p2)):
            report = await invoke("validate_geometry", path=str(root / file), spec=spec)
            assert report["status"] == "accepted" and all(c["passed"] for c in report["checks"])
        bad = await invoke("validate_geometry", path=str(root / "Body.step"), spec=p2, error=True)
        assert bad["status"] == "rejected"
        denied = await invoke("validate_geometry", path=str(folder / "outside.step"), spec=p1, error=True)
        assert denied["status"] == "incomplete"
        for stem, dims in (("DesignP1", (100, 60, 5, 6)), ("DesignP2", (120, 70, 8, 8))):
            doc = (await invoke("open_document", path=str(root / (stem + ".FCStd"))))["document_name"]
            await check(doc, *dims)
            if stem == "DesignP1":
                await invoke("update_plate_parameters", doc_name=doc, values={"T": 9})
                await check(doc, 100, 60, 9, 6)
            await call("close_document", doc_name=doc, discard_changes=True)
        for kind in ("Chamfer", "Fillet"):
            doc = (await invoke("open_document", path=str(root / (kind + ".FCStd"))))["document_name"]
            original = await invoke("inspect_body", doc_name=doc, body="Cube")
            edited = await invoke("set_edge_finish", doc_name=doc, body="Cube", kind=kind, size_mm=1.5)
            assert edited["tip"] == original["tip"] == kind and edited["volume_mm3"] != original["volume_mm3"]
            await call("close_document", doc_name=doc, discard_changes=True)
        step = await invoke("import_step", path=str(root / "Body.step"))
        info = await invoke("inspect_shape", doc_name=step["document_name"], obj_name=step["object_name"])
        assert info["solid_count"] == 1 and math.isclose(info["volume"], (6000 - 36*math.pi)*5, rel_tol=1e-5)
        await call("close_document", doc_name=step["document_name"], discard_changes=True)
    (folder / ("design-" + phase + ".json")).write_text(json.dumps(history, indent=2))


async def check_parameters(call: Any, folder: Path, phase: str) -> None:
    root = folder / "allowed"
    name = "Plate"
    history = []

    sketches = []

    async def inspect(length: float, width: float, diameter: float, offset: float) -> None:
        for obj in ("BaseSketch", "HoleSketch"):
            data = json.loads(await call("inspect_sketch", doc_name=name, name=obj))
            sketches.append(data)
            assert data["fully_constrained"] and data["dof"] == 0 and data["closed_profile"]
            assert not data["conflicts"] and not data["redundant"] and not data["malformed"]
            geo = [g for g in data["geometry"] if not g["construction"]]
            assert len(geo) == 4
            if obj == "BaseSketch":
                points = [(0, 0), (length, 0), (length, width), (0, width)]
                for i, g in enumerate(geo):
                    assert math.dist(g["start"][:2], points[i]) < 1e-4
                    assert math.dist(g["end"][:2], points[(i+1) % 4]) < 1e-4
            else:
                x, y = length - offset, width - offset
                targets = [(offset, offset), (x, offset), (x, y), (offset, y)]
                for g, point in zip(geo, targets, strict=True):
                    assert math.dist(g["center"][:2], point) < 1e-4
                    assert abs(g["diameter"] - diameter) < 1e-4

    async def request(op: str, error: bool = False, **values: Any) -> dict:
        args = {"values": values} if values else {}
        reply = json.loads(await call(op + "_plate_parameters", doc_name=name, error=error, **args))
        history.append(reply)
        return reply

    if phase == "trusted":
        await call("create_document", name=name)
        p1 = await request("create")
        await call("create_plate_sketches", doc_name=name)
        await inspect(100, 60, 6, 10)
        failed = json.loads(await call("add_sketch_constraint", doc_name=name, name="BaseSketch",
                                       kind="DistanceX", first=0, value_mm=99, error=True))
        assert failed["mutation_outcome"] == "rolled_back"
        assert failed["constraint_index"] + 1 in failed["diagnostics"]["conflicts"]
        sketches.append(failed)
        await inspect(100, 60, 6, 10)
        await call("execute_code", code="import FreeCAD; plate = FreeCAD.getDocument('Plate'); refs = list(plate.Objects)")
        await call("save_document_copy", doc_name=name, path=str(root / "P1.FCStd"))
        for value in ("10 cm", "100 mm"):
            assert (await request("update", L=value))["values_mm"] == p1["values_mm"]
        for values in ({"L": "10 deg"}, {"T": "=X"}, {"L": "=W", "W": "=L"}, {"L": 120, "D": 22}):
            bad = await request("update", True, **values)
            assert bad["field"] in values and bad["mutation_outcome"] == "not_started"
        assert (await request("get"))["values_mm"] == p1["values_mm"]
        p2 = await request("update", L=120, W=70, T=8, D=8, E=10)
        await inspect(120, 70, 8, 10)
        assert p2["centers_mm"] == [[10, 10], [110, 10], [110, 60], [10, 60]]
        await call("save_document_copy", doc_name=name, path=str(root / "P2.FCStd"))
        back = await request("update", **p1["values_mm"])
        assert back["bindings"] == p1["bindings"] and back["values_mm"] == p1["values_mm"]
        shift = await request("update", E=12)
        await inspect(100, 60, 6, 12)
        assert shift["centers_mm"] == [[12, 12], [88, 12], [88, 48], [12, 48]]
        assert "PlateBase" not in shift["changed_objects"]
        await call("save_document_copy", doc_name=name, path=str(root / "Offset.FCStd"))
        await request("update", E=10, L="=W + E + E + E + E")
        await call("execute_code", code="assert plate.Objects == refs and not plate.HasPendingTransaction")
        await call("save_document_copy", doc_name=name, path=str(root / "Formula.FCStd"))
        await call("create_sketch", doc_name=name, name="Gap", plane="XZ", lines=[[0, 0, 10, 0]])
        await call("add_sketch_constraint", doc_name=name, name="Gap", kind="Horizontal", first=0)
        gap = json.loads(await call("inspect_sketch", doc_name=name, name="Gap", error=True))
        assert gap["profile_errors"][0]["code"] == "OPEN_CONTOUR" and gap["dof"] > 0
        await call("create_sketch", doc_name=name, name="Cross", plane="YZ",
                   lines=[[0,0,10,10], [10,10,0,10], [0,10,10,0], [10,0,0,0]])
        cross = json.loads(await call("inspect_sketch", doc_name=name, name="Cross", error=True))
        assert {"code": "SELF_INTERSECTION", "elements": [0, 2]} in cross["profile_errors"]
        sketches.extend([gap, cross])
        await call("close_document", doc_name=name, discard_changes=True)
    else:
        for stem, volume in (("P1", 30000), ("P2", 67200), ("Offset", 30000), ("Formula", 30000)):
            name = json.loads(await call("open_document", path=str(root / (stem + ".FCStd"))))["document_name"]
            report = await request("get")
            await inspect(*{"P1": (100, 60, 6, 10), "P2": (120, 70, 8, 10),
                            "Offset": (100, 60, 6, 12), "Formula": (100, 60, 6, 10)}[stem])
            shape = json.loads(await call("inspect_shape", doc_name=name, obj_name="PlateBase"))
            assert math.isclose(shape["volume"], volume, rel_tol=1e-6)
            if stem == "Formula":
                assert report["expressions"] == {"L": "W + E + E + E + E"}
                assert (await request("update", W=65))["values_mm"]["L"] == 105
                await inspect(105, 65, 6, 10)
            await call("close_document", doc_name=name, discard_changes=True)
    (folder / ("sketches-" + phase + ".json")).write_text(json.dumps(sketches, indent=2))
    (folder / ("parameters-" + phase + ".json")).write_text(json.dumps(history, indent=2))


async def check_exchange(call: Any, folder: Path, phase: str) -> None:
    root = folder / "allowed"
    paths = [root / name for name in ("Две детали.FCStd", "Копия.FCStd", "Box.step", "Cylinder.stl")]
    original, copy, step, stl = map(str, paths)
    manifest = folder / "hashes.json"

    def hashes() -> dict[str, str]:
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}

    if phase == "trusted":
        await call("execute_code", code="""
import FreeCAD as App
d = App.newDocument('Exchange')
b = d.addObject('Part::Box', 'Block')
b.Length, b.Width, b.Height = 20, 10, 3
b.Placement = App.Placement(App.Vector(30,40,0), App.Rotation(App.Vector(0,0,1),90))
c = d.addObject('Part::Cylinder', 'Round')
c.Radius, c.Height = 10, 20
d.recompute()
""")
        doc = dict(doc_name="Exchange")
        await call("save_document_copy", path=original, **doc)
        await call("save_document_copy", path=copy, **doc)
        await call("export_step", obj_name="Block", path=step, **doc)
        await call("export_stl", obj_name="Round", path=stl, linear_deflection_mm=0.01, **doc)
        saved = hashes()
        manifest.write_text(json.dumps(saved, indent=2))
        await call("save_document_copy", path=original, error=True, **doc)
        await call("export_step", obj_name="Round", path=step, error=True, **doc)
        await call("export_step", obj_name="Round", path=step+".bad", error=True, **doc)
        await call("save_document_copy", path=str(folder / "bad.FCStd"), error=True, **doc)
        bad = root / "broken.FCStd"
        bad.write_bytes(b"bad")
        await call("open_document", path=str(bad), error=True)
        await call("close_document", error=True, **doc)
        await call("execute_code", code="assert not d.FileName and d.Block.Length.Value == 20")
        await call("close_document", discard_changes=True, **doc)
        assert hashes() == saved and not (folder / "bad.FCStd").exists()
        return

    saved = json.loads(manifest.read_text())
    for path in (copy, original):
        name = json.loads(await call("open_document", path=path))["document_name"]
        await call("execute_code", code=f"""
import FreeCAD as App
d = App.getDocument({name!r})
assert [(o.Name,o.TypeId) for o in d.Objects] == [('Block','Part::Box'), ('Round','Part::Cylinder')]
assert (d.Block.Length.Value,d.Block.Width.Value,d.Block.Height.Value) == (20,10,3)
assert (d.Round.Radius.Value,d.Round.Height.Value) == (10,20)
assert d.Round.Placement.isIdentity()
assert (d.Block.Placement.Base-App.Vector(30,40,0)).Length < 1e-4
assert (d.Block.Placement.Rotation.multVec(App.Vector(1,0,0))-App.Vector(0,1,0)).Length < 1e-6
""")
        if path == copy:
            await call("edit_object", doc_name=name, obj_name="Block", obj_properties={"Length": 25})
            await call("close_document", doc_name=name, error=True)
            await call("execute_code", code="assert d.Block.Length.Value == 25; d.save()")
        await call("close_document", doc_name=name, discard_changes=(path == copy))
    name = json.loads(await call("open_document", path=copy))["document_name"]
    changed = json.loads(await call("inspect_shape", doc_name=name, obj_name="Block"))
    assert math.isclose(changed["volume"], 750, rel_tol=1e-6)
    await call("close_document", doc_name=name)
    imported = json.loads(await call("import_step", path=step))
    doc = imported["document_name"]
    info = json.loads(await call("inspect_shape", doc_name=doc, obj_name=imported["object_name"]))
    assert info["solid_count"] == 1 and math.isclose(info["volume"], 600, rel_tol=1e-5)
    for key, expected in (("min", (20,40,0)), ("max", (30,60,3))):
        assert all(abs(a-b) < 0.001 for a,b in zip(info["bounds"][key], expected, strict=True))
    await call("close_document", doc_name=doc, discard_changes=True)
    await call("execute_code", code=f"""
import Mesh, math
m = Mesh.Mesh({stl!r})
bb = m.BoundBox
print(m.CountFacets, m.Volume, bb)
assert m.CountFacets > 0 and m.isSolid() and math.isclose(m.Volume,2000*math.pi,rel_tol=0.005)
assert all(abs(a-b)<0.05 for a,b in zip((bb.XMin,bb.YMin,bb.ZMin,bb.XMax,bb.YMax,bb.ZMax),(-10,-10,0,10,10,20)))
""")
    after = hashes()
    assert [key for key in saved if saved[key] != after[key]] == [paths[1].name]
    (folder / "after.json").write_text(json.dumps(after, indent=2))


async def exercise(binary: Path, phase: str, env: dict[str, str]) -> None:
    restricted = phase == "restricted"
    args = ["--rpc-port", str(ADDRESS[1]), "--host", ADDRESS[0], "--only-text-feedback", "--freecadcmd", str(binary)]
    if restricted:
        args.append("--restricted")
    cli = Path(sys.executable).with_name("mcp-freecad.exe")
    params = StdioServerParameters(command=str(cli), args=args, env=env)
    with anyio.fail_after(180):
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            info = await client.initialize()
            names = {t.name for t in (await client.list_tools()).tools}
            print(phase, info.model_dump(by_alias=True)["serverInfo"], sorted(names), flush=True)
            assert {"get_rpc_status", "create_document", "create_object"} <= names

            async def call(tool: str, *, error: bool = False, **kwargs: object) -> str:
                reply = await client.call_tool(tool, kwargs)
                text = "\n".join(getattr(c, "text", "") for c in reply.content)
                print(tool, text, flush=True)
                assert bool(reply.model_dump(by_alias=True)["isError"]) == error, text
                if tool.endswith(("_static_study", "_beam_study", "_drawing_package", "_model_sheet", "_eskd_draft")) or "sketch" in tool or tool.endswith(("_plate_parameters", "_named_parameters")) or tool in {
                    "get_mass_properties", "inspect_shape", "measure_distance", "create_part_design_plate",
                    "create_assembly", "inspect_assembly", "solve_assembly", "set_assembly_joint",
                    "create_spatial_assembly", "drive_spatial_assembly",
                    "replace_assembly_component", "search_components", "insert_component", "audit_component_links",
                    "inspect_body", "create_cube_body", "set_edge_finish", "set_part_design_feature", "capture_geometry_reference", "resolve_geometry_reference", "reassign_geometry_reference", "validate_geometry",
                }:
                    assert reply.model_dump(by_alias=True)["structuredContent"] == json.loads(text)
                return text

            if phase == "offline":
                assert "execute_code_headless" in names
                result = await call("execute_code_headless", code="import Part; print(round(Part.makeBox(20,10,3).Volume, 6))")
                assert "600.0" in result.splitlines()
                return
            status = json.loads(await call("get_rpc_status"))
            assert status["rpc_server"] == "running" and status["version_check"] == "ok"
            assert status["access_policy"]["mode"] == ("restricted" if restricted else "trusted")
            assert not status["configuration"]["applied"]["remote_enabled"]
            assert {"get_mass_properties", "inspect_shape", "measure_distance"} <= names
            files = {"validate_geometry", "open_document", "close_document", "save_document_copy",
                     "import_step", "export_step", "export_stl"}
            files.update({"publish_eskd_draft", "verify_eskd_draft", "publish_model_sheet", "verify_model_sheet", "export_drawing_package", "verify_drawing_package", "verify_requirements"})
            files.update({"start_static_study", "inspect_static_study", "cancel_static_study"})
            files.update({"start_beam_study", "inspect_beam_study", "cancel_beam_study"})
            files.update({"create_assembly", "inspect_assembly", "solve_assembly",
                          "set_assembly_joint", "replace_assembly_component"})
            files.update({"search_components", "insert_component", "audit_component_links"})
            files.update({"create_spatial_assembly", "drive_spatial_assembly"})
            files.update({"create_part_design_plate", "inspect_body", "create_cube_body", "set_edge_finish", "set_part_design_feature", "capture_geometry_reference", "resolve_geometry_reference", "reassign_geometry_reference"})
            files.update({"create_plate_sketches", "inspect_sketch", "create_sketch", "add_sketch_constraint"})
            files.update({"get_named_parameters", "create_named_parameters", "update_named_parameters"})
            files.update({"get_plate_parameters", "create_plate_parameters", "update_plate_parameters"})
            if restricted:
                assert names.isdisjoint(files) and len(names) == 13
            else:
                assert files <= names and len(names) == 74
                if phase == "trusted":
                    await check_beam(call, Path(env["FC_TEST_RUN"]))
                await check_catalog(call, Path(env["FC_TEST_RUN"]), phase)
                import runpy
                sheets = runpy.run_path(str(ROOT / "tests/native/sheet_cases.py"))
                await sheets["exercise"](call, Path(env["FC_TEST_RUN"]) / "allowed", phase == "readback")
                spatial = runpy.run_path(str(ROOT / "tests/native/spatial_cases.py"))
                await spatial["exercise"](call, Path(env["FC_TEST_RUN"]), phase)
                drafts = runpy.run_path(str(ROOT / "tests/native/eskd_cases.py"))
                allowed = Path(env["FC_TEST_RUN"]) / "allowed"
                catalog = allowed / ("moved21" if phase == "readback" else "original21") / "catalog"
                await drafts["exercise"](call, allowed, catalog, phase == "readback")
                extended = runpy.run_path(str(ROOT / "tests/native/catalog_extended.py"))
                await extended["exercise"](call, Path(env["FC_TEST_RUN"]), phase)
                await check_assembly(call, Path(env["FC_TEST_RUN"]), phase)
                await check_references(call, Path(env["FC_TEST_RUN"]), phase)
                await check_features(call, Path(env["FC_TEST_RUN"]), phase)
                static = runpy.run_path(str(ROOT / "tests/native/static_cases.py"))
                await static["exercise"](call, Path(env["FC_TEST_RUN"]), phase == "readback")
                await check_curves(call, Path(env["FC_TEST_RUN"]), phase)
                await check_named(call, Path(env["FC_TEST_RUN"]), phase)
                await check_design(call, Path(env["FC_TEST_RUN"]), phase)
                await check_exchange(call, Path(env["FC_TEST_RUN"]), phase)
                await check_parameters(call, Path(env["FC_TEST_RUN"]), phase)
                if phase == "readback":
                    return
            if phase == "trusted":
                folder = Path(env["FC_TEST_RUN"])
                expected = json.loads((folder / "headless.json").read_text(encoding="utf-8"))
                actual = {}
                for key, row in expected.items():
                    params = dict(doc_name="Measurements", obj_name=row["object"])
                    if "distance" in row:
                        tool = "measure_distance"
                        params["other_obj_name"] = row["other_object"]
                    elif "bounds" in row:
                        tool = "inspect_shape"
                        params["frame"] = row["frame"]
                    else:
                        tool = "get_mass_properties"
                        if row.get("density") is not None:
                            params["density_kg_m3"] = row["density"]
                    actual[key] = json.loads(await call(tool, error=not row["success"], **params))
                (folder / "gui.json").write_text(json.dumps(actual, indent=2, allow_nan=False), encoding="utf-8")
                compare_measurements(expected, actual)
            await call("create_document", name="CompatTest")
            box = dict(obj_type="Part::Box", obj_name="Box", obj_properties=dict(Length=20, Width=10, Height=3))
            await call("create_object", doc_name="CompatTest", **box)
            if restricted:
                assert not any(name.startswith("execute_code") for name in names)
                info_box = json.loads(await call("inspect_shape", doc_name="CompatTest", obj_name="Box"))
                assert math.isclose(info_box["volume"], 600, rel_tol=1e-6)
                denied = await call("inspect_shape", doc_name="Outside", obj_name="Box", error=True)
                assert json.loads(denied)["code"] == "RESTRICTED_MODE"
                reason = await call("create_object", doc_name="Outside", error=True, **box)
                assert "outside" in reason.lower() and "project_roots" in reason
                # Exercise the addon directly, independently of MCP tool filtering.
                with ServerProxy(f"http://127.0.0.1:{ADDRESS[1]}", transport=_TimeoutTransport(timeout=5)) as rpc:
                    for op in ("sheet_export", "sheet_verify", "eskd_publish", "eskd_verify"):
                        try:
                            await asyncio.to_thread(rpc.drawing_package, op, {})
                        except Fault as exc:
                            assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                        else:
                            raise AssertionError("Model sheet accepted")
                    try:
                        await asyncio.to_thread(rpc.beam_study, "static_start", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Static study accepted")
                    try:
                        await asyncio.to_thread(rpc.beam_study, "inspect", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Beam study accepted")
                    try:
                        await asyncio.to_thread(rpc.assembly_operation, "inspect", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Assembly accepted")
                    try:
                        await asyncio.to_thread(rpc.component_catalog, "search", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Catalog accepted")
                    try:
                        await asyncio.to_thread(rpc.part_design, "plate", "CompatTest", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Part Design accepted")
                    try:
                        await asyncio.to_thread(rpc.sketch_operation, "plate", "CompatTest", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Sketch operation accepted")
                    try:
                        await asyncio.to_thread(rpc.plate_parameters, "create", "CompatTest", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("Plate parameters accepted")
                    try:
                        await asyncio.to_thread(rpc.exchange_file, "close_document", {})
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                    else:
                        raise AssertionError("File exchange accepted")
                    try:
                        await asyncio.to_thread(rpc.execute_code, "pass")
                    except Fault as exc:
                        assert exc.faultCode == 403 and "RESTRICTED_MODE" in exc.faultString
                        print("Python denied by addon", flush=True)
                    else:
                        raise AssertionError("Python accepted")
                return
            obj = dict(doc_name="CompatTest", obj_name="Box")
            await call("edit_object", **obj, obj_properties={"Length": 25})
            code = "import FreeCAD; FreeCAD.getDocument('CompatTest').Box.Length=99; raise ValueError('rollback probe')"
            failed = await call("execute_code", error=True, code=code, rollback=True)
            assert "rolled_back" in failed and "rollback probe" in failed
            await call("execute_code", code="import FreeCAD; d=FreeCAD.getDocument('CompatTest'); "
                       "assert d.Box.Length.Value == 25 and not d.HasPendingTransaction")
            failed = await call("edit_object", error=True, **obj, obj_properties={"Length": 45, "Width": "invalid"})
            assert "rolled_back" in failed and "Width" in failed


def desktop(binary: Path, folder: Path, phase: str, env: dict[str, str]) -> None:
    home = Path(env["FREECAD_USER_HOME"])
    done = folder / (phase + ".done")
    events = folder / "events.jsonl"
    env.update(FC_TEST_PHASE=phase, FREECAD_MCP_RESTRICTED=str(int(phase == "restricted")))
    command = [binary / "FreeCAD.exe", "-u", home / "user.cfg", "-s", home / "system.cfg",
               ROOT / "tests/native/gui_check.FCMacro"]
    check_offline()
    with subprocess.Popen(command, env=env, cwd=folder) as proc:
        try:
            deadline = time.monotonic() + 70
            while proc.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError(phase)
                if events.exists() and any(
                    e["phase"] == phase and e["event"] == "ready" for e in read_events(events)
                ):
                    asyncio.run(exercise(binary / "FreeCADCmd.exe", phase, env))
                    break
                time.sleep(0.2)
        finally:
            done.touch()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
    entries = [e for e in read_events(events) if e["phase"] == phase]
    print(entries, "exit", proc.returncode, flush=True)
    required = {"toolbar"} if phase == "install" else {"toolbar", "ready", "stopped"}
    if phase == "trusted":
        required.add("measurements_unchanged")
    if phase == "restricted":
        required.add("reopened")
    assert proc.returncode == 0 and not any(e["event"] == "error" for e in entries)
    assert required <= {e["event"] for e in entries}
    check_offline()


def read_events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.endswith("}")]


def main() -> None:
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bin", type=Path, help="FreeCAD bin directory")
    parser.add_argument("output", type=Path, help="New directory for an isolated profile and evidence")
    args = parser.parse_args()
    binary, folder = args.bin.resolve(), args.output.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    home = folder / "home"
    shutil.copytree(ROOT / "addon/FreeCADMCP", home / "Mod/FreeCADMCP",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    allowed = folder / "allowed"
    allowed.mkdir()
    env = dict(os.environ, FREECAD_USER_HOME=str(home), FC_TEST_RUN=str(folder),
               FREECAD_MCP_PROJECT_ROOTS=json.dumps([str(allowed)]), USERPROFILE=str(home),
               TEMP=str(folder), TMP=str(folder), PYTHONDONTWRITEBYTECODE="1")
    for key in ("FREECAD_MCP_TOKEN", "PYTHONPATH", "PYTHONOPTIMIZE", "PYTHONHOME"):
        env.pop(key, None)
    if sys.platform != "win32":
        raise RuntimeError("The desktop fixture requires Windows")
    generator = ROOT / "scripts/build_component_catalog.py"
    kit = allowed / "kit"
    subprocess.run([binary / "FreeCADCmd.exe", "-c", f"import runpy;runpy.run_path({str(generator)!r})"],
                   env=dict(env, FC08_OUTPUT=str(kit), FC08_REVISION="1"), stdin=subprocess.DEVNULL,
                   check=True, timeout=90)
    subprocess.run([binary / "FreeCADCmd.exe", "-c", f"import runpy;runpy.run_path({str(generator)!r})"],
                   env=dict(env, FC08_OUTPUT=str(allowed / "later"), FC08_REVISION="2"),
                   stdin=subprocess.DEVNULL, check=True, timeout=90)
    legacy = home / "Mod/parts_library"
    legacy.mkdir()
    shutil.copyfile(kit / "SHAFT-10X40-r1.FCStd", legacy / "Legacy.FCStd")
    scenario = ROOT / "tests/native/measurement_scenario.py"
    options = {"ADDON_PATH": str(home / "Mod/FreeCADMCP"), "OUTPUT_DIR": str(folder)}
    script = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
    subprocess.run([binary / "FreeCADCmd.exe", "-c", script], env=env, stdin=subprocess.DEVNULL,
                   check=True, timeout=90)
    import runpy
    extended = runpy.run_path(str(ROOT / "tests/native/catalog_extended.py"))
    base = allowed / "original20"
    base.mkdir()
    extended["publish"](binary / "FreeCADCmd.exe", env, base / "catalog", False)
    spatial = ROOT / "tests/native/spatial_cases.py"
    original = allowed / "original21"
    original.mkdir()
    script = f"import runpy; p=runpy.run_path({str(spatial)!r}); p['prepare'](p['Path']({str(original / 'catalog')!r}))"
    subprocess.run([binary / "FreeCADCmd.exe", "-c", script], env=env, stdin=subprocess.DEVNULL,
                   check=True, timeout=90)
    for phase in ("install", "trusted", "readback", "restricted"):
        if phase == "readback":
            extended["publish"](binary / "FreeCADCmd.exe", env, base / "catalog", True)
            base.rename(allowed / "moved20")
            original.rename(allowed / "moved21")
        desktop(binary, folder, phase, env)
    env["FREECAD_MCP_RESTRICTED"] = "0"
    asyncio.run(exercise(binary / "FreeCADCmd.exe", "offline", env))
    check_offline()
    print("GUI_CHECK_OK")


if __name__ == "__main__":
    main()
