"""Exercise the shipped client in a clean FreeCAD GUI and a real MCP stdio session."""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from check_freecad_gui import ADDRESS, ROOT, check_offline, read_events
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from freecad_mcp.delivery import Delivery, invoke, verify, write
from freecad_mcp.handoff import PLATES, sha


async def exercise(binary, folder, env, mode):
    root = folder / "allowed"
    cli = Path(sys.executable).with_name("mcp-freecad.exe")
    params = StdioServerParameters(
        command=str(cli),
        args=[
            "--host",
            ADDRESS[0],
            "--rpc-port",
            str(ADDRESS[1]),
            "--only-text-feedback",
            "--freecadcmd",
            str(binary / "FreeCADCmd.exe"),
        ],
        env=env,
    )
    async with stdio_client(params) as io, ClientSession(*io) as client:
        await client.initialize()
        calls = []
        fault = None

        async def send(tool, args):
            nonlocal fault
            calls.append(tool)
            write(folder / "calls.json", calls)
            result = await invoke(client, tool, args)
            if fault == "lost" and tool == "update_plate_parameters":
                fault = None
                raise ConnectionError("Simulated lost reply after commit")
            if fault == "stop" and tool == "get_mass_properties":
                fault = None
                raise InterruptedError("Stopped before export")
            return result

        if mode == "readback":
            for revision in ["P1", "P2", "A1", "B1"]:
                verify(root, revision)
                source = root / revision
                doc = (await send("open_document", {"path": str(source / "model.FCStd")}))[
                    "document_name"
                ]
                try:
                    if revision != "B1":
                        result = await send(
                            "verify_drawing_package",
                            {
                                "doc_name": doc,
                                "directory": str(source / "drawing"),
                                "revision": revision,
                            },
                        )
                        assert result["success"]
                    if revision == "A1":
                        links = await send(
                            "audit_component_links",
                            {"doc_name": doc, "catalog_dir": str(source / "catalog")},
                        )
                        assert len(links["links"]) == 4 and all(
                            r["resolved"] for r in links["links"]
                        )
                        assert (await send("inspect_assembly", {"doc_name": doc}))[
                            "interference_free"
                        ]
                    if revision in PLATES:
                        assert (await send("inspect_body", {"doc_name": doc}))[
                            "values_mm"
                        ] == PLATES[revision]
                finally:
                    await send("close_document", {"doc_name": doc, "discard_changes": True})
                print(revision, "reopened", flush=True)
            assert not await send("list_documents", {})
            return

        for rev in (
            ["P1"]
            if mode == "plate"
            else ["P1", "P2"]
            if mode == "faults"
            else ["P1", "P2", "A1", "B1"]
        ):
            job = {"revision": rev}
            if rev in PLATES:
                job["spec_mm"] = dict(PLATES[rev])
            write(folder / f"{rev}.json", job)

            def task(job=job):
                return Delivery(root, job, send, "FC-12 structured client v1")

            if rev == "P2" and mode == "faults":
                original = sha(root / "P1/release.json")
                for step in ("lost", "stop", "write"):
                    fault = step
                    try:
                        if step == "write":
                            from unittest.mock import patch

                            with patch.object(Path, "rename", fail_publication):
                                await task().run(resume=True)
                        else:
                            await task().run(resume=step != "lost")
                    except OSError as exc:
                        print(step, exc, flush=True)
                        assert not (root / "P2").exists()
                        verify(root, "P1")
                        assert sha(root / "P1/release.json") == original
                    else:
                        raise AssertionError(step)
                before = calls.count("update_plate_parameters")
                assert before == 1
                result = await task().run(resume=True)
                assert await task().run() == result
                assert calls.count("update_plate_parameters") == before
            else:
                result = await task().run(root / "catalog" if rev == "A1" else None)
            print(rev, result, flush=True)
        assert not await send("list_documents", {})


rename = Path.rename


def fail_publication(path, target):
    if path.name == "pending":
        raise PermissionError("Simulated publication refusal")
    return rename(path, target)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bin", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=["all", "plate", "faults", "readback"], default="all")
    parser.add_argument("--kit", type=Path)
    args = parser.parse_args()
    binary, folder = args.bin.resolve(), args.output.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    home, root = folder / "home", folder / "allowed"
    root.mkdir()
    shutil.copytree(
        ROOT / "addon/FreeCADMCP",
        home / "Mod/FreeCADMCP",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    env = dict(
        os.environ,
        FREECAD_USER_HOME=str(home),
        USERPROFILE=str(home),
        FC_TEST_RUN=str(folder),
        FC_TEST_PHASE="delivery",
        FREECAD_MCP_RESTRICTED="0",
        TEMP=str(folder),
        TMP=str(folder),
        FREECAD_MCP_PROJECT_ROOTS=json.dumps([str(root)]),
        PYTHONDONTWRITEBYTECODE="1",
    )
    for key in ("FREECAD_MCP_TOKEN", "PYTHONPATH", "PYTHONOPTIMIZE", "PYTHONHOME"):
        env.pop(key, None)
    if args.mode == "readback":
        if not args.kit:
            parser.error("--kit is required for readback")
        for rev in ("P1", "P2", "A1", "B1"):
            verify(args.kit, rev)
            shutil.copytree(args.kit / rev, root / rev)
    if args.mode == "all":
        generator = ROOT / "scripts/build_component_catalog.py"
        subprocess.run(
            [binary / "FreeCADCmd.exe", "-c", f"import runpy;runpy.run_path({str(generator)!r})"],
            env=dict(env, FC08_OUTPUT=str(root / "catalog"), FC08_REVISION="1"),
            stdin=subprocess.DEVNULL,
            check=True,
            timeout=90,
        )
    check_offline()
    events = folder / "events.jsonl"
    command = [
        binary / "FreeCAD.exe",
        "-u",
        home / "user.cfg",
        "-s",
        home / "system.cfg",
        ROOT / "tests/native/gui_check.FCMacro",
    ]
    with subprocess.Popen(command, env=env, cwd=folder) as proc:
        try:
            deadline = time.monotonic() + 80
            while proc.poll() is None and time.monotonic() < deadline:
                if events.exists() and any(e["event"] == "ready" for e in read_events(events)):
                    asyncio.run(exercise(binary, folder, env, args.mode))
                    break
                time.sleep(0.2)
            else:
                raise TimeoutError("Isolated listener not ready")
        finally:
            (folder / "delivery.done").touch()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
    assert proc.returncode == 0 and any(e["event"] == "stopped" for e in read_events(events))
    print("DELIVERY_OK")


if __name__ == "__main__":
    main()
