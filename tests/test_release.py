"""FC-13 integrity, compatibility and paired activation tests."""

import importlib.metadata
import json
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import bump_version as bump
    import pair
    import release
finally:
    sys.path.pop(0)


def test_fork_identity():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    meta = json.loads((ROOT / "server.json").read_bytes())
    version = importlib.metadata.version("mcp-freecad")
    assert f"<!-- mcp-name: {meta['name']} -->" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert project["name"] == meta["packages"][0]["identifier"] == "mcp-freecad"
    assert project["scripts"] == {"mcp-freecad": "freecad_mcp.server:main"}
    assert meta["name"] == "io.github.aqpanaciy/mcp-freecad"
    assert (
        meta["repository"]["url"]
        == project["urls"]["Repository"]
        == "https://github.com/aqpanaciy/mcp-freecad"
    )
    assert bump.check_manifests(bump.METADATA, bump.ROOT_METADATA)[0] == version
    bump.check_registry(bump.REGISTRY, version)


def test_candidate_order():
    ordered = ["0.1.35", "1.0.0rc1", "1.0.0rc2", "1.0.0rc10", "1.0.0", "1.0.1rc1"]
    assert sorted(ordered, key=bump.version_key) == ordered
    assert bump.release_version("1.0.0rc1") == "1.0.0-rc.1"


@pytest.mark.parametrize("index", range(3))
def test_tamper_before_install(tmp_path, index):
    names = release.artifacts("1.0.0rc1")
    for name in names:
        (tmp_path / name).write_bytes(b"fixture")
    manifest = tmp_path / "release.json"
    manifest.write_text(
        json.dumps(
            {
                "commit": "b" * 40,
                "release": "1.0.0-rc.1",
                "version": "1.0.0rc1",
                "files": {n: release.digest(tmp_path / n) for n in names},
            }
        )
    )
    expected = release.digest(manifest)
    release.verify(tmp_path, expected)
    (tmp_path / names[index]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Digest mismatch"):
        release.verify(tmp_path, expected)
    with pytest.raises(ValueError, match="manifest digest"):
        release.verify(tmp_path, "0" * 64)


@pytest.mark.parametrize("failure", ["busy", "after_addon", "crash"])
def test_failed_switch_preserves_previous_pair(tmp_path, monkeypatch, failure):
    state = tmp_path / "state"
    live = tmp_path / "live"
    staged = tmp_path / "staged"
    for folder in (state, live, staged):
        folder.mkdir()
    (live / "old").touch()
    (staged / "new").touch()
    old = {"pair": {"identity": "old"}, "history": []}
    pair.write(state / "active.json", old)
    new = {"identity": "new"}
    rename = Path.rename

    def move(path, dest):
        if failure == "busy" and path == live:
            raise PermissionError("locked")
        return rename(path, dest)

    def verify(record, path):
        if record == new:
            if failure == "crash":
                raise SystemExit
            raise OSError("after addon switch")
        assert (path / "old").exists()

    monkeypatch.setattr(Path, "rename", move)
    monkeypatch.setattr(pair, "check", verify)
    with pytest.raises((OSError, SystemExit)):
        pair.switch(state, live, old, new, staged)
    assert (live / "old").exists() and not (live / "new").exists()
    assert json.loads((state / "active.json").read_bytes()) == old
    assert not (state / "pending.json").exists()


def test_recover_after_process_termination(tmp_path, monkeypatch):
    old = {"pair": {"identity": "old"}, "history": []}
    pair.write(tmp_path / "pending.json", {"backup": "backup", "old": old})
    for name in ("live", "backup"):
        (tmp_path / name).mkdir()
    (tmp_path / "backup/old").touch()
    monkeypatch.setattr(pair, "check", lambda *args: None)
    pair.recover(tmp_path, tmp_path / "live")
    assert (tmp_path / "live/old").exists()
    assert json.loads((tmp_path / "active.json").read_bytes()) == old


def test_installed_server_tampering(tmp_path):
    cli = tmp_path / "Scripts/mcp-freecad.exe"
    modules = tmp_path / (
        "Lib/site-packages/freecad_mcp"
        if sys.platform == "win32"
        else "lib/python3.12/site-packages/freecad_mcp"
    )
    modules.mkdir(parents=True)
    for name in ("server.py", "delivery.py", "handoff.py"):
        (modules / name).write_text("original")
    expected = pair.inventory(modules)
    pair.check_modules(cli, expected)
    (modules / "delivery.py").write_text("changed")
    with pytest.raises(ValueError, match="differ"):
        pair.check_modules(cli, expected)
    (modules / "delivery.py").write_text("original")
    (modules / "handoff.py").unlink()
    with pytest.raises(ValueError, match="differ"):
        pair.check_modules(cli, expected)
