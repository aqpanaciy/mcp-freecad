"""RPC admission and pure graph checks for FC-15."""

from types import SimpleNamespace
from xmlrpc.client import Fault

import pytest
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module as rpc_fixture

from freecad_mcp.freecad_client import FreeCADConnection

rpc_module = rpc_fixture


@pytest.mark.parametrize("protocol", [17, 18, 19, 20, 21, 22, None, "18", True])
def test_named_admission(protocol):
    calls = []
    listener = SimpleNamespace(
        get_rpc_status=lambda: {"protocol_version": protocol},
        named_parameters=lambda *args: calls.append(args) or {"success": True},
    )
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).named_parameters("read", "Doc", {})
    assert result["success"] == (protocol in (18, 19, 20, 21))
    assert calls == ([("read", "Doc", {})] if protocol in (18, 19, 20, 21) else [])


def test_restricted(rpc_module):
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.named_parameters("read", "Doc", {})


@pytest.mark.parametrize(
    "raw", ["15 см", "0,15 м", "150 мм", "0.15 m", "15 cm", "150mm", 150, 150.0]
)
def test_units(rpc_module, raw):
    from rpc_server.parameter_graph import resolve

    entries = {"Width": {"dimension": "length", "value": raw}}
    assert resolve(entries, {})["Width"]["value"] == 150


@pytest.mark.parametrize(
    "raw,reason",
    [
        ("=Thickness", "Thickness -> Thickness"),
        ("=Missing", "Missing reference"),
        ("=Thickness_2 / 0", "Division by zero"),
        ("=Thickness_2 + Turn", "Incompatible dimensions"),
        ("=Turn", "Expected length"),
        ("=Foo.bar", "Only names"),
        ("=open()", "Only names"),
        ("=2 ** 2", "Incompatible"),
        ("=2 # hi", "Invalid expression"),
        ("=True", "Only names"),
        ("12 pc", "Unknown unit"),
        ("12 deg", "Expected length"),
        (float("inf"), "finite"),
        (float("nan"), "finite"),
        (-2, "positive"),
        (0, "positive"),
        (True, "Expected"),
    ],
)
def test_preflight(rpc_module, raw, reason):
    from rpc_server.parameter_graph import resolve

    with pytest.raises(ValueError, match=reason):
        resolve(
            {
                "Thickness": {"dimension": "length", "positive": True, "value": raw},
                "Thickness_2": {"dimension": "length", "value": "1 mm"},
                "Turn": {"dimension": "angle", "value": "1 rad"},
            },
            {},
        )


def test_dependency_order(rpc_module):
    from rpc_server.parameter_graph import resolve

    entries = {
        k: {"dimension": "length", "value": v}
        for k, v in {
            "Start": "=Middle + Gap",
            "Middle": "=End / 2",
            "Gap": 0,
            "End": "=Start",
        }.items()
    }
    with pytest.raises(ValueError, match="Start -> Middle -> End -> Start"):
        resolve(entries, {})
    entries["End"]["value"] = "20 mm"
    entries["Face"] = {"dimension": "area", "value": "=Start * End"}
    entries["Negative"] = {"dimension": "length", "value": "=-Start"}
    rows = resolve(entries, {})
    assert rows["Face"]["value"] == 200 and rows["Face"]["unit"] == "mm²"
    assert rows["Start"]["dependencies"] == ["Middle", "Gap"]
    assert rows["Gap"]["value"] == 0 and rows["Negative"]["value"] == -10
    assert list(rows).index("End") < list(rows).index("Start")
