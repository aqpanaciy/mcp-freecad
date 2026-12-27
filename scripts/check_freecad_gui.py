"""Opt-in Windows desktop check. Run with the Python environment under test."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from xmlrpc.client import Fault, ServerProxy

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from freecad_mcp.freecad_client import _TimeoutTransport

ROOT = Path(__file__).resolve().parents[1]
ADDRESS = ("127.0.0.1", 9875)


def check_offline() -> None:
    with socket.socket() as sock:
        sock.settimeout(1)
        if sock.connect_ex(ADDRESS) == 0:
            raise RuntimeError("RPC port 9875 is in use")


async def exercise(binary: Path, phase: str, env: dict[str, str]) -> None:
    restricted = phase == "restricted"
    args = ["--host", ADDRESS[0], "--only-text-feedback", "--freecadcmd", str(binary)]
    if restricted:
        args.append("--restricted")
    cli = Path(sys.executable).with_name("freecad-mcp.exe")
    params = StdioServerParameters(command=str(cli), args=args, env=env)
    with anyio.fail_after(90):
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
                return text

            if phase == "offline":
                assert "execute_code_headless" in names
                result = await call("execute_code_headless", code="import Part; print(round(Part.makeBox(20,10,3).Volume, 6))")
                assert "600.0" in result.splitlines()
                return
            status = json.loads(await call("get_rpc_status"))
            assert status["rpc_server"] == "running" and status["version_check"] == "ok"
            assert status["access_policy"]["mode"] == phase
            assert not status["configuration"]["applied"]["remote_enabled"]
            await call("create_document", name="CompatTest")
            box = dict(obj_type="Part::Box", obj_name="Box", obj_properties=dict(Length=20, Width=10, Height=3))
            await call("create_object", doc_name="CompatTest", **box)
            if restricted:
                assert not any(name.startswith("execute_code") for name in names)
                reason = await call("create_object", doc_name="Outside", error=True, **box)
                assert "outside" in reason.lower() and "project_roots" in reason
                # Exercise the addon directly, independently of MCP tool filtering.
                with ServerProxy("http://127.0.0.1:9875", transport=_TimeoutTransport(timeout=5)) as rpc:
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
    for phase in ("install", "trusted", "restricted"):
        desktop(binary, folder, phase, env)
    env["FREECAD_MCP_RESTRICTED"] = "0"
    asyncio.run(exercise(binary / "FreeCADCmd.exe", "offline", env))
    check_offline()
    print("GUI_CHECK_OK")


if __name__ == "__main__":
    main()
