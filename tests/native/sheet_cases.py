"""Cross-process TechDraw revision and recovery tests over the actual stdio client."""

import json
from pathlib import Path
from typing import Any


async def exercise(call: Any, root: Path, readback: bool) -> None:
    common = dict(directory=str(root), profile="P3")
    first = dict(
        common, source=str(root / "Plate90.FCStd"), issue_id="P3", revision="R1"
    )
    second = dict(
        common, source=str(root / "Plate110.FCStd"), issue_id="Wide", revision="R2"
    )
    third = dict(
        common, source=str(root / "PlateMove.FCStd"), issue_id="Move", revision="R3"
    )
    publish = "publish_model_sheet"
    verify = "verify_model_sheet"

    async def result(tool: str, **kw: Any) -> dict:
        data = json.loads(await call(tool, **kw))
        assert data["ready"] and data["success"]
        return data["sheet"]

    if readback:
        for args, y in [(first, 75), (second, 95), (third, 93)]:
            data = await result(verify, **args)
            assert data["dimensions_mm"]["H4  Y"] == y
            assert data["layout"]["main"] == "Front"
        return
    outside = dict(first, directory=str(root.parent))
    assert "Outside project roots" in await call(publish, **outside, error=True)
    name = "SheetPlate"
    await call("create_document", name=name)
    try:
        await call(
            "create_part_design_plate",
            doc_name=name,
            values=dict(L=150, W=90, T=12, D=8, E=15),
        )
        await call("save_document_copy", doc_name=name, path=first["source"])
        for args, values in [(second, dict(W=110)), (third, dict(E=17))]:
            await call("update_plate_parameters", doc_name=name, values=values)
            await call("save_document_copy", doc_name=name, path=args["source"])
    finally:
        await call("close_document", doc_name=name, discard_changes=True)
    a = await result(publish, **first, main_view="Front", paper="A3")
    assert a["dimensions_mm"]["Width"] == 90
    assert a["dimensions_mm"]["H2  Y"] == 75
    b = await result(publish, **second, paper="A3", previous=str(root / "sheet-P3"))
    assert b["dimensions_mm"]["Width"] == 110
    assert b["dimensions_mm"]["H2  Y"] == 95
    assert (
        75 not in b["dimensions_mm"].values() and 90 not in b["dimensions_mm"].values()
    )
    prev = str(root / "sheet-Wide")
    lost = json.loads(await call(publish, **third, previous=prev, error=True))
    assert (
        lost["code"] == "LOST_REFERENCE"
        and not lost["ready"]
        and not (root / "sheet-Move").exists()
    )
    c = await result(publish, **third, previous=prev, confirm=lost["candidate"])
    assert c["dimensions_mm"]["H1  X"] == 17
    assert "ALREADY_EXISTS" in await call(publish, **first, error=True)
    assert a == await result(verify, **first)
    assert "STALE_SOURCE" in await call(
        verify, **dict(first, source=second["source"]), error=True
    )
    assert "NO_SPACE" in await call(
        publish, **dict(second, issue_id="Oversize"), scale=4.0, error=True
    )
    assert not (root / "sheet-Oversize").exists()
