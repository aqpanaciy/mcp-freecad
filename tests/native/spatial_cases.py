"""Drawing inputs and assertions shared by native and MCP acceptance."""

import json
import math
import runpy
from pathlib import Path
from typing import Any


def prepare(folder: Path) -> None:
    generator = Path(__file__).resolve().parents[2] / "scripts/publish_catalog.py"
    api = runpy.run_path(str(generator))
    records = api["samples"]()
    bearing = next(i for i in records if i["sku"] == "BEARING-10")
    records.append(
        dict(bearing, revision="2", dimensions=dict(bearing["dimensions"], length=11))
    )
    api["publish"](folder, records)


def leaf(
    name: str, part: dict, z: float, kind: str = "Fixed", parent: str = "Root"
) -> dict:
    return {
        "name": name,
        "parent": parent,
        "joint": kind,
        "position_mm": [0, 0, z],
        "part": part,
    }


def rod(diameter: float = 10) -> dict:
    return {
        "kind": "round",
        "sku": "Rod",
        "revision": "1",
        "length": 10,
        "bore": 0,
        "outer": diameter,
    }


def module(name: str, x: float, kind: str = "Fixed") -> dict:
    return {
        "name": name,
        "parent": "Root",
        "joint": kind,
        "position_mm": [x, 0, 0],
        "module": "Cartridge",
    }


def pin(kit: Path, sku: str, rev: str = "1") -> dict:
    item = next(
        i
        for i in json.loads((kit / "manifest.json").read_bytes())["items"]
        if i["sku"] == sku and i["revision"] == rev
    )
    return {k: item[k] for k in ("sku", "revision", "sha256")}


def cartridge(kit: Path, name: str, x: float, kind: str = "Fixed") -> list:
    spacer = {
        "kind": "round",
        "sku": "Spacer",
        "revision": "1",
        "outer": 22,
        "bore": 10,
        "length": 4,
    }
    return [
        module(name, x, kind),
        leaf(name + "Bearing", pin(kit, "BEARING-10"), 0, parent=name),
        leaf(name + "Spacer", spacer, 11, parent=name),
    ]


def design(kit: Path, case: str) -> list:
    if case == "A2":
        plate = {
            "kind": "plate",
            "sku": "Plate",
            "revision": "1",
            "width": 40,
            "depth": 30,
            "length": 6,
            "bore": 9,
        }
        washer = pin(kit, "WASHER-8")
        return [
            leaf("Bolt", pin(kit, "BOLT-8"), 0),
            leaf("Lower", washer, 8),
            leaf("PlateA", plate, 11),
            leaf("PlateB", plate, 17),
            leaf("Upper", washer, 23),
            leaf("Nut", pin(kit, "NUT-8"), 25),
        ]
    if case == "A3":
        housing = {
            "kind": "plate",
            "sku": "Housing",
            "revision": "1",
            "width": 40,
            "depth": 40,
            "length": 30,
            "bore": 22.4,
        }
        shaft = dict(rod(9.6), sku="Shaft", length=40)
        sub = cartridge(kit, "Unit", 0)
        sub[0]["position_mm"][2] = 5
        return [leaf("Housing", housing, 0), leaf("Shaft", shaft, -5, "Revolute")] + sub
    if case == "Copies":
        return cartridge(kit, "Left", 0) + cartridge(kit, "Right", 50, "Slider")
    return [leaf("Base", rod(), 0), leaf("Moving", rod(), 15, case)]


def drive(joint: str, amount: float, angular: bool = False, label: str = "D") -> dict:
    return {
        "id": label,
        "joint": joint,
        ("rotation_deg" if angular else "translation_mm"): amount,
    }


def distance(result: dict, a: str, b: str) -> float:
    return next(
        p["distance_mm"] for p in result["pairs"] if set(p["objects"]) == {a, b}
    )


def verify(result: dict, case: str, after: bool = False) -> None:
    assert result["interference_free"] and result["solver"]["dof"] == int(
        case in ("Slider", "Revolute", "Copies", "A3")
    )
    instances = result["instances"]
    assert len(instances) == len({r["instance"] for r in instances})
    assert len(result["pairs"]) == math.comb(len(instances), 2)
    if case == "A2":
        assert (
            len(instances) == 6
            and sum(b["quantity"] for b in result["bom"] if b["sku"] == "WASHER-8") == 2
        )
        assert abs(distance(result, "Lower", "PlateA") - (0.5 if after else 1)) < 1e-4
        assert {
            tuple(p["objects"]) for p in result["pairs"] if p["state"] == "contact"
        } == {
            ("Bolt", "Lower"),
            ("PlateA", "PlateB"),
            ("PlateB", "Upper"),
            ("Upper", "Nut"),
        }
    if case == "A3":
        assert len(instances) == 4 and len(result["bom_tree"]) == 3
        for ring in ("UnitBearing", "UnitSpacer"):
            for other in ("Shaft", "Housing"):
                assert abs(distance(result, other, ring) - 0.2) < 1e-4
        assert (
            abs(distance(result, "UnitBearing", "UnitSpacer") - (0 if after else 1))
            < 1e-4
        )
        assert sum(p["state"] == "contact" for p in result["pairs"]) == int(after)
    if case == "Copies":
        assert [len(r["children"]) for r in result["bom_tree"]] == [2, 2]
        assert [r["quantity"] for r in result["bom"]] == [2, 2]


def native(root: Path, phase: str) -> None:

    folder = root / ("original" if phase == "create" else "moved")
    kit = folder / "catalog"
    if phase == "create":
        folder.mkdir()
        prepare(kit)
    else:
        assert not (root / "original").exists()
    for case in (
        ("Fixed", "Slider", "Revolute", "Copies", "A2", "A3")
        if phase == "create"
        else ("A2", "A3")
    ):
        native_case(root, folder, kit, case, phase)
    if phase == "create":
        folder.rename(root / "moved")
    print("SPATIAL_OK", phase)


def native_case(root: Path, folder: Path, kit: Path, case: str, phase: str) -> None:
    import FreeCAD as App
    from rpc_server.assembly import assembly_operation

    path = folder / (case + ".FCStd")
    doc = App.newDocument(case) if phase == "create" else App.openDocument(str(path))
    doc.UndoMode = 1
    doc.recompute()
    log = []

    def run(op: str, error: bool = False, **options: Any) -> dict:
        result = assembly_operation(
            App, None, (root,), op, dict(options, doc_name=doc.Name)
        )
        log.append([op, options, result])
        (root / (case + "-" + phase + ".json")).write_text(json.dumps(log, indent=2))
        assert result["success"] != error, result
        return result

    if phase == "create":
        result = run("spatial_create", nodes=design(kit, case), catalog_dir=str(kit))
        verify(result, case)
        if case in ("A2", "A3"):
            run(
                "spatial_drive",
                drives=[],
                position_mm=[10, 20, 30],
                rotation=[0, 1, 0, 90],
            )
            name, sku = (
                ("Lower", "WASHER-8") if case == "A2" else ("UnitBearing", "BEARING-10")
            )
            verify(
                run(
                    "replace",
                    component=name,
                    catalog_dir=str(kit),
                    **pin(kit, sku, "2"),
                ),
                case,
                True,
            )
            doc.saveAs(str(path))
        if case == "Slider":
            failed = run("spatial_drive", True, drives=[drive("Moving", -7)])
            assert abs(failed["rejected_pairs"][0]["common_mm3"] - 50 * math.pi) < 1e-4
            assert run("inspect")["pairs"] == result["pairs"]
    else:
        verify(run("solve"), case, True)
        import Part

        altered = next(o for o in doc.Objects if hasattr(o, "CatalogSKU"))
        placement = altered.Placement
        altered.Shape = Part.makeBox(1, 1, 1)
        altered.Placement = placement
        doc.recompute()
        for operation in ("inspect", "solve"):
            assert "differs" in run(operation, True)["error"]
    App.closeDocument(doc.Name)


if "ADDON_PATH" in globals():
    import sys

    sys.path.insert(0, globals()["ADDON_PATH"])
    native(Path(globals()["OUTPUT_DIR"]), globals()["PHASE"])


async def exercise(call: Any, folder: Path, phase: str) -> None:

    read = phase == "readback"
    bundle = folder / "allowed" / ("moved21" if read else "original21")
    kit = bundle / "catalog"
    for case in (
        ("A2", "A3") if read else ("Fixed", "Revolute", "Slider", "Copies", "A2", "A3")
    ):
        await gui_case(call, folder, phase, case, bundle, kit)


async def gui_case(
    call: Any, folder: Path, phase: str, case: str, bundle: Path, kit: Path
) -> None:
    import hashlib

    read = phase == "readback"
    path = bundle / (case + ".FCStd")

    def digest() -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    doc = case + "Test"
    log = []

    async def invoke(tool: str, error: bool = False, **args: Any) -> dict:
        reply = json.loads(await call(tool, doc_name=doc, error=error, **args))
        log.append([tool, args, reply])
        (folder / f"spatial-{case}-{phase}.json").write_text(json.dumps(log, indent=2))
        return reply

    if read:
        assert not (bundle.parent / "original21").exists()
        accepted = json.loads((bundle / (case + ".json")).read_text())
        assert digest() == accepted["sha256"]
        doc = json.loads(await call("open_document", path=str(path)))["document_name"]
    else:
        await call("create_document", name=doc)
    try:
        if read:
            solved = await invoke("solve_assembly")
            verify(solved, case, True)
            assert (
                solved["bom"] == accepted["report"]["bom"]
                and solved["bom_tree"] == accepted["report"]["bom_tree"]
            )
            for key in ("joints", "pairs"):
                for a, b in zip(solved[key], accepted["report"][key], strict=True):
                    for k, v in a.items():
                        if k in ("axis", "position_mm", "quaternion"):
                            assert math.dist(v, b[k]) < 1e-6
                        elif isinstance(v, float):
                            assert abs(v - b[k]) < 1e-5
                        else:
                            assert v == b[k]
            links = await invoke("audit_component_links", catalog_dir=str(kit))
            assert links == accepted["links"] and len(links["links"]) == (
                4 if case == "A2" else 1
            )
            return
        result = await invoke(
            "create_spatial_assembly", nodes=design(kit, case), catalog_dir=str(kit)
        )
        verify(result, case)
        if case in ("Fixed", "Revolute", "Slider"):
            accepted_pose = await invoke("inspect_assembly")
            bad = await invoke(
                "drive_spatial_assembly",
                True,
                drives=[drive("Moving", 5, case == "Slider")],
            )
            assert (
                "Moving" in bad["conflicts"]
                and await invoke("inspect_assembly") == accepted_pose
            )
            if case != "Fixed":
                moved = await invoke(
                    "drive_spatial_assembly",
                    drives=[drive("Moving", 20, case == "Revolute")],
                )
                verify(moved, case)
                assert moved["joints"][1]["value"] == 20
                if case == "Slider":
                    assert moved["joints"][1]["position_mm"] == [0, 0, 35]
                    before = await invoke("inspect_assembly")
                    clash = await invoke(
                        "drive_spatial_assembly", True, drives=[drive("Moving", -7)]
                    )
                    assert clash["mutation_outcome"] == "rolled_back"
                    pair = clash["rejected_pairs"][0]
                    assert (
                        pair["objects"] == ["Base", "Moving"]
                        and abs(pair["common_mm3"] - 50 * math.pi) < 1e-4
                    )
                    conflict = await invoke(
                        "drive_spatial_assembly",
                        True,
                        drives=[
                            drive("Moving", 0, label="StopA"),
                            drive("Moving", 3, label="StopB"),
                        ],
                    )
                    assert conflict["conflicts"] == ["Moving", "StopA", "StopB"]
                    assert before == await invoke("inspect_assembly")
                else:
                    assert (
                        abs(
                            moved["joints"][1]["quaternion"][2]
                            - math.sin(math.radians(10))
                        )
                        < 1e-7
                    )
        elif case == "Copies":
            moved = await invoke("drive_spatial_assembly", drives=[drive("Right", 13)])
            verify(moved, case)
            for a, b in zip(result["joints"], moved["joints"], strict=True):
                assert (
                    abs(
                        b["position_mm"][2]
                        - a["position_mm"][2]
                        - (13 if a["name"].startswith("Right") else 0)
                    )
                    < 1e-6
                )
        else:
            moved = await invoke(
                "drive_spatial_assembly",
                position_mm=[10, 20, 30],
                rotation=[0, 1, 0, 90],
                drives=[drive("Shaft", 35, True)] if case == "A3" else [],
            )
            verify(moved, case)
            for a, b in zip(result["joints"], moved["joints"], strict=True):
                assert (
                    math.dist(b["position_mm"], [10 + a["position_mm"][2], 20, 30])
                    < 1e-6
                )
                assert math.dist(b["axis"], [1, 0, 0]) < 1e-6
            name, sku, badsku = (
                ("Lower", "WASHER-8", "WASHER-10")
                if case == "A2"
                else ("UnitBearing", "BEARING-10", "BEARING-15")
            )
            args = {"component": name, "catalog_dir": str(kit)}
            changed = await invoke(
                "replace_assembly_component", **args, **pin(kit, sku, "2")
            )
            verify(changed, case, True)
            assert any(i["sku"] == sku and i["revision"] == "2" for i in changed["bom"])
            assert [i["instance"] for i in changed["instances"]] == [
                i["instance"] for i in moved["instances"]
            ]
            links = await invoke("audit_component_links", catalog_dir=str(kit))
            await invoke("save_document_copy", path=str(path))
            saved = digest()
            before = await invoke("inspect_assembly")
            await invoke("replace_assembly_component", True, **args, **pin(kit, badsku))
            assert before == await invoke("inspect_assembly") and digest() == saved
            (bundle / (case + ".json")).write_text(
                json.dumps(
                    {"sha256": saved, "report": changed, "links": links}, indent=2
                )
            )
    finally:
        await call("close_document", doc_name=doc, discard_changes=True)
