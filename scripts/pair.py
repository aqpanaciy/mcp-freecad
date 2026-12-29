"""Manage one manual FreeCAD addon installation and its isolated server environments."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from release import artifacts, digest, verify


def version(addon: Path) -> str:
    root = ET.parse(addon / "package.xml").getroot()
    if root.findtext(".//{*}classname") != "FreeCADMCPAddonWorkbench":
        raise ValueError("Unexpected addon")
    return root.findtext("{*}version") or ""


def inventory(folder: Path) -> dict:
    return {
        f.relative_to(folder).as_posix(): digest(f)
        for f in folder.rglob("*")
        if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"
    }


def check_modules(cli: Path, expected: dict) -> None:
    env = cli.parent.parent
    modules = (
        env / "Lib/site-packages/freecad_mcp"
        if os.name == "nt"
        else env / "lib/python3.12/site-packages/freecad_mcp"
    )
    if (
        not {"delivery.py", "handoff.py", "server.py"} <= expected.keys()
        or inventory(modules) != expected
    ):
        raise ValueError("Installed server files differ from the wheel")


def check(record: dict, addon: Path) -> None:
    if not (addon / "InitGui.py").is_file() or not (addon / "rpc_server/rpc_server.py").is_file():
        raise ValueError("Missing addon files")
    if inventory(addon) != record["addon"] or version(addon) != record["version"]:
        raise ValueError("Addon changed or incomplete")
    cli = Path(record["command"])
    if "manifest" in record:
        check_modules(cli, record["modules"])
    if digest(cli) != record["sha256"]:
        raise ValueError("Server command changed")
    output = subprocess.check_output([cli, "--version"], text=True, timeout=60).strip()
    if output != record["identity"]:
        raise ValueError(f"Unexpected server version: {output}")


def record_for(cli: Path, addon: Path, name: str, expected: str) -> dict:
    record = {
        "command": str(cli.resolve(strict=True)),
        "sha256": digest(cli),
        "version": expected,
        "identity": f"{name} {expected}",
        "addon": inventory(addon),
    }
    check(record, addon)
    return record


def write(path: Path, value: object) -> None:
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    tmp.replace(path)


def switch(
    state: Path, live: Path, old: dict, new: dict, staged: Path, *, rollback: bool = False
) -> None:
    backup = state / ("backup-" + uuid.uuid4().hex)
    history = old["history"] + [{"pair": old["pair"], "backup": backup.name}]
    target = {"pair": new, "history": old["history"][:-1] if rollback else history}
    pending = state / "pending.json"
    write(pending, {"old": old, "backup": backup.name, "staged": staged.name})
    try:
        if old["pair"]:
            live.rename(backup)
        staged.rename(live)
        check(new, live)
        write(state / "active.json", target)
        pending.unlink()
    except BaseException:
        recover(state, live)
        raise


def recover(state: Path, live: Path) -> None:
    pending = state / "pending.json"
    info = json.loads(pending.read_bytes())
    backup = state / info["backup"]
    old = info["old"]
    if backup.exists() or not old["pair"]:
        if live.exists():
            live.rename(state / ("interrupted-" + uuid.uuid4().hex))
        if backup.exists():
            backup.rename(live)
    if old["pair"]:
        check(old["pair"], live)
    write(state / "active.json", old)
    pending.unlink()


def manage(args: argparse.Namespace) -> None:
    profile = args.profile.resolve(strict=True)
    state = profile / ".mcp-freecad"
    live = profile / "Mod/FreeCADMCP"
    if live.is_symlink() or live.is_junction() or state.is_symlink() or state.is_junction():
        raise ValueError("Use a regular profile with a manually installed addon")
    data = verify(args.folder, args.sha256) if args.action == "install" else None
    if (profile / "Mod").resolve() != profile / "Mod":
        raise ValueError("Linked Mod directory")
    for other in (profile / "Mod").glob("*/package.xml"):
        if other.parent != live and "FreeCADMCPAddonWorkbench" in other.read_text(
            encoding="utf-8", errors="ignore"
        ):
            raise ValueError("Another FreeCADMCP workbench is installed")
    state.mkdir(exist_ok=True)
    lock = state / "writer.lock"
    lock.touch(exist_ok=False)
    try:
        if args.action == "recover":
            recover(state, live)
            return
        if (state / "pending.json").exists():
            raise ValueError("Unfinished change. Stop both applications and run recover.")
        active = state / "active.json"
        old = json.loads(active.read_bytes()) if active.exists() else {"pair": None, "history": []}
        if old["pair"]:
            check(old["pair"], live)
        elif live.exists():
            if args.action != "install" or not args.previous_server:
                raise ValueError("Provide --previous-server for a manual 0.1.35 installation")
            old["pair"] = record_for(args.previous_server, live, "freecad-mcp", "0.1.35")
        if args.action == "status":
            print(json.dumps(old["pair"], indent=2))
            return
        if args.action == "rollback":
            if not old["history"] or not old["history"][-1]["pair"]:
                raise ValueError("No previous pair")
            previous = old["history"][-1]
            staged = state / ("restore-" + uuid.uuid4().hex)
            shutil.copytree(state / previous["backup"], staged)
            new = previous["pair"]
            check(new, staged)
        else:
            assert data is not None
            if old["pair"] and old["pair"].get("manifest") == args.sha256.lower():
                print("Already installed", old["pair"]["command"])
                return
            live.parent.mkdir(exist_ok=True)
            slot = Path(tempfile.mkdtemp(dir=state, prefix="server-"))
            wheel, _, archive = artifacts(data["version"])
            with zipfile.ZipFile(args.folder / archive) as src:
                src.extractall(slot)
            staged = slot / "FreeCADMCP"
            env = slot / "env"
            subprocess.run(["uv", "venv", "--python", "3.12", str(env)], check=True)
            scripts = env / ("Scripts" if os.name == "nt" else "bin")
            suffix = ".exe" if os.name == "nt" else ""
            subprocess.run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    scripts / ("python" + suffix),
                    args.folder / wheel,
                ],
                check=True,
            )
            new = record_for(
                scripts / ("mcp-freecad" + suffix), staged, "mcp-freecad", data["version"]
            )
            with zipfile.ZipFile(args.folder / wheel) as package:
                modules = {
                    name.removeprefix("freecad_mcp/"): hashlib.sha256(
                        package.read(name)
                    ).hexdigest()
                    for name in package.namelist()
                    if name.startswith("freecad_mcp/") and not name.endswith("/")
                }
            new.update(manifest=args.sha256.lower(), commit=data["commit"], modules=modules)
            check_modules(Path(new["command"]), modules)
        switch(state, live, old, new, staged, rollback=args.action == "rollback")
        print("Pair installed. Configure the client with this absolute command:", new["command"])
    finally:
        lock.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    install = actions.add_parser("install")
    install.add_argument("folder", type=Path)
    install.add_argument("sha256")
    install.add_argument("--previous-server", type=Path)
    for action in ("status", "rollback", "recover"):
        actions.add_parser(action)
    manage(parser.parse_args())
