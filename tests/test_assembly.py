"""Protocol, catalog identity and native assembly preconditions."""
import csv
import io
import json
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [14, 22, "15", None, True])
def test_assembly_protocol(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               assembly_operation=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).assembly_operation("solve", {})
    assert result["mutation_outcome"] == "not_started" and not calls


@pytest.mark.parametrize("protocol", [14, 15, 16, 17, 18, 19, 20, 21])
def test_catalog_compatibility(protocol: int) -> None:
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               component_catalog=lambda *args: {"success": True})
    with running_server(listener) as (host, port):
        assert FreeCADConnection(host, port).component_catalog("search", {})["success"]


def test_restricted_assembly(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.assembly_operation("solve", {})


@pytest.mark.parametrize("value", [True, float("inf"), float("nan"), None, "5"])
def test_non_numeric_offsets(rpc_module: Any, value: Any) -> None:
    from rpc_server.assembly import number
    with pytest.raises(ValueError):
        number(value)


def test_bom_revision_identity(rpc_module: Any) -> None:
    from rpc_server.assembly import bom

    def obj(name: str, rev: str, checksum: str) -> Any:
        spec = dict(sku="W", revision=rev, sha256=checksum, material="steel, plain")
        return SimpleNamespace(CatalogSKU="W", CatalogRevision=rev, CatalogSHA256=checksum,
                               CatalogInstance=name, CatalogSpec=json.dumps(spec))

    items = {"a": obj("a", "1", "x"), "b": obj("b", "1", "x"), "c": obj("c", "2", "y")}
    rows, text = bom(items)
    assert [r["quantity"] for r in rows] == [2, 1]
    assert list(csv.DictReader(io.StringIO(text)))[0]["material"] == "steel, plain"
    with pytest.raises(ValueError, match="Distinct hashes"):
        bom(dict(items, d=obj("d", "1", "z")))
