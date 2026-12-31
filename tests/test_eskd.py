"""Independent form dimensions, training constraints and defect classifications."""

import runpy
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
import pytest
from test_rpc_handlers import rpc_module  # noqa: F401

cases = runpy.run_path(str(Path(__file__).parent / "native/eskd_cases.py"))


@pytest.mark.parametrize("spec", [True, False])
def test_border_and_title(rpc_module, spec):
    from rpc_server.eskd_forms import Paper

    width, h = (210, 40) if spec else (420, 55)
    data = dict(metadata=cases["ASSEMBLY"], profile="A3", revision="A1")
    root = ET.fromstring(Paper(spec).finish(data))
    assert root.get("viewBox") == f"0 0 {width} 297"
    for key, expected in [
        ("frame", [20, 5, width - 25, 287]),
        ("title", [width - 190, 292 - h, 185, h]),
    ]:
        node = root.find(f".//*[@id='{key}']")
        assert [int(node.get(x)) for x in ("x", "y", "width", "height")] == expected
    assert (root.find(".//*[@id='scale']") is None) == spec


@pytest.mark.parametrize(
    "key,value",
    [
        ("material", " "),
        ("name", None),
        ("sheet", True),
        ("sheets", 2),
        ("scale", "4:1"),
        ("signature", "admin"),
        ("ra_um", "0.1"),
        ("fit", "H7"),
        ("upper_mm", "1.5"),
    ],
)
def test_metadata(rpc_module, key, value):
    from rpc_server.eskd import validate

    validate("P3", cases["PART"], "U1")
    with pytest.raises(ValueError):
        validate("P3", dict(cases["PART"], **{key: value}), "U1")


@pytest.mark.parametrize(
    "key,bad,code",
    [
        ("scale", "1:2", "SCALE"),
        ("material", "", "MISSING_FIELDS"),
        ("frame", 0, "FRAME"),
        ("fit", "g6", "METADATA"),
    ],
)
def test_defect(rpc_module, tmp_path, key, bad, code):
    from rpc_server.eskd import forms, audit, SheetError

    svg = forms.part(
        dict(profile="P3", revision="U1", metadata=cases["PART"], holes_mm=[])
    )
    path = tmp_path / "template.svg"
    path.write_text(svg, encoding="utf-8")
    audit(path, svg)
    root = ET.fromstring(svg)
    node = root.find(f".//*[@id='{key}']")
    if key == "frame":
        node.set("x", str(bad))
    else:
        node.text = bad
    ET.ElementTree(root).write(path, encoding="utf-8")
    with pytest.raises(SheetError) as err:
        audit(path, svg)
    assert err.value.code == code


def test_partial_draft_removed(rpc_module, tmp_path, monkeypatch):
    from rpc_server import eskd

    path = tmp_path / "P3.FCStd"
    path.write_bytes(b"fixture")
    closed = []
    app = SimpleNamespace(
        ActiveDocument=None,
        listDocuments=dict,
        openDocument=lambda _: SimpleNamespace(Name="P3", recompute=lambda: None),
        closeDocument=closed.append,
    )
    monkeypatch.setattr(eskd, "design", lambda *_: {"drawing": ({}, [], "svg")})

    def fail(*args):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(eskd.sheets, "projections", fail)
    opts = dict(
        source=str(path),
        profile="P3",
        directory=str(tmp_path),
        issue_id="test",
        metadata=cases["PART"],
        revision="U1",
    )
    result = eskd.operation(app, None, (tmp_path,), "eskd_publish", opts)
    assert result["error"] == "interrupted" and not result["ready"]
    assert closed == ["P3"] and list(tmp_path.iterdir()) == [path]


def test_wide_name(rpc_module):
    from rpc_server.eskd_forms import Paper, SheetError

    with pytest.raises(SheetError, match="Shorten name"):
        Paper().finish(
            dict(
                metadata=dict(cases["PART"], name="Щ" * 20), profile="P3", revision="U1"
            )
        )
