"""Protocol admission, unit handling and preflight for plate parameters."""
from types import SimpleNamespace
from typing import Any
from xmlrpc.client import Fault

import pytest

from freecad_mcp.freecad_client import FreeCADConnection
from test_rpc_concurrency import running_server
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("protocol", [10, 22, "11", None, True])
def test_parameters_require_compatible_protocol(protocol: Any) -> None:
    calls = []
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               plate_parameters=lambda *args: calls.append(args))
    with running_server(listener) as (host, port):
        result = FreeCADConnection(host, port).plate_parameters("create", "Doc", {})
    assert result["mutation_outcome"] == "not_started" and not calls


@pytest.mark.parametrize("protocol", [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21])
def test_exchange_remains_available(protocol: int) -> None:
    listener = SimpleNamespace(get_rpc_status=lambda: {"protocol_version": protocol},
                               exchange_file=lambda *args: {"success": True})
    with running_server(listener) as (host, port):
        assert FreeCADConnection(host, port).exchange_file("open_document", {})["success"]


def test_restricted_parameters(rpc_module: Any) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.plate_parameters("create", "Doc", {})


@pytest.mark.parametrize("value", [100, 100.0, "10 см", "10cm", "100 мм", "0.1 m", "100", "100 mm"])
def test_length_conversion(rpc_module: Any, value: Any) -> None:
    from rpc_server.parameters import DEFAULTS, resolve
    assert resolve(dict(DEFAULTS, L=value)) == (DEFAULTS, {})


@pytest.mark.parametrize("changes, field", [
    ({"L": "10 deg"}, "L"), ({"T": "10°"}, "T"), ({"T": "1 mm^2"}, "T"), ({"W": "=Invalid"}, "W"),
    ({"L": "=W", "W": "=L"}, "L"), ({"T": "=T"}, "T"), ({"E": "=E + D"}, "E"),
    ({"X": 1}, "X"), ({"D": 22, "L": 120}, "D"), ({"D": 20}, "D"), ({"W": 26}, "D"),
    ({"T": False}, "T"), ({"L": float("inf")}, "L"), ({"L": float("nan")}, "L"),
    ({"E": -1}, "E"), ({"L": "=W + obj.Name"}, "L"), ({"L": ""}, "L"), ({"T": 0}, "T"),
])
def test_rejected_fields(rpc_module: Any, changes: dict, field: str) -> None:
    from rpc_server.parameters import DEFAULTS, FieldError, resolve
    with pytest.raises(FieldError) as failure:
        resolve({**DEFAULTS, **changes})
    assert failure.value.field == field


def test_resolve_graph_before_assignment(rpc_module: Any) -> None:
    from rpc_server.parameters import DEFAULTS, resolve
    values, formulas = resolve(dict(DEFAULTS, L="=W+E", W="=E+E+E+E", E="1 cm"))
    assert values["L"] == 50 and values["W"] == 40
    assert formulas == {"L": "W + E", "W": "E + E + E + E"}


def test_pending_transaction_untouched(rpc_module: Any) -> None:
    from rpc_server.parameters import parameters
    doc = SimpleNamespace(Name="Doc", HasPendingTransaction=True)
    reply = parameters(doc, "create", {})
    assert not reply["success"] and reply["mutation_outcome"] == "not_started"
