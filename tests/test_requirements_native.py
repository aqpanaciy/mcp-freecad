"""Exercise file import, omissions and complete-model measurements in real processes."""

import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from freecad_mcp.headless import run_headless
from freecad_mcp.requirements import verify

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))
pytestmark = pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND")


def test_missing_or_extra_solid(tmp_path: Path) -> None:
    path = tmp_path / "pair.FCStd"
    step = tmp_path / "pair.step"
    code = f"""
import FreeCAD as App, Part
doc=App.newDocument()
a=doc.addObject("Part::Box","First")
b=doc.addObject("Part::Box","Extra")
b.Placement=App.Placement(App.Vector(25,0,0),App.Rotation())
doc.recompute()
doc.saveAs({str(path)!r})
Part.makeCompound([a.Shape,b.Shape]).exportStep({str(step)!r})
"""
    run = run_headless(code, 60, COMMAND)
    assert run["success"], run
    row = {
        "id": "count",
        "object": "$model",
        "frame": "world",
        "quantity": "solids",
        "unit": "count",
        "expected": 1,
        "tolerance": 0,
        "required": True,
    }
    for source in (path, step):
        report = verify(source, [row], COMMAND, 60)
        assert report["status"] == "rejected" and report["checks"][0]["actual"] == 2
    tip = dict(
        row, id="tip", object="Body", quantity="tip", unit="exact", expected="End"
    )
    assert verify(step, [tip], COMMAND, 60)["checks"][0]["verdict"] == "unsupported"
    damaged = tmp_path / "missing.FCStd"
    with ZipFile(path) as src, ZipFile(damaged, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "Document.xml":
                data = data.replace(
                    b'type="Part::Box" name="Extra"',
                    b'type="Missing::Feature" name="Extra"',
                )
                assert b"Missing::Feature" in data
            dst.writestr(name, data)
    with pytest.raises(ValueError):
        verify(damaged, [row], COMMAND, 60)
