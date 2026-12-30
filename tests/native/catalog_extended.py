"""Typed catalog round trip in the isolated desktop acceptance profile."""

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any


def publish(binary: Path, env: dict, root: Path, update: bool) -> None:
    generator = Path(__file__).resolve().parents[2] / "scripts/publish_catalog.py"
    selection = "[-1:]" if update else "[:-1]"
    script = (
        f"import runpy; p=runpy.run_path({str(generator)!r}); "
        f"p['publish'](p['Path']({str(root)!r}),p['samples'](){selection})"
    )
    result = subprocess.run(
        [binary, "-c", script],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=90,
        check=True,
    )
    assert b"CATALOG_PUBLISHED" in result.stdout, result.stderr[-500:]


async def exercise(call: Any, folder: Path, phase: str) -> None:
    home = folder / "allowed"
    original = home / "original20"
    moved = home / "moved20"
    base = original if phase == "trusted" else moved
    kit = base / "catalog"
    path = base / "Pinned.FCStd"
    evidence = []

    async def invoke(tool: str, **args: Any) -> dict:
        data = json.loads(await call(tool, **args))
        evidence.append([tool, args, data])
        (folder / f"catalog20-{phase}.json").write_text(json.dumps(evidence, indent=2))
        return data

    opts = {"catalog_dir": str(kit)}
    query = dict(opts, family="fastener", size=8, unit="mm")
    if phase == "trusted":
        assert (await invoke("search_components", **dict(query, unit="inch")))[
            "match"
        ] == "missing"
        hits = await invoke("search_components", **query)
        assert hits["match"] == "ambiguous" and len(hits["items"]) == 3
        assert hits == await invoke("search_components", **query)
        unique = await invoke("search_components", kind="washer", **query)
        assert unique["match"] == "unique"
        item = unique["items"][0]
        doc = "CatalogPins"
        await call("create_document", name=doc)
        pin = dict(
            opts,
            doc_name=doc,
            sku=item["sku"],
            revision=item["revision"],
            sha256=item["sha256"],
        )
        try:
            for changes in ({"revision": ""}, {"revision": "9"}, {"sha256": "0" * 64}):
                failure = await invoke(
                    "insert_component", error=True, **dict(pin, **changes)
                )
                assert failure["mutation_outcome"] == "not_started"
            inserts = [
                await invoke("insert_component", **pin, position_mm=[0, 0, z])
                for z in [0, 20]
            ]
            assert inserts[0]["instance"] != inserts[1]["instance"]
            await invoke("save_document_copy", doc_name=doc, path=str(path))
            audit = await invoke("audit_component_links", doc_name=doc, **opts)
            assert len(audit["links"]) == 2 and all(
                r["revision"] == "1" for r in audit["links"]
            )
            (folder / "pinned.sha256").write_text(
                hashlib.sha256(path.read_bytes()).hexdigest()
            )
        finally:
            await call("close_document", doc_name=doc, discard_changes=True)
        return
    assert not original.exists()
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == (folder / "pinned.sha256").read_text()
    )
    hits = await invoke("search_components", kind="washer", **query)
    assert hits["match"] == "ambiguous" and [i["revision"] for i in hits["items"]] == [
        "1",
        "2",
    ]
    first, second = hits["items"]
    assert first["sha256"] != second["sha256"]
    doc = (await invoke("open_document", path=str(path)))["document_name"]
    try:
        args = dict(opts, doc_name=doc)
        expected = json.loads((folder / "catalog20-trusted.json").read_text())[-1][2]
        assert await invoke("audit_component_links", **args) == expected
        file = kit / first["file"]
        hold = file.with_suffix(".held")
        file.rename(hold)
        try:
            lost = await invoke("audit_component_links", error=True, **args)
            assert len(lost["links"]) == 2 and all(
                not r["resolved"] and (r["sku"], r["revision"]) == ("WASHER-8", "1")
                for r in lost["links"]
            )
        finally:
            hold.rename(file)
        assert await invoke("audit_component_links", **args) == expected
    finally:
        await call("close_document", doc_name=doc, discard_changes=True)
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == (folder / "pinned.sha256").read_text()
    )
