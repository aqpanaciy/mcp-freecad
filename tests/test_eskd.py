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
        ("organization", " "),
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


def segments(root: ET.Element) -> set[tuple[float, ...]]:
    return {
        tuple(float(e.get(a)) for a in ("x1", "y1", "x2", "y2"))
        for e in root.findall(".//{*}line")
    }


@pytest.mark.parametrize("spec", [False, True])
def test_gost_title_cells(rpc_module, spec):
    """Fixed coordinates from 2.104-2023 B.1 and B.2, independent of generator constants."""
    from rpc_server.eskd_forms import Paper, VERSION

    assert VERSION == "ESKD-0.2"
    doc = dict(metadata=cases["ASSEMBLY"], profile="A3", revision="A2")
    root = ET.fromstring(Paper(spec).finish(doc))
    lines = segments(root)
    texts = {e.get("id"): e for e in root.findall(".//{*}text")}
    x, y, split = (20, 252, 267) if spec else (230, 237, 262)
    assert {(x + t, y, x + t, 292) for t in (17, 40, 55, 65)} <= lines
    assert (x + 7, y, x + 7, split) in lines
    assert {(x, t, x + 65, t) for t in range(y + 5, 292, 5)} <= lines
    assert [texts[f"change{i}"].text for i in range(14, 19)] == [
        "Изм.",
        "Лист",
        "№ докум.",
        "Подп.",
        "Дата",
    ]
    assert {
        (x + 175, y, x + 175, y + 15),
        (x + 175, y + 5, x + 185, y + 5),
        (x + 65, y + 15, x + 185, y + 15),
        (x + 135, y + 15, x + 135, 292),
        (x + 135, y + 20, x + 185, y + 20),
        (x + 135, 277, x + 185, 277),
    } <= lines
    assert {(8, t, 20, t) for t in [147, 182, 207, 232, 267, 292]} <= lines
    assert {(8, 147, 8, 292), (13, 147, 13, 292)} <= lines
    for i in range(19, 24):
        assert texts[f"register{i}"].get("transform").startswith("rotate(-90 ")
    assert (
        texts["organization"].text == "Учебное бюро" and texts["version"].text == "A2"
    )
    assert float(texts["draft"].get("x")) < 20
    assert texts["format"].text == ("Формат А4" if spec else "Формат А3")
    if spec:
        assert {
            (160, 272, 160, 277),
            (165, 272, 165, 277),
            (170, 267, 170, 277),
            (185, 267, 185, 277),
        } <= lines
        assert [
            texts[k].text
            for k in ("literal", "sheet-label", "sheets-label", "sheet", "sheets")
        ] == ["Лит.", "Лист", "Листов", "1", "1"]
        assert "duplicate" not in texts
    else:
        assert {
            (370, 257, 370, 272),
            (375, 257, 375, 272),
            (380, 252, 380, 272),
            (397, 252, 397, 272),
            (365, 272, 415, 272),
            (385, 272, 385, 277),
            (295, 277, 365, 277),
        } <= lines
        assert [
            texts[k].text
            for k in ("literal", "mass-label", "scale-label", "sheet", "sheets")
        ] == ["Лит.", "Масса", "Масштаб", "Лист 1", "Листов 1"]
        assert texts["duplicate"].get("transform") == "rotate(180 55 12)"
        assert texts["duplicate"].text == texts["designation"].text == "УЧ.024.000 СБ"


def test_spec_grid_and_header(rpc_module):
    from rpc_server.eskd_forms import specification, assembly_sheet

    doc = dict(
        metadata=cases["ASSEMBLY"],
        profile="A3",
        revision="A1",
        rows=[],
        leaders=[],
        hatches=[],
    )
    spec = ET.fromstring(specification(doc))
    lines = segments(spec)
    assert {x for x, y, u, v in lines if y == 5 and v == 252 and x == u} == {
        26,
        32,
        40,
        110,
        173,
        183,
    }
    assert {y for x, y, u, v in lines if x == 20 and u == 205 and y == v} == set(
        range(20, 252, 8)
    )
    cells = [spec.find(f".//*[@id='col{i}']") for i in range(7)]
    assert [e.text for e in cells] == [
        "Формат",
        "Зона",
        "Поз.",
        "Обозначение",
        "Наименование",
        "Кол.",
        "Приме-",
    ]
    assert spec.find(".//*[@id='col6-cont']").text == "чание"
    for i, x in enumerate([23, 29, 36, 75, 141.5, 178, 194]):
        assert cells[i].get("x") == str(x) and cells[i].get("text-anchor") == "middle"
        assert cells[i].get("transform") == (
            f"rotate(-90 {x} 12.5)" if i in (0, 1, 2, 5) else None
        )
    drawing = ET.fromstring(assembly_sheet(doc))
    title = drawing.find(".//*[@id='section']")
    assert float(title.get("x")) == 205 and 19 + 4 < float(title.get("y")) < 37


@pytest.mark.parametrize(
    "target,attrib,value",
    [
        ("root", "opacity", "0"),
        ("Page", "display", "none"),
        ("template.svg", "visibility", "hidden"),
        ("template.svg", "style", "stroke: none; display: none;"),
        ("DrawingContent", "opacity", "0"),
    ],
)
def test_hidden_export(rpc_module, tmp_path, target, attrib, value):
    from rpc_server.eskd import forms, audit, SheetError

    svg = forms.Paper(True).finish(
        dict(metadata=cases["ASSEMBLY"], profile="A3", revision="A2")
    )
    root = ET.fromstring(svg)
    page = ET.Element("{http://www.w3.org/2000/svg}g", id="Page")
    layer = ET.SubElement(
        page,
        page.tag,
        id="template.svg",
        transform="scale(10.000000, 10.000000)",
        style="stroke: none;",
    )
    ET.SubElement(page, page.tag, id="DrawingContent")
    layer.extend(root)
    root[:] = [page]
    root.set("viewBox", "0 0 2100 2970")
    path = tmp_path / "sheet.svg"
    ET.ElementTree(root).write(path, encoding="utf-8")
    audit(path, svg)
    node = root if target == "root" else root.find(f".//*[@id='{target}']")
    node.set(attrib, value)
    ET.ElementTree(root).write(path, encoding="utf-8")
    with pytest.raises(SheetError) as err:
        audit(path, svg)
    assert err.value.code == "FRAME"
