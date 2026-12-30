"""Layout invariants, binding decisions and interrupted publication."""

from types import SimpleNamespace
import json
from xml.etree import ElementTree

import pytest

from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.mark.parametrize("paper", ["A4", "A3"])
@pytest.mark.parametrize("main", ["Auto", "Front", "Right"])
def test_layout(rpc_module, paper, main):
    from rpc_server.sheet_layout import plan, render, overlaps, SheetError

    data = dict(
        profile="P3",
        size_mm=[150, 110, 12],
        revision="P3b",
        source_sha256="b" * 64,
        holes_mm=[[x, y, 8] for x in (15, 135) for y in (15, 95)],
        dimensions_mm={"Width": 110},
        bom=[],
        callouts=[],
    )
    layout = plan(data, paper, main, None)
    assert layout["main"] == ("Top" if main == "Auto" else main)
    svg, zones = render(dict(data, layout=layout))
    assert ElementTree.fromstring(svg).tag.endswith("svg")
    assert all(
        not overlaps(z["rect"], q["rect"])
        for i, z in enumerate(zones)
        for q in zones[:i]
    )
    with pytest.raises(SheetError, match="larger sheet"):
        plan(data, paper, main, 4)
    with pytest.raises(SheetError, match="hole labels"):
        render(dict(data, layout=plan(data, paper, main, 0.1)))


def test_reference(rpc_module):
    from rpc_server.model_sheet import anchors, check_binding, SheetError

    def plate(w, e):
        return dict(
            profile="P3",
            source_sha256=str(w),
            anchors=anchors(
                [[x, y, 8] for x in (e, 150 - e) for y in (e, w - e)], [150, w, 12]
            ),
        )

    a, b, c = plate(90, 15), plate(110, 15), plate(110, 17)
    check_binding(b, a, None)
    with pytest.raises(SheetError) as err:
        check_binding(c, b, None)
    candidate = err.value.details["candidate"]
    assert err.value.code == "LOST_REFERENCE" and len(candidate["anchors"]) == 4
    with pytest.raises(SheetError):
        check_binding(c, b, dict(candidate, source_sha256="other"))
    check_binding(c, b, candidate)


def test_failure(rpc_module, tmp_path, monkeypatch):
    from rpc_server import model_sheet as m

    path = tmp_path / "a.FCStd"
    path.write_bytes(b"fixture")
    closed = []
    doc = SimpleNamespace(Name="Plate", recompute=lambda: None)
    app = SimpleNamespace(
        ActiveDocument=None,
        listDocuments=dict,
        openDocument=lambda _: doc,
        closeDocument=closed.append,
    )
    monkeypatch.setattr(m, "describe", lambda *_: ({"profile": "P3"}, [], "svg"))

    def fail(*args):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(m, "projections", fail)
    opts = dict(source=str(path), directory=str(tmp_path), issue_id="test")
    out = m.operation(app, None, (tmp_path,), "sheet_export", opts)
    assert not out["ready"] and out["mutation_outcome"] == "unpublished"
    assert closed == ["Plate"] and list(tmp_path.iterdir()) == [path]
    assert not m.operation(
        app, None, (tmp_path,), "sheet_export", dict(opts, issue_id="../bad")
    )["ready"]


def test_artifacts(rpc_module, tmp_path):
    from rpc_server import model_sheet as m

    for name in m.FILES:
        (tmp_path / name).write_bytes(b"{}")
    manifest = dict(files={name: m.sha(tmp_path / name) for name in m.FILES})
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert m.read(tmp_path) == {}
    (tmp_path / "sheet.svg").write_bytes(b"changed")
    with pytest.raises(m.SheetError, match="Changed artifact"):
        m.read(tmp_path)
