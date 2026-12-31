"""The installed console script must support discovery without a running FreeCAD GUI."""

import asyncio
import shutil
import sysconfig

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_cli_discovers_document_tools_without_freecad() -> None:
    # Use the entry point from this SDK matrix environment, even if another
    # mcp-freecad is installed elsewhere on PATH.
    command = shutil.which("mcp-freecad", path=sysconfig.get_path("scripts"))
    assert command is not None, "Missing mcp-freecad console script in the test environment"
    params = StdioServerParameters(command=command, args=[], env={"FREECAD_MCP_RESTRICTED": "0"})

    async def discover() -> set[str]:
        with anyio.fail_after(30):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await session.send_ping()
                    return {tool.name for tool in (await session.list_tools()).tools}

    names = asyncio.run(discover())
    assert {"publish_eskd_draft", "verify_eskd_draft", "publish_model_sheet", "verify_model_sheet", "export_drawing_package", "verify_drawing_package"} <= names
    assert {"start_static_study", "inspect_static_study", "cancel_static_study"} <= names
    assert {"start_beam_study", "inspect_beam_study", "cancel_beam_study"} <= names
    assert {"create_assembly", "inspect_assembly", "solve_assembly",
            "set_assembly_joint", "replace_assembly_component"} <= names
    assert {"create_spatial_assembly", "drive_spatial_assembly"} <= names
    assert {"search_components", "insert_component", "audit_component_links"} <= names
    assert {"validate_geometry", "verify_requirements"} <= names
    assert {"create_part_design_plate", "inspect_body", "create_cube_body", "set_edge_finish", "set_part_design_feature", "capture_geometry_reference", "resolve_geometry_reference", "reassign_geometry_reference"} <= names
    assert {"create_plate_sketches", "create_sketch", "add_sketch_constraint", "inspect_sketch"} <= names
    assert {"create_named_parameters", "get_named_parameters", "update_named_parameters"} <= names
    assert {"create_plate_parameters", "get_plate_parameters", "update_plate_parameters"} <= names
    assert {"inspect_shape", "measure_distance", "get_mass_properties"} <= names
    assert {"list_documents", "get_rpc_status", "execute_code_headless"} <= names
