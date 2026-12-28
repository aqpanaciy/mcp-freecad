import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freecad_mcp.delivery import Delivery, check_request, invoke
from freecad_mcp.handoff import PLATES, read, verify


@pytest.mark.parametrize(
    "spec,error",
    [
        ({"T": None}, "Clarification"),
        ({"E": 3}, "E > D/2"),
        ({"W": 26}, "2E > D"),
        ({"L": float("inf")}, "finite"),
        ({"T": True}, "finite"),
        ({"L": 101}, "Unsupported"),
    ],
)
def test_bad_brief_before_connection(tmp_path, spec, error):
    send = AsyncMock()
    with pytest.raises(ValueError, match=error):
        Delivery(tmp_path, {"revision": "P1", "spec_mm": PLATES["P1"] | spec}, send, "test")
    send.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_independent_tasks():
    for rev in ("A1", "B1"):
        check_request({"revision": rev})
        with pytest.raises(ValueError):
            check_request({"revision": rev, "spec_mm": PLATES["P1"]})


def test_unknown_outcome_never_replays(tmp_path):
    calls = []
    server = "first"

    async def send(tool, args):
        calls.append(tool)
        if tool == "get_rpc_status":
            return {
                "version_check": "ok",
                "gui_dispatch": {"ready": True},
                "server_id": server,
                "access_policy": {"mode": "trusted", "project_roots": [str(tmp_path.resolve())]},
            }
        if tool == "create_part_design_plate":
            raise TimeoutError
        if tool == "inspect_body":
            return {"values_mm": {}}
        assert tool == "create_document"

    def run(resume):
        job = {"revision": "P1", "spec_mm": PLATES["P1"]}
        asyncio.run(Delivery(tmp_path, job, send, "test").run(resume=resume))

    with pytest.raises(TimeoutError):
        run(False)
    assert read(tmp_path / ".P1.work/state.json")["phase"] == "mutation_pending"
    with pytest.raises(FileExistsError):
        run(False)
    server = "new"
    with pytest.raises(ValueError, match="Unknown outcome"):
        run(True)
    server = "first"
    for _ in range(3):
        with pytest.raises(ValueError, match="Unconfirmed"):
            run(True)
    with pytest.raises(ValueError, match="limit"):
        run(True)
    assert calls.count("create_part_design_plate") == 1
    assert calls.count("inspect_body") == 3
    assert not (tmp_path / "P1").exists()


@pytest.mark.parametrize("flag", ["isError", "is_error"])
def test_missing_solver(flag):
    client = AsyncMock()
    client.call_tool.return_value = SimpleNamespace(
        **{flag: True}, content=[SimpleNamespace(text='{"code":"MISSING_SOLVER","success":false}')]
    )
    with pytest.raises(RuntimeError, match="B1 displacement and reaction unavailable"):
        asyncio.run(invoke(client, "start_beam_study", {}))


def test_no_missing_or_substituted_files(tmp_path):
    folder = tmp_path / "P1"
    folder.mkdir()
    (folder / "release.json").write_text('{"revision":"P1","files":{"model.FCStd":"abc"}}')
    for data in (None, b"wrong revision"):
        if data:
            (folder / "model.FCStd").write_bytes(data)
        with pytest.raises(ValueError, match="Missing, changed"):
            verify(tmp_path, "P1")


@pytest.mark.parametrize("flag", ["isError", "is_error"])
def test_text_error_from_sdk(flag):
    client = AsyncMock()
    client.call_tool.return_value = SimpleNamespace(
        **{flag: True}, content=[SimpleNamespace(text="unavailable")]
    )
    with pytest.raises(RuntimeError, match="inspect_body: unavailable"):
        asyncio.run(invoke(client, "inspect_body", {}))
