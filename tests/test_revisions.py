import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from freecad_mcp.delivery import Delivery, write
from freecad_mcp.handoff import inventory, read, sha
from freecad_mcp.revisions import validate, verify_chain
from freecad_mcp.validation import references, verdict

EXAMPLES = Path(__file__).resolve().parents[1] / "examples/plates"
FIRST = read(EXAMPLES / "R03.json")
SECOND = read(EXAMPLES / "R04.json")


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"revision": ""}, "ID"),
        ({"product": "../a"}, "ID"),
        ({"revision": "COM1"}, "ID"),
        ({"product": "a\\b"}, "ID"),
        ({"parent": "r03"}, "Self"),
        ({"schema": "plate/2"}, "schema"),
        ({"unit": "inch"}, "unit"),
        ({"spec_mm": {}}, "Clarification"),
        ({"formats": ["FCStd", "drawing"]}, "Drawings"),
        ({"formats": []}, "format"),
        ({"formats": ["STEP", "STEP"]}, "format"),
        ({"tolerances": {}}, "tolerances"),
        ({"extra": None}, "fields"),
        *[
            ({"spec_mm": FIRST["spec_mm"] | patch}, reason)
            for patch, reason in [
                ({"T": None}, "Clarification"),
                ({"L": -1}, "positive"),
                ({"E": 4}, "edge"),
                ({"D": True}, "positive"),
                ({"W": 38}, "overlap"),
                ({"T": float("inf")}, "finite"),
            ]
        ],
    ],
)
def test_preflight(tmp_path, change, reason):
    send = AsyncMock()
    with pytest.raises(ValueError, match=reason):
        Delivery(tmp_path, FIRST | change, send, "test")
    send.assert_not_called()
    assert not list(tmp_path.iterdir())


class Server:
    def __init__(self, root):
        self.root = root
        self.tools = []
        self.timeout = False
        self.mode = "trusted"

    async def __call__(self, tool, args):
        self.tools.append(tool)
        if tool == "get_rpc_status":
            return {
                "version_check": "ok",
                "gui_dispatch": {"ready": True},
                "server_id": "same",
                "access_policy": {"mode": self.mode, "project_roots": [str(self.root)]},
            }
        if tool == "open_document":
            assert Path(args["path"]).read_bytes() == self.original
            return {"document_name": "Copy"}
        if tool in ("create_part_design_plate", "update_plate_parameters"):
            self.spec = args["values"]
            if self.timeout:
                raise TimeoutError
        elif tool == "inspect_body":
            return {"values_mm": self.spec, "tip": "Pocket", "solid_count": 1}
        elif tool in ("save_document_copy", "export_step"):
            file = Path(args["path"])
            file.write_bytes(str(self.spec).encode())
            if tool == "save_document_copy":
                self.original = file.read_bytes()
        elif tool == "validate_geometry":
            file = Path(args["path"])
            native = file.suffix == ".FCStd"
            refs = references(self.spec, native)
            return dict(
                verdict(refs, {k: v[0] for k, v in refs.items()}),
                spec_mm=self.spec,
                sha256=sha(file),
                format="FCStd" if native else "STEP",
            )
        else:
            assert tool in ("create_document", "close_document")


def issue(server, job, resume=False):
    return asyncio.run(Delivery(server.root, job, server, "test").run(resume=resume))


def test_tree_copy_replay_collision_and_namespace(tmp_path):
    server = Server(tmp_path)
    a = issue(server, FIRST)
    folder = tmp_path / "products/BRKT-07"
    original = inventory(folder / "R03")
    b = issue(server, SECOND)
    assert b["STEP"]["volume"] == pytest.approx(195587.256842)
    assert read(folder / "R04/release.json")["parent"]["changes_mm"] == {"W": [90, 110]}
    assert inventory(folder / "R03") == original
    assert server.tools.count("update_plate_parameters") == 1
    server.tools.clear()
    assert issue(server, SECOND) == b
    with pytest.raises(ValueError, match="another request"):
        issue(server, SECOND | {"formats": ["STEP"]})
    with pytest.raises(ValueError, match="collision"):
        issue(server, FIRST | {"product": "brkt-07"})
    assert not server.tools
    for rev in ("P2", "A1", "B1"):
        assert issue(server, FIRST | {"revision": rev}) == a


@pytest.mark.parametrize("fmt", ["STEP", "FCStd"])
def test_subset_and_recovery(tmp_path, fmt):
    server = Server(tmp_path)
    server.timeout = True
    job = FIRST | {"formats": [fmt]}
    with pytest.raises(TimeoutError):
        issue(server, job)
    assert set(issue(server, job, resume=True)) == {fmt}
    assert server.tools.count("create_part_design_plate") == 1
    if fmt == "STEP":
        with pytest.raises(ValueError, match="native"):
            issue(server, SECOND)


@pytest.mark.parametrize("case", ["missing", "foreign", "parent", "measurement", "cycle"])
def test_tampering(tmp_path, case):
    server = Server(tmp_path)
    issue(server, FIRST)
    issue(server, SECOND)
    folder = tmp_path / "products/BRKT-07"
    target = folder / "R04"
    manifest = target / "release.json"
    data = read(manifest)
    if case == "missing":
        (target / "model.FCStd").unlink()
    if case == "foreign":
        (target / "plate.step").write_bytes((folder / "R03/plate.step").read_bytes())
    if case == "parent":
        data["parent"]["revision"] = "XX"
    if case == "measurement":
        report = read(target / "step.json")
        next(c for c in report["checks"] if c["metric"] == "volume")["actual"] += 50
        write(target / "step.json", report)
    if case == "cycle":
        write(target / "request.json", SECOND | {"parent": "R04"})
    data["files"] = inventory(target)
    write(manifest, data)
    with pytest.raises(ValueError):
        verify_chain(folder, "R04")


def test_restricted_and_outside(tmp_path):
    server = Server(tmp_path)
    server.mode = "restricted"
    with pytest.raises(ValueError, match="trusted"):
        issue(server, FIRST)
    server.mode = "trusted"
    server.root = tmp_path / "elsewhere"
    with pytest.raises(ValueError, match="permitted"):
        asyncio.run(Delivery(tmp_path, FIRST, server, "test").run())
    assert server.tools == ["get_rpc_status"] * 2
    assert not list(tmp_path.iterdir())


def test_examples_match_schema():
    schema = read(EXAMPLES / "plate.schema.json")
    for job in FIRST, SECOND:
        validate(job)
        assert set(job) == set(schema["required"])
        assert job["schema"] == schema["properties"]["schema"]["const"]
        assert set(job["formats"]) == set(schema["properties"]["formats"]["items"]["enum"])
