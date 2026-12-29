"""Build a source-pinned release or verify it before installing any component."""

import argparse
import hashlib
import json
import re
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def artifacts(version: str) -> tuple[str, str, str]:
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:rc[1-9]\d*)?", version):
        raise ValueError("Invalid version")
    return (
        f"mcp_freecad-{version}-py3-none-any.whl",
        f"mcp_freecad-{version}.tar.gz",
        f"FreeCADMCP-{version}.zip",
    )


def verify(folder: Path, expected: str) -> dict:
    manifest = folder / "release.json"
    if digest(manifest) != expected.lower():
        raise ValueError("Release manifest digest mismatch")
    data = json.loads(manifest.read_bytes())
    names = artifacts(data["version"])
    if data["release"] != data["version"].replace("rc", "-rc."):
        raise ValueError("Release metadata mismatch")
    if set(names) != set(data["files"]) or not re.fullmatch("[0-9a-f]{40}", data["commit"]):
        raise ValueError("Incomplete release")
    for name in names:
        if digest(folder / name) != data["files"][name]:
            raise ValueError(f"Digest mismatch: {name}")
    return data


def build(folder: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    if git("status", "--porcelain"):
        raise ValueError("Build from a clean checkout")
    commit = git("rev-parse", "HEAD")
    folder.mkdir(parents=True, exist_ok=False)
    # Build exclusively from tracked files, excluding even ignored local files.

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        archive = Path(tmp) / "source.tar"
        git("archive", "--format=tar", "-o", str(archive), commit)
        with tarfile.open(archive) as src:
            src.extractall(source, filter="data")
        meta = json.loads((source / "server.json").read_bytes())
        version = meta["packages"][0]["version"]
        if (
            meta["name"] != "io.github.aqpanaciy/mcp-freecad"
            or meta["packages"][0]["identifier"] != "mcp-freecad"
        ):
            raise ValueError("Unexpected registry metadata")
        names = artifacts(version)
        subprocess.run(["uv", "build", "--out-dir", str(folder)], cwd=source, check=True)
        addon = source / "addon/FreeCADMCP"
        with zipfile.ZipFile(folder / names[2], "x", zipfile.ZIP_DEFLATED) as out:
            for path in sorted(addon.rglob("*")):
                if path.is_file():
                    out.write(path, path.relative_to(addon.parent))
            out.write(source / "LICENSE", "FreeCADMCP/LICENSE")
    data = {
        "commit": commit,
        "version": version,
        "release": meta["version"],
        "files": {name: digest(folder / name) for name in names},
    }
    manifest = folder / "release.json"
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    sha = digest(manifest)
    verify(folder, sha)
    print(f"{sha}  release.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", metavar="MANIFEST_SHA256")
    args = parser.parse_args()
    if args.verify is not None:
        print(verify(args.folder, args.verify))
    else:
        build(args.folder.resolve())
