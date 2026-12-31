"""Opt-in native FreeCAD checks, also run by the Windows CI job."""

import asyncio
import json
import os
from pathlib import Path
import sys

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from freecad_mcp.headless import run_headless

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))
pytestmark = pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")


def test_native_headless_through_an_open_stdio_session() -> None:
    async def exercise() -> None:
        # A real MCP pipe remains open while FreeCADCmd runs, as in #179.
        script = (
            "from freecad_mcp import server; "
            f"server.state.freecadcmd = {COMMAND!r}; server.mcp.run()"
        )
        params = StdioServerParameters(command=sys.executable, args=["-c", script], env=dict(os.environ))
        with anyio.fail_after(90):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    reply = await session.call_tool("execute_code_headless", {
                        "code": "import FreeCAD, Part; print('VOLUME', Part.makeCylinder(5, 10).Volume)",
                        "timeout": 30,
                    })
                    assert not reply.isError, reply
                    assert "785.398" in str(reply), reply
    asyncio.run(exercise())


def test_native_headless_preserves_partial_output() -> None:
    reply = run_headless("print('BEFORE_FAILURE'); raise ValueError('native test')", 30, COMMAND)
    assert not reply["success"], reply
    assert "BEFORE_FAILURE" in reply["output"] and "ValueError" in reply["output"]


def test_native_fem_repeated_solve_and_atomic_creation() -> None:
    ccx = os.environ.get("FREECAD_TEST_CCX")
    if not ccx:
        pytest.skip("set FREECAD_TEST_CCX to the CalculiX executable")
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/fem_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}, 'CCX_PATH': {ccx!r}}})"
    )
    reply = run_headless(code, 120, COMMAND)
    assert reply["success"], reply
    assert "NATIVE_FEM_OK" in reply["output"], reply


def test_native_sheet_reference_removal() -> None:
    addon = Path(__file__).resolve().parents[1] / "addon/FreeCADMCP"
    code = f"""
import sys
import FreeCAD as App, Part
sys.path.insert(0, {str(addon)!r})
from rpc_server.model_sheet import describe, SheetError
doc = App.newDocument()
body = doc.addObject('Part::Feature', 'Body')
plate = Part.makeBox(150,90,12)
for x,y in [(15,15),(135,15),(15,75),(135,75)]:
    plate = plate.cut(Part.makeCylinder(4,12,App.Vector(x,y,0)))
body.Shape = plate
doc.recompute()
options = dict(profile='P3', paper='A4', main_view='Auto', revision='R1')
assert describe(App,doc,options,'fixture')[0]['dimensions_mm']['H4  Y']==75
from rpc_server.eskd import design, U1
options['metadata']=dict(U1,organization='Training',designation='P3',name='Plate',material='Steel',scale='1:1',sheet=1,sheets=1)
draft=design(App,doc,options,'fixture')['drawing']
assert draft[0]['approval']=='pending' and 'H7/g6' in draft[2]
body.Shape = plate.fuse(Part.makeCylinder(4,12,App.Vector(135,75,0))).removeSplitter()
doc.recompute()
try:
    describe(App,doc,options,'changed')
except SheetError as exc:
    assert exc.code=='LOST_REFERENCE' and len(exc.details['candidates'])==3
    print('REMOVAL_OK')
else:
    raise AssertionError('missing hole accepted')
"""
    reply = run_headless(code, 60, COMMAND)
    assert reply["success"] and "REMOVAL_OK" in reply["output"], reply


def test_native_property_contracts() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/property_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    reply = run_headless(code, 60, COMMAND)
    assert reply["success"], reply
    assert "NATIVE_PROPERTY_CONTRACTS_OK" in reply["output"], reply


def test_native_capture_dimensions_and_padding() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/capture_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    reply = run_headless(code, 30, COMMAND)
    assert reply["success"], reply
    if "NATIVE_CAPTURE_QT6_UNAVAILABLE" in reply["output"]:
        pytest.skip("Screenshot fallbacks require Qt 6/PySide6")
    assert "NATIVE_CAPTURE_SIZE_OK" in reply["output"]


def test_native_measurements(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/measurement_scenario.py"
    options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path)}
    result = run_headless(f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})", 60, COMMAND)
    assert result["success"], result
    assert "NATIVE_MEASUREMENTS_OK" in result["output"], result


def test_native_exchange(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/exchange_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"NATIVE_EXCHANGE_OK {phase}" in result["output"], result


def test_native_parameters(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/parameter_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"NATIVE_PARAMETERS_OK {phase}" in result["output"], result


def test_native_named_parameters(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/named_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"NAMED_OK {phase}" in result["output"], result


def test_native_sketches(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/sketch_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"NATIVE_SKETCHES_OK {phase}" in result["output"], result


def test_native_curves(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/curve_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"CURVES_OK {phase}" in result["output"], result


def test_native_features(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/feature_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"FEATURES_OK {phase}" in result["output"], result


def test_native_references(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/reference_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 100, COMMAND)
        assert result["success"], result
        assert f"REFERENCES_OK {phase}" in result["output"], result


def test_native_validation(tmp_path: Path) -> None:
    import runpy
    scenario = Path(__file__).parent / "native/validation_run.py"
    runpy.run_path(str(scenario))["exercise"](tmp_path, COMMAND)


def test_native_assembly(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/assembly_scenario.py"
    for phase in ("create", "read", "repair"):
        options = dict(ADDON_PATH=str(root / "addon/FreeCADMCP"), OUTPUT_DIR=str(tmp_path),
                       PHASE=phase, GENERATOR=str(root / "scripts/build_component_catalog.py"))
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"ASSEMBLY_OK {phase}" in result["output"], result


def test_native_spatial(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/spatial_cases.py"
    for phase in ("create", "read"):
        options = dict(ADDON_PATH=str(root / "addon/FreeCADMCP"), OUTPUT_DIR=str(tmp_path), PHASE=phase)
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 100, COMMAND)
        assert result["success"] and f"SPATIAL_OK {phase}" in result["output"], result


def test_catalog_publication(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/catalog_publication.py"
    options = dict(OUTPUT_DIR=str(tmp_path), GENERATOR=str(root / "scripts/publish_catalog.py"))
    code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
    result = run_headless(code, 100, COMMAND)
    assert result["success"] and "PUBLICATION_OK" in result["output"], result


def test_native_catalog(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/catalog_scenario.py"
    for phase in ("create", "insert", "read"):
        options = dict(ADDON_PATH=str(root / "addon/FreeCADMCP"), OUTPUT_DIR=str(tmp_path),
                       PHASE=phase, GENERATOR=str(root / "scripts/build_component_catalog.py"))
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"CATALOG_OK {phase}" in result["output"], result


def test_native_design(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/design_scenario.py"
    for phase in ("write", "read"):
        options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path), "PHASE": phase}
        code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
        result = run_headless(code, 60, COMMAND)
        assert result["success"], result
        assert f"NATIVE_DESIGN_OK {phase}" in result["output"], result


def test_native_static_study(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/static_scenario.py"
    options = {"ADDON_PATH": str(root / "addon/FreeCADMCP"), "OUTPUT_DIR": str(tmp_path)}
    code = f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})"
    reply = run_headless(code, 120, COMMAND)
    assert reply["success"] and "NATIVE_STATIC_OK" in reply["output"], reply
    if os.environ.get("FREECAD_STATIC_GMSH"):
        assert "STATIC_FIELDS_OK" in reply["output"], reply


def test_native_beam_study() -> None:
    if not os.environ.get("FREECAD_TEST_CCX"):
        pytest.skip("set FREECAD_TEST_CCX on a build with bundled CalculiX")
    root = Path(__file__).resolve().parents[1]
    code = (
        f"import runpy; runpy.run_path({str(root / 'tests/native/beam_scenario.py')!r}, "
        f"init_globals={{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    reply = run_headless(code, 120, COMMAND)
    assert reply["success"] and "NATIVE_BEAM_OK" in reply["output"], reply
