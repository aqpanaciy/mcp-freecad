"""Protocol negotiation, catalog identity and owner restrictions."""
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [13, 22, "14", None, True])
def test_catalog_requires_exact_protocol(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               component_catalog=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).component_catalog("insert", {})
    assert result["mutation_outcome"] == "not_started" and not calls


@pytest.mark.parametrize("protocol", [13, 14, 15, 16, 17, 18, 19, 20, 21])
def test_design_compatibility(protocol: int) -> None:
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               part_design=lambda *args: {"success": True})
    with running_server(listener) as (host, port):
        assert FreeCADConnection(host, port).part_design("inspect", "Doc", {})["success"]


def test_restricted_catalog(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.component_catalog("search", {})


@pytest.fixture
def washer() -> dict:
    return dict(sku="W", revision="1", family="washer", unit="mm", sha256="a"*64,
                file="W.FCStd", dimensions=dict(outer=20, bore=10.2, length=2),
                material="steel", source="fixture", terms="MIT",
                mates=dict(start=[0, 0, 0], end=[0, 0, 2], axis=[0, 0, 1]))


def test_no_implicit_update(tmp_path: Path, rpc_module: Any, washer: dict) -> None:
    from rpc_server.catalog import catalog
    path = tmp_path / "manifest.json"
    revisions = [washer, dict(washer, revision="2", file="W2.FCStd")]
    path.write_text(json.dumps(dict(schema=1, items=revisions)))
    opts = dict(catalog_dir=str(tmp_path), sku="W")
    result = catalog(None, None, (tmp_path,), "search", opts)
    assert result["match"] == "ambiguous" and result["items"] == revisions
    missing = catalog(None, None, (tmp_path,), "search", dict(opts, revision="3"))
    assert missing["match"] == "missing" and not missing["items"]
    for kwargs in (opts, dict(opts, revision="1")):
        denied = catalog(None, None, (tmp_path,), "insert", kwargs)
        assert not denied["success"] and denied["mutation_outcome"] == "not_started"
    path.write_text(json.dumps(dict(schema=1, items=[washer, washer])))
    assert not catalog(None, None, (tmp_path,), "search", opts)["success"]


@pytest.mark.parametrize("changes", [dict(unit="m"), dict(sha256="invalid"), dict(revision=""),
                                     dict(mates={}), dict(dimensions=dict(outer=20, bore=21, length=2))])
def test_invalid_manifest(tmp_path: Path, rpc_module: Any, washer: dict, changes: dict) -> None:
    from rpc_server.catalog import manifest
    (tmp_path / "manifest.json").write_text(json.dumps(dict(schema=1, items=[dict(washer, **changes)])))
    with pytest.raises(ValueError):
        manifest(tmp_path)


def test_catalog_paths(tmp_path: Path, rpc_module: Any) -> None:
    from rpc_server.catalog import directory, read_file
    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(PermissionError):
        directory(str(tmp_path), (root,))
    with pytest.raises(PermissionError):
        directory(str(root), ())
    for name in ("../W.FCStd", "other/W.FCStd", str(tmp_path / "W.FCStd"), "W.FCStd:alt"):
        with pytest.raises(ValueError):
            read_file(root, name)
