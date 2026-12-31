import functools
import logging
import xmlrpc.client
from contextlib import asynccontextmanager
from typing import Annotated, Any, AsyncIterator, Callable, Dict, Literal

import anyio
from pydantic import Field, StrictFloat, StrictInt, StrictStr

try:
    # mcp 1.x
    from mcp.server.fastmcp import Context, FastMCP
except ImportError:
    # mcp 2.x moved mcp.server.fastmcp to mcp.server.mcpserver and renamed
    # FastMCP to MCPServer; the API surface used here is unchanged.
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent

from .freecad_client import FreeCADConnection
from .http_transport import (
    DEFAULT_LISTEN_HOST,
    DEFAULT_LISTEN_PORT,
    UnsafeListenConfigError,
    parse_listen_host,
    parse_listen_port,
    run_http,
    validate_listen_config,
)
from .operations import (
    create_document_operation,
    create_object_operation,
    create_spatial_comment_operation,
    delete_object_operation,
    delete_spatial_comment_operation,
    edit_object_operation,
    execute_code_async_operation,
    execute_code_headless_operation,
    execute_code_operation,
    get_current_selection_anchor_operation,
    get_object_operation,
    get_objects_operation,
    get_parts_list_operation,
    get_async_status_operation,
    get_task_status_operation,
    get_rpc_status_operation,
    get_view_operation,
    insert_part_from_library_operation,
    list_documents_operation,
    list_spatial_comments_operation,
    propose_spatial_comment_resolution_operation,
    reload_document_operation,
    run_fem_analysis_operation,
)
from .prompt_text import ASSET_CREATION_STRATEGY
from .responses import ErrorResponse, ToolResponse, json_response
from .server_state import ServerState
from .version import __version__


logging.basicConfig(
    level=logging.WARNING, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("FreeCADMCPserver")
logger.setLevel(logging.INFO)

ViewName = Literal[
    "Isometric", "Front", "Top", "Right", "Back", "Left", "Bottom", "Dimetric", "Trimetric"
]
PositiveTimeout = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
FemTimeout = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]

state = ServerState()

RESTRICTED_TOOLS = frozenset({
    "publish_eskd_draft", "verify_eskd_draft",
    "export_drawing_package", "verify_drawing_package", "publish_model_sheet", "verify_model_sheet",
    "start_beam_study", "inspect_beam_study", "cancel_beam_study",
    "start_static_study", "inspect_static_study", "cancel_static_study",
    "create_assembly", "inspect_assembly", "solve_assembly", "set_assembly_joint", "replace_assembly_component",
    "create_spatial_assembly", "drive_spatial_assembly",
    "search_components", "insert_component", "audit_component_links",
    "validate_geometry", "verify_requirements",
    "create_part_design_plate", "inspect_body", "create_cube_body", "set_edge_finish", "set_part_design_feature", "capture_geometry_reference", "resolve_geometry_reference", "reassign_geometry_reference",
    "create_plate_sketches", "create_sketch", "add_sketch_constraint", "inspect_sketch",
    "create_named_parameters", "get_named_parameters", "update_named_parameters",
    "create_plate_parameters", "get_plate_parameters", "update_plate_parameters",
    "open_document", "save_document_copy", "close_document", "import_step", "export_step", "export_stl",
    "execute_code", "execute_code_async", "execute_code_headless",
    "run_fem_analysis", "reload_document", "insert_part_from_library",
    "get_parts_list", "get_async_status",
    "create_spatial_comment", "list_spatial_comments",
    "propose_spatial_comment_resolution", "delete_spatial_comment",
    "get_current_selection_anchor",
})
_registered_tool_functions: dict[str, Callable[..., Any]] = {}
_tools_restricted = False


def configure_restricted_mode(enabled: bool) -> None:
    """Configure discovery before serving; tool wrappers also enforce admission."""
    global _tools_restricted
    state.restricted_mode = enabled
    if enabled == _tools_restricted:
        return
    for name in RESTRICTED_TOOLS:
        if enabled:
            mcp.remove_tool(name)
        else:
            mcp.tool(structured_output=False)(_registered_tool_functions[name])
    _tools_restricted = enabled


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncIterator[Dict[str, Any]]:
    try:
        logger.info("FreeCADMCP server starting up")
        # GUI RPC is optional for headless tools and tool discovery. Connect on
        # the first RPC-backed call instead of blocking MCP initialization.
        yield {}
    finally:
        if state.freecad_connection:
            logger.info("Disconnecting from FreeCAD on shutdown")
            state.freecad_connection.disconnect()
            state.freecad_connection = None
        logger.info("FreeCADMCP server shut down")


mcp = FastMCP(
    "mcp-freecad",
    instructions="FreeCAD integration through the Model Context Protocol",
    lifespan=server_lifespan,
)


# RunVar gives each event loop its own limiters (including repeated SDK sessions).
_control_limiter: anyio.lowlevel.RunVar[anyio.CapacityLimiter] = anyio.lowlevel.RunVar(
    "freecad_control_limiter"
)
_heavy_limiter: anyio.lowlevel.RunVar[anyio.CapacityLimiter] = anyio.lowlevel.RunVar(
    "freecad_heavy_limiter"
)
_CONTROL_TOOLS = {"get_rpc_status", "get_task_status", "get_async_status"}
_HEAVY_TOOLS = {"validate_geometry", "verify_requirements", "execute_code", "execute_code_headless", "run_fem_analysis"}


def _tool_limiter(name: str) -> anyio.CapacityLimiter | None:
    """Reserve status capacity independently of long-running work."""
    if name in _CONTROL_TOOLS:
        slot = _control_limiter
    elif name in _HEAVY_TOOLS:
        slot = _heavy_limiter
    else:
        return None
    try:
        return slot.get()
    except LookupError:
        limiter = anyio.CapacityLimiter(4)
        slot.set(limiter)
        return limiter


async def _run_headless_tool(
    call: Callable[[], ToolResponse | CallToolResult], limiter: anyio.CapacityLimiter | None,
) -> ToolResponse | CallToolResult:
    """Signal subprocess cancellation, then join the worker before returning."""
    from threading import Event
    from .headless import cancellation_event

    cancel = Event()
    done = anyio.Event()
    result: ToolResponse | CallToolResult = []

    async def worker() -> None:
        nonlocal result
        try:
            result = await anyio.to_thread.run_sync(call, limiter=limiter)
        finally:
            done.set()

    token = cancellation_event.set(cancel)
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(worker)
            try:
                await done.wait()
            finally:
                cancel.set()
    finally:
        cancellation_event.reset(token)
    return result


def tool(fn: Callable[..., ToolResponse | CallToolResult]) -> Callable[..., ToolResponse | CallToolResult]:
    """Register ``fn`` as a tool whose next reply carries a pending version warning.

    A failure returned as an ``ErrorResponse`` is sent with ``isError`` set.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> ToolResponse | CallToolResult:
        if state.restricted_mode and fn.__name__ in RESTRICTED_TOOLS:
            return CallToolResult(content=[TextContent(type="text", text=
                f"RESTRICTED_MODE: {fn.__name__} is disabled; no operation started.")], isError=True)
        response = fn(*args, **kwargs)
        is_error = isinstance(response, ErrorResponse)
        with state.lock:
            notice, state.version_notice = state.version_notice, None
        if isinstance(response, CallToolResult):
            if notice:
                response.content.insert(0, TextContent(type="text", text=f"Warning: {notice}"))
            return response
        if notice:
            response = [TextContent(type="text", text=f"Warning: {notice}"), *response]
        if is_error:
            return CallToolResult(content=list(response), isError=True)
        return response

    @functools.wraps(fn)
    async def async_wrapper(*args: Any, **kwargs: Any) -> ToolResponse | CallToolResult:
        # SDK 1.x invokes synchronous tools on its event loop. Explicitly
        # offload on both SDK versions so status and cancellation stay usable.
        call = functools.partial(wrapper, *args, **kwargs)
        limiter = _tool_limiter(fn.__name__)
        if fn.__name__ in ("execute_code_headless", "validate_geometry", "verify_requirements"):
            return await _run_headless_tool(call, limiter)
        return await anyio.to_thread.run_sync(call, limiter=limiter)

    _registered_tool_functions[fn.__name__] = async_wrapper
    mcp.tool(structured_output=False)(async_wrapper)
    return wrapper


def get_freecad_connection() -> FreeCADConnection:
    current = state
    with current.lock:
        cached = current.freecad_connection
        if cached is not None:
            cached.restricted_mode = current.restricted_mode
    # Only initial callers wait for admission. A cached client remains usable
    # while another caller refreshes its compatibility information.
    if not current.connection_lock.acquire(blocking=cached is None):
        assert cached is not None
        return cached
    try:
        return _check_freecad_connection(current)
    finally:
        current.connection_lock.release()


def _check_freecad_connection(current: ServerState) -> FreeCADConnection:
    """Check the connection without holding the reply/state lock during I/O."""
    with current.lock:
        connection = current.freecad_connection
        host, token = current.rpc_host, current.auth_token
    if connection is None:
        connection = FreeCADConnection(host=host, port=current.rpc_port, token=token)
        connection.restricted_mode = current.restricted_mode
        try:
            # ping() raises, rather than returning False, when nothing listens.
            reachable = connection.ping()
        except Exception as e:
            connection.disconnect()
            if isinstance(e, xmlrpc.client.ProtocolError) and e.errcode == 401:
                raise Exception(
                    "FreeCAD rejected the connection: the addon requires an auth "
                    "token, and none or a different one was given. Pass the token "
                    "set with 'Set Auth Token' in FreeCAD through the "
                    "FREECAD_MCP_TOKEN environment variable or --auth-token."
                ) from e
            raise Exception(
                f"Failed to connect to FreeCAD ({e}). Make sure the FreeCAD addon is running."
            ) from e
        if not reachable:
            logger.error("Failed to ping FreeCAD")
            connection.disconnect()
            raise Exception(
                "Failed to connect to FreeCAD. Make sure the FreeCAD addon is running."
            )
    notice = connection.check_addon_version()
    with current.lock:
        current.freecad_connection = connection
        if notice != current.last_version_notice:
            current.version_notice = notice
            current.last_version_notice = notice
            if notice:
                logger.warning(notice)
    return connection


@tool
def create_document(ctx: Context, name: str) -> list[TextContent]:
    """Create a new document in FreeCAD.

    Args:
        name: The name of the document to create.

    Returns:
        A message indicating the success or failure of the document creation.

    Examples:
        If you want to create a document named "MyDocument", you can use the following data.
        ```json
        {
            "name": "MyDocument"
        }
        ```
    """
    return create_document_operation(get_freecad_connection(), name)


@tool
def create_object(
    ctx: Context,
    doc_name: str,
    obj_type: str,
    obj_name: str,
    analysis_name: str | None = None,
    obj_properties: dict[str, Any] | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create a new object in FreeCAD.

    ``obj_type`` must name a type registered in FreeCAD's C++ type system, such
    as "Part::", "PartDesign::" or "Fem::" types. A number of FreeCAD features
    are implemented in Python rather than C++ and so are not registered types;
    of those, these are supported here through dedicated factories. They accept
    the properties listed beside them (required for Draft factories):

        Part::Tube        InnerRadius, OuterRadius, Height (optional; defaults 2, 5, 10 mm)
        Draft::Circle     Radius
        Draft::Rectangle  Length, Height
        Draft::Polygon    FacesNumber, Radius
        Draft::Wire       Points (list of {x, y, z}), optional Closed

    Any other Python-implemented type (Draft::Point, Draft::Ellipse, ...) must
    be built with ``execute_code`` instead.

    Note that the Draft factories name objects themselves, so for those the
    returned object_name will differ from the requested obj_name, which is
    applied to the object's Label instead. Always use the returned name in
    later get_object/edit_object calls.

    Args:
        doc_name: The name of the document to create the object in.
        obj_type: The type of the object to create (e.g. 'Part::Box', 'Part::Cylinder', 'Part::Cut', 'PartDesign::Body', etc.).
        obj_name: The name of the object to create.
        obj_properties: The properties of the object to create.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the object creation and a screenshot of the object.

    Examples:
        If you want to create a cylinder with a height of 30 and a radius of 10, you can use the following data.
        ```json
        {
            "doc_name": "MyCylinder",
            "obj_name": "Cylinder",
            "obj_type": "Part::Cylinder",
            "obj_properties": {
                "Height": 30,
                "Radius": 10,
                "Placement": {
                    "Base": {
                        "x": 10,
                        "y": 10,
                        "z": 0
                    },
                    "Rotation": {
                        "Axis": {
                            "x": 0,
                            "y": 0,
                            "z": 1
                        },
                        "Angle": 45
                    }
                },
                "ViewObject": {
                    "ShapeColor": [0.5, 0.5, 0.5, 1.0]
                }
            }
        }
        ```

        If you want to cut one solid out of another, create both solids first,
        then reference them by name as 'Base' and 'Tool'.
        ```json
        {
            "doc_name": "MyPart",
            "obj_name": "Cut",
            "obj_type": "Part::Cut",
            "obj_properties": {
                "Base": "Box",
                "Tool": "Cylinder"
            }
        }
        ```

        If you want to create a pipe with an outer diameter of 250, a 10 wall
        and a length of 500, you can use the following data.
        ```json
        {
            "doc_name": "MyPipe",
            "obj_name": "Pipe",
            "obj_type": "Part::Tube",
            "obj_properties": {
                "OuterRadius": 125,
                "InnerRadius": 115,
                "Height": 500
            }
        }
        ```

        If you want to create a FEM analysis, you can use the following data.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemAnalysis",
            "obj_type": "Fem::AnalysisPython"
        }
        ```

        If you want to create a FEM constraint, you can use the following data.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemConstraint",
            "obj_type": "Fem::ConstraintFixed",
            "analysis_name": "FemAnalysis",
            "obj_properties": {
                "References": [
                    {
                        "object_name": "MyObject",
                        "face": "Face1"
                    }
                ]
            }
        }
        ```

        If you want to create a FEM mechanical material, you can use the following data.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemMechanicalMaterial",
            "obj_type": "Fem::MaterialCommon",
            "analysis_name": "FemAnalysis",
            "obj_properties": {
                "Material": {
                    "Name": "MyMaterial",
                    "Density": "7900 kg/m^3",
                    "YoungsModulus": "210 GPa",
                    "PoissonRatio": "0.3"
                }
            }
        }
        ```

        If you want to create a FEM mesh, you can use the following data.
        The `Shape` property is required (legacy `Part` is also accepted).
        On FreeCAD 1.x the size limits are `CharacteristicLengthMax/Min`;
        the legacy `ElementSizeMax/Min` keys are also accepted.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemMesh",
            "obj_type": "Fem::FemMeshGmsh",
            "analysis_name": "FemAnalysis",
            "obj_properties": {
                "Shape": "MyObject",
                "CharacteristicLengthMax": 10,
                "CharacteristicLengthMin": 0.1
            }
        }
        ```
    """
    return create_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_type,
        obj_name,
        analysis_name,
        obj_properties,
        include_screenshot,
        view_name,
    )


@tool
def edit_object(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    obj_properties: dict[str, Any],
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Edit an object in FreeCAD.
    This tool is used when the `create_object` tool cannot handle the object creation.

    Args:
        doc_name: The name of the document to edit the object in.
        obj_name: The name of the object to edit.
        obj_properties: The properties of the object to edit.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the object editing and a screenshot of the object.
    """
    return edit_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        obj_properties,
        include_screenshot,
        view_name,
    )


@tool
def delete_object(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Delete an object in FreeCAD.

    Args:
        doc_name: The name of the document to delete the object from.
        obj_name: The name of the object to delete.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the object deletion and a screenshot of the object.
    """
    return delete_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        include_screenshot,
        view_name,
    )


@tool
def execute_code_async(ctx: Context, code: str) -> list[TextContent]:
    """Execute Python code in FreeCAD without waiting for completion.

    Use this ONLY for long-running background computations that do NOT touch the
    FreeCAD GUI or mutate the FreeCAD document tree directly.

    This tool runs the submitted code in a background thread and returns
    immediately. Because it does not run on FreeCAD's main GUI thread, the code
    must NOT directly call FreeCADGui APIs, manipulate the active view or
    selection, create or edit document objects, change object properties, call
    doc.recompute(), or save documents. FreeCAD documents and the Coin3D
    scenegraph are not thread-safe: writing to them from this thread races the
    GUI thread and can wedge FreeCAD's event loop, after which the RPC server
    stops responding entirely and FreeCAD must be restarted.

    Every document or view write must instead be handed to the GUI thread through
    the injected commit() helper:

        commit(fn, timeout=120) -> fn's return value

    Scripts share a live namespace. Saved functions can use commit() in later
    async calls; calling it from execute_code or a GUI callback raises immediately.
    Only one shared-namespace script is admitted at a time. Overlapping scripts
    return SCRIPT_BUSY without starting; status and document tools remain usable.

    commit() queues fn on the GUI thread, waits for it, and raises RuntimeError if
    dispatch fails or times out. Example:

        fused = base.fuse(addition).removeSplitter()   # slow, safe in background

        def apply():                                   # runs on the GUI thread
            obj.Shape = fused
            doc.recompute()

        commit(apply)

    For code that is not dominated by heavy geometry computation, use execute_code
    instead. execute_code runs entirely on the FreeCAD GUI thread and is the safe
    default for normal FreeCAD automation.

    Use execute_code_async only when the heavy part is long-running OCCT geometry
    (e.g. fuse/cut/loft on already-fetched shapes) or other CPU-bound computation
    that would exceed execute_code's 90 s GUI-thread budget.

    Typical usage pattern:
    1. Fetch shapes into module-level variables first (via execute_code).
    2. Run the heavy computation via execute_code_async.
    3. Apply the result inside commit(), or store it in a module-level Python
       variable (not in the FreeCAD document) for a later execute_code call.

    Performance note: boolean operations against shapes with many faces (e.g. a
    ribbed lid) are expensive. Fuse the additions together first, then apply a
    single boolean against the heavy shape, and avoid doc.recompute() unless the
    dependency graph really needs it.

    Args:
        code: Background-safe Python code to execute. Use commit(fn) for all
            document and view writes.

    Returns:
        A message with the job_id of the started background execution.
    """
    return execute_code_async_operation(get_freecad_connection(), code)


@tool
def execute_code_headless(ctx: Context, code: str, timeout: PositiveTimeout = 600) -> list[TextContent]:
    """Run a FreeCAD Python script in a separate headless `freecadcmd` process.

    Use this for OCCT work that can crash or block FreeCAD: helical threads
    (makeHelix + makePipeShell), lofts and sweeps, booleans with many or
    B-spline tools, long parametric rebuilds. A native OpenCascade crash
    here only kills the helper process; the GUI and its open documents
    survive, and the tool reports the crash signal and the script's output.

    The script runs on the MCP server machine, independently of --host, in a
    fresh process without GUI: import FreeCAD/Part
    yourself, open documents from disk (FreeCAD.openDocument(path)), save
    results with doc.save()/saveAs() or Shape.exportBrep(). Nothing from the
    execute_code namespace is available. Print progress to stdout; it is
    returned when the process ends. Preserve GUI edits before starting and
    prefer a separate output file. If the script updates an open file, use
    reload_document(doc_name) only when the GUI copy has no unsaved edits.

    Args:
        code: Complete Python script for freecadcmd.
        timeout: Positive finite seconds to wait before killing the process
            (default 600). Partial output is preserved on timeout.

    Returns:
        Exit status, crash/timeout diagnosis and the script's printed output.
    """
    return execute_code_headless_operation(state.freecadcmd, code, timeout)


@tool
def get_task_status(ctx: Context, task_id: str | None = None) -> list[TextContent]:
    """Poll a timed-out GUI operation without waiting for the GUI thread.

    Omit task_id to list pending work and the last 20 completed operations.
    A timed_out_running task can still mutate the document. Wait for its final
    result before retrying. History is in-memory and resets when FreeCAD exits;
    large result previews are capped at 65,536 serialized characters and marked
    result_truncated.
    """
    return get_task_status_operation(get_freecad_connection(), task_id)


@tool
def get_async_status(ctx: Context, job_id: str = "") -> list[TextContent]:
    """Report the state of background jobs started by execute_code_async.

    Does not use the FreeCAD GUI thread, so it answers even while a job runs.

    Args:
        job_id: The id returned by execute_code_async. Empty lists all running
            jobs and up to 20 recently completed jobs.

    Returns:
        For one job: its state (running/done/failed), the error and traceback
        when it failed. History is held in memory until FreeCAD exits.
    """
    return get_async_status_operation(get_freecad_connection(), job_id)


@tool
def execute_code(
    ctx: Context,
    code: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
    timeout: PositiveTimeout | None = None,
    rollback: bool = False,
) -> list[TextContent | ImageContent]:
    """Execute arbitrary Python code in FreeCAD.

    Args:
        code: The Python code to execute.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when the code does not change the model's
            appearance, e.g. analytical or computational scripts whose result is
            printed output, or intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.
        timeout: Positive finite seconds for each of the queue and GUI execution
            budgets, overriding the 90 s default for this call (capped at 1800).
            Raise it for slow work that must
            run on the GUI thread, such as importing or exporting a large STEP
            assembly. Without it the call reports a timeout while the task keeps
            running; poll get_task_status using the returned task_id for the late result. Prefer
            execute_code_async for heavy pure-geometry work that touches neither
            the document nor the GUI.
        rollback: Run the code as one transaction in every open document
            (default False). On failure, attempt to restore undo-recorded
            changes. Manipulating transactions or undo history returns
            cleanup_incomplete; inspect before retrying. Variables, files,
            view settings and closed documents are not restored. Existing
            pending document transactions must be finished first.

    Returns:
        A message indicating the success or failure of the code execution, the output of the code execution, and a screenshot of the object.
    """
    return execute_code_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        code,
        include_screenshot,
        view_name,
        timeout,
        rollback,
    )


@tool
def get_view(
    ctx: Context,
    view_name: ViewName,
    width: int | None = None,
    height: int | None = None,
    focus_object: str | None = None,
) -> list[ImageContent | TextContent]:
    """Get a screenshot of the active view.

    Args:
        view_name: The name of the view to get the screenshot of.
        The following views are available:
        - "Isometric"
        - "Front"
        - "Top"
        - "Right"
        - "Back"
        - "Left"
        - "Bottom"
        - "Dimetric"
        - "Trimetric"
        width: Requested width in pixels. With both dimensions omitted, the
            viewport is scaled to a maximum edge of 1024 pixels. If only one
            dimension is omitted, that dimension uses the viewport size.
        height: Requested height in pixels, following the same sizing rules.
        focus_object: The name of the object to focus on. If not specified, fits all objects in the view.

    Returns:
        A screenshot of the active view.
    """
    return get_view_operation(get_freecad_connection(), view_name, width, height, focus_object)


@tool
def insert_part_from_library(
    ctx: Context,
    relative_path: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Insert a part from the parts library addon.

    Args:
        relative_path: The relative path of the part to insert.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the part insertion and a screenshot of the object.
    """
    return insert_part_from_library_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        relative_path,
        include_screenshot,
        view_name,
    )


@tool
def get_objects(
    ctx: Context,
    doc_name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Get all objects in a document.
    You can use this tool to get the objects in a document to see what you can check or edit.

    Args:
        doc_name: The name of the document to get the objects from.
        include_screenshot: Whether to return a screenshot of the document (default True).
            Set to False to save tokens when only the object data is needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        A list of objects in the document and a screenshot of the document.
    """
    return get_objects_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        include_screenshot,
        view_name,
    )


def _drawing(action: str, doc_name: str, revision: str, directory: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().drawing_package(
            action, dict(doc_name=doc_name, revision=revision, directory=directory, **options))
    except Exception as exc:
        result = dict(success=False, code="DRAWING_RPC_FAILED", mutation_outcome="partial_or_unknown",
                      error=f"{exc}. Check listener and output before retrying.")
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def publish_eskd_draft(
    ctx: Context, source: str, profile: Literal["P3", "A3"], revision: str,
    directory: str, issue_id: str, metadata: dict[str, Any],
) -> CallToolResult:
    """Create a training draft from a closed U1 plate or axial A3 assembly.

    Use project paths and the exact brief from docs/eskd.md. Expert review remains
    mandatory. Success means draft creation, never engineering approval.
    """
    return _drawing("eskd_publish", "", revision, directory, source=source,
                    profile=profile, issue_id=issue_id, metadata=metadata)


@tool
def verify_eskd_draft(
    ctx: Context, source: str, profile: Literal["P3", "A3"], revision: str,
    directory: str, issue_id: str, metadata: dict[str, Any],
) -> CallToolResult:
    """Recheck a training draft against the original closed source and metadata.

    Use project paths and the exact brief from docs/eskd.md. Expert review remains
    mandatory. Success means machine checks passed, never engineering approval.
    """
    return _drawing("eskd_verify", "", revision, directory, source=source,
                    profile=profile, issue_id=issue_id, metadata=metadata)


@tool
def publish_model_sheet(
    ctx: Context,
    source: str,
    profile: Literal["P3", "P5", "P6", "A3"],
    revision: str,
    directory: str,
    issue_id: str,
    paper: Literal["A4", "A3"] = "A4",
    main_view: Literal["Auto", "Front", "Top", "Right"] = "Auto",
    scale: StrictFloat | None = None,
    previous: str | None = None,
    confirm: dict[str, Any] | None = None,
) -> CallToolResult:
    """Issue a TechDraw FCStd, PDF and SVG from a closed saved source under project roots.

    Use a unique issue_id in an existing output directory. Set previous to the last
    package path to refresh dimensions and retain orientation. On LOST_REFERENCE
    review the candidate and pass it as confirm only after explicit approval.
    Recover lost responses with verify_model_sheet before retrying.
    """
    return _drawing(
        "sheet_export",
        "",
        revision,
        directory,
        source=source,
        profile=profile,
        issue_id=issue_id,
        paper=paper,
        main_view=main_view,
        scale=scale,
        previous=previous,
        confirm=confirm,
    )


@tool
def verify_model_sheet(
    ctx: Context,
    source: str,
    profile: Literal["P3", "P5", "P6", "A3"],
    revision: str,
    directory: str,
    issue_id: str,
) -> CallToolResult:
    """Reopen a closed source and its sheet. Check hashes, measured values and projection settings.

    Supply the same parent directory and issue_id as at publication.
    """
    return _drawing(
        "sheet_verify",
        "",
        revision,
        directory,
        source=source,
        profile=profile,
        issue_id=issue_id,
    )


@tool
def export_drawing_package(ctx: Context, doc_name: str, revision: Literal["P1", "P2", "A1"],
                           directory: str) -> CallToolResult:
    """Publish a TechDraw snapshot, PDF and profile DXF (plate) or numbered BOM (assembly).
    Requires the matching FC plate or shaft model. Supply an existing absolute project directory.
    Returns a new subdirectory and hashes. Re-export after changes. Never edit the original model.
    """
    return _drawing("export", doc_name, revision, directory)


@tool
def verify_drawing_package(ctx: Context, doc_name: str, revision: Literal["P1", "P2", "A1"],
                           directory: str) -> CallToolResult:
    """Compare an exported directory with the current source model, attachment and manifest hashes.
    Detects stale revisions and changed files. Does not authenticate the manifest or assess PDF layout.
    """
    return _drawing("verify", doc_name, revision, directory)


def _beam(action: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().beam_study(action, options)
    except Exception as exc:
        result = dict(success=False, code="BEAM_RPC_FAILED", mutation_outcome="partial_or_unknown",
                      error=f"{exc}. Check listener and output directory before retrying.")
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def start_static_study(
    ctx: Context, run_id: StrictStr, doc_name: StrictStr, obj_name: StrictStr,
    output_dir: StrictStr, spec: dict[str, Any], timeout_s: StrictInt = 120,
) -> CallToolResult:
    """Solve a single top-level solid on three C3D10 meshes in a project root.

    Supply a fresh run_id (1..64 letters, digits, hyphens or underscores). Example spec:
    {"analysis":"linear_static","revision":"R1","material":{"young_mpa":200000,"poisson":0.3},
    "support":"clamp","fixed_face":"X_MIN","loaded_face":"X_MAX","load":"-10 N Z",
    "sizes_mm":[6,4,3]}. Choose clamp or axial, X/Y/Z opposite planar ends and
    optionally control_mm (a loaded vertex). Poll inspect_static_study with the
    same ID and current spec even after a lost response. No document edits.
    """
    return _beam("static_start", run_id=run_id, doc_name=doc_name, obj_name=obj_name,
                 output_dir=output_dir, spec=spec, timeout_s=timeout_s)


@tool
def inspect_static_study(ctx: Context, run_id: StrictStr, spec: dict[str, Any]) -> CallToolResult:
    """Poll the latest static run with the current spec. Reject stale geometry or inputs.

    Completed levels contain displacements in mm, reactions in N, stress in MPa,
    deck and field paths. Check suitability and reasons before comparing results.
    """
    return _beam("static_inspect", run_id=run_id, spec=spec)


@tool
def cancel_static_study(ctx: Context, run_id: StrictStr) -> CallToolResult:
    """Cancel the active static solve and poll until terminal if still cancelling."""
    return _beam("static_cancel", run_id=run_id)


@tool
def start_beam_study(ctx: Context, doc_name: str, obj_name: str, output_dir: str, load: StrictStr,
                     young_mpa: StrictFloat | None = None, poisson: StrictFloat | None = None,
                     fixed_face: StrictStr | None = None, refinement: StrictInt | None = None) -> CallToolResult:
    """Start a linear CalculiX benchmark on a top-level Part::Box at identity placement.
    Supply material (200000 MPa, 0.3 for B1), X_MIN clamp, load like '10 N' distributed
    along -Z at X_MAX, refinement n=1..6 (20n x n x n C3D8I) and an existing directory
    under project roots. One current run per listener. Poll inspect_beam_study with run_id.
    """
    return _beam("start", doc_name=doc_name, obj_name=obj_name, output_dir=output_dir, load=load,
                 young_mpa=young_mpa, poisson=poisson, fixed_face=fixed_face, refinement=refinement)


@tool
def inspect_beam_study(ctx: Context, run_id: str) -> CallToolResult:
    """Poll a run. Only completed, current results include mean tip Z (mm) and support reaction Z (N)."""
    return _beam("inspect", run_id=run_id)


@tool
def cancel_beam_study(ctx: Context, run_id: str) -> CallToolResult:
    """Stop an active benchmark. INTERRUPTED confirms cancellation. Poll if still cancelling."""
    return _beam("cancel", run_id=run_id)


def _assembly(operation: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().assembly_operation(operation, options)
    except Exception as exc:
        result = dict(success=False, code="ASSEMBLY_RPC_FAILED", mutation_outcome="partial_or_unknown",
                      error=f"{exc}. Check task and document state before retrying.")
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def create_spatial_assembly(ctx: Context, doc_name: str, nodes: list[dict[str, Any]],
                            catalog_dir: str | None = None) -> CallToolResult:
    """Build a rooted tree in an empty document. Nodes specify name, parent, joint
    (Fixed, Revolute or Slider), local position_mm, rotation [x,y,z,deg] and
    either a module label or a part (catalog pin or embedded plate/round).
    List parents before children. See docs/spatial-assembly.md.
    """
    return _assembly("spatial_create", doc_name=doc_name, nodes=nodes, catalog_dir=catalog_dir)


@tool
def drive_spatial_assembly(ctx: Context, doc_name: str, drives: list[dict[str, Any]],
                           position_mm: list[StrictFloat] | None = None,
                           rotation: list[StrictFloat] | None = None) -> CallToolResult:
    """Set absolute root pose and/or local joint values in one transaction.
    Each drive needs id, joint (node name) and rotation_deg or translation_mm.
    Pass [] for a rigid move. Conflicting drives and penetrations are rejected.
    """
    return _assembly("spatial_drive", doc_name=doc_name, drives=drives,
                     position_mm=position_mm, rotation=rotation)


@tool
def create_assembly(ctx: Context, doc_name: str, shaft: str, offsets_mm: dict[str, StrictFloat]) -> CallToolResult:
    """Group FC-08 solids into a native Assembly. Ground the shaft at the origin along +Z.
    Map every other internal object name to its axial offset from the shaft base in mm.
    Each ring gets one revolute joint. Check interference_free separately from operation success.
    """
    return _assembly("create", doc_name=doc_name, shaft=shaft, offsets_mm=offsets_mm)


@tool
def inspect_assembly(ctx: Context, doc_name: str) -> CallToolResult:
    """Read instances, joints, degrees of freedom, world-space pairs and the flat BOM.
    Spatial assemblies add bom_tree. Native shaft assemblies add bom_csv.
    Read-only: solver.return_code is null. Check interference_free.
    """
    return _assembly("inspect", doc_name=doc_name)


@tool
def solve_assembly(ctx: Context, doc_name: str) -> CallToolResult:
    """Solve native shaft joints or the stored spatial tree and recompute all solid pairs. May move components."""
    return _assembly("solve", doc_name=doc_name)


@tool
def set_assembly_joint(ctx: Context, doc_name: str, component: str, enabled: bool,
                       offset_mm: StrictFloat | None = None, radial_mm: StrictFloat = 0) -> CallToolResult:
    """Edit a ring's revolute mate by internal component name. Default offset keeps its axial datum.
    When disabled, position the ring at radial_mm along local X. Re-enable with zero radial offset.
    """
    return _assembly("joint", doc_name=doc_name, component=component, enabled=enabled,
                     offset_mm=offset_mm, radial_mm=radial_mm)


@tool
def replace_assembly_component(ctx: Context, doc_name: str, component: str, catalog_dir: str,
                               sku: str, revision: str, sha256: str) -> CallToolResult:
    """Replace a compatible catalog instance. Use the node name for a spatial tree. Preserve ID and mates."""
    return _assembly("replace", doc_name=doc_name, component=component, catalog_dir=catalog_dir,
                     sku=sku, revision=revision, sha256=sha256)


def _catalog(operation: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().component_catalog(operation, options)
    except Exception as exc:
        result = dict(success=False, code="CATALOG_RPC_FAILED", mutation_outcome="partial_or_unknown",
                      error=f"{exc}. Check task and document state before retrying.")
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def search_components(ctx: Context, catalog_dir: str | None = None, sku: str | None = None,
                      revision: str | None = None, family: str | None = None,
                      kind: str | None = None, size: StrictFloat | None = None,
                      unit: str | None = None) -> CallToolResult:
    """Find exact matches in a local catalog without selecting a revision.
    FC-20 adds kind, nominal size (fastener diameter, bearing bore or profile width)
    and unit (mm). Supply an absolute catalog directory. See docs/catalog.md.
    Omit catalog_dir for the legacy parts_library index (unknown fields are null, use insert_part_from_library).
    """
    filters = {k: v for k, v in (("kind", kind), ("size", size), ("unit", unit)) if v is not None}
    return _catalog("search_filtered" if filters else "search", catalog_dir=catalog_dir,
                    sku=sku, revision=revision, family=family, **filters)


@tool
def insert_component(ctx: Context, doc_name: str, catalog_dir: str, sku: str, revision: str,
                     sha256: str, position_mm: list[StrictFloat] | None = None) -> CallToolResult:
    """Insert a pinned catalog solid from search_components at [x,y,z] mm (default origin).
    Returns a stable instance ID and object_name for independent Placement edits via edit_object.
    """
    return _catalog("insert", doc_name=doc_name, catalog_dir=catalog_dir, sku=sku, revision=revision,
                    sha256=sha256, position_mm=[0, 0, 0] if position_mm is None else position_mm)


@tool
def audit_component_links(ctx: Context, doc_name: str, catalog_dir: str) -> CallToolResult:
    """Resolve each pinned instance against a local or relocated manifest. Never upgrade or edit the document."""
    return _catalog("audit", doc_name=doc_name, catalog_dir=catalog_dir)


def _design(operation: str, doc_name: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().part_design(operation, doc_name, options)
    except Exception as exc:
        result = {"success": False, "code": "PART_DESIGN_RPC_FAILED", "mutation_outcome": "partial_or_unknown",
                  "error": f"{exc}. Check task and document state before retrying."}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def verify_requirements(ctx: Context, path: str, requirements: list[dict[str, Any]],
                        timeout: PositiveTimeout = 60) -> CallToolResult:
    """Measure an absolute local project FCStd or STEP copy in a new FreeCADCmd process.

    Trusted only. Rows require id, object ($model or FCStd Body name), frame (world),
    quantity, unit, expected, tolerance and required. See docs/requirements.md for
    selectors, relative tolerances and history probes. Only accepted passes.
    """
    from .requirements import verify
    from .validation import checked_path
    try:
        if state.rpc_host not in ("localhost", "127.0.0.1", "::1"):
            raise PermissionError("Verification requires a local FreeCAD connection.")
        status = get_freecad_connection().get_rpc_status()
        source = checked_path(path, status["access_policy"])
        result = verify(source, requirements, state.freecadcmd, timeout)
    except Exception as exc:
        result = {"success": False, "status": "incomplete", "checks": [], "warnings": [],
                  "code": "VERIFICATION_FAILED", "error": str(exc)}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result["success"])


@tool
def validate_geometry(ctx: Context, path: str, spec: dict[str, StrictFloat],
                      timeout: PositiveTimeout = 60) -> CallToolResult:
    """Check a released FC-06 plate in a new FreeCADCmd process. Trusted local projects only.

    Provide an absolute FCStd or STEP path and all five numeric lengths L,W,T,D,E in mm.
    FCStd additionally requires its original parametric tree, solver and rebuild checks.
    Only status accepted passes. A rejected or incomplete check returns an error.
    """
    from .validation import checked_path, validate
    try:
        if state.rpc_host not in ("localhost", "127.0.0.1", "::1"):
            raise PermissionError("Validation requires a local FreeCAD connection.")
        status = get_freecad_connection().get_rpc_status()
        path_obj = checked_path(path, status["access_policy"])
        result = validate(path_obj, spec, state.freecadcmd, timeout)
    except Exception as exc:
        result = {"success": False, "status": "incomplete", "checks": [],
                  "code": "VALIDATION_FAILED", "error": str(exc)}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result["success"])


@tool
def create_part_design_plate(ctx: Context, doc_name: str,
                             values: dict[str, StrictStr | StrictFloat] | None = None) -> CallToolResult:
    """Create one editable XY plate in an empty document. Default L,W,T,D,E are 100,60,5,6,10 mm.
    Returns the Body tree, Tip, hole checks and properties. Edit with update_plate_parameters.
    """
    return _design("plate", doc_name, values=values or {})


@tool
def capture_geometry_reference(
    ctx: Context, doc_name: str, obj_name: str, reference: str, subelement: str
) -> CallToolResult:
    """Save a named, object-local selection on a Body or Part::Feature (Face1, Edge1 or Vertex1)."""
    return _design(
        "capture", doc_name, obj_name=obj_name, reference=reference, subelement=subelement
    )


@tool
def resolve_geometry_reference(
    ctx: Context, doc_name: str, obj_name: str, reference: str
) -> CallToolResult:
    """Read found/ambiguous/lost status, local and world candidates, choice tokens and history."""
    return _design("resolve", doc_name, obj_name=obj_name, reference=reference)


@tool
def reassign_geometry_reference(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    reference: str,
    choice: str,
    confirm: Annotated[bool, Field(strict=True)] = False,
) -> CallToolResult:
    """Replace a selection only after explicit confirmation of a fresh candidate choice token."""
    return _design(
        "reassign", doc_name, obj_name=obj_name, reference=reference, choice=choice, confirm=confirm
    )


@tool
def set_part_design_feature(
    ctx: Context,
    doc_name: str,
    name: str,
    kind: Literal[
        "Pad",
        "Pocket",
        "Revolution",
        "Groove",
        "Hole",
        "Mirror",
        "PolarPattern",
        "LinearPattern",
        "Chamfer",
        "Fillet",
        "Thickness",
        "Loft",
        "Sweep",
    ],
    body: str = "Body",
    profile: str | None = None,
    section: str | None = None,
    path: str | None = None,
    size_mm: StrictFloat | None = None,
    source: str | None = None,
    axis: Literal["X", "Y", "Z"] | None = None,
    plane: Literal["XY", "XZ", "YZ"] | None = None,
    count: StrictInt | None = None,
    pitch_mm: StrictFloat | None = None,
    index: StrictInt | None = None,
    reference: str | None = None,
    resize: Annotated[bool, Field(strict=True)] = False,
) -> CallToolResult:
    """Append a native feature or explicitly resize by internal name. Use free sketch names.
    Pad takes profile and size_mm. Pocket takes profile and optional depth (default through).
    Revolution/Groove take profile and body axis. Hole takes profile and diameter size_mm.
    Mirror uses source and plane. Patterns use source, axis, total count and for LinearPattern pitch_mm.
    Supply a named geometry reference instead of index to guard edge or face selection.
    Chamfer/Fillet take one-based Tip edge index and size_mm. Thickness takes face index and inward size_mm.
    Loft takes profile and section. Sweep takes profile and path. Resize takes only size_mm alongside identifiers.
    """
    fields = dict(
        profile=profile,
        section=section,
        path=path,
        size_mm=size_mm,
        source=source,
        axis=axis,
        plane=plane,
        count=count,
        pitch_mm=pitch_mm,
        index=index,
        reference=reference,
    )
    return _design(
        "feature",
        doc_name,
        name=name,
        kind=kind,
        body=body,
        resize=resize,
        **{key: value for key, value in fields.items() if value is not None},
    )


@tool
def inspect_body(ctx: Context, doc_name: str, body: str = "Body") -> CallToolResult:
    """Read the ordered Part Design features, Tip, volume and centroid. Validate managed plate holes."""
    return _design("inspect", doc_name, body=body)


@tool
def create_cube_body(ctx: Context, doc_name: str, side_mm: StrictFloat = 20) -> CallToolResult:
    """Create an independent Part Design body with one additive box. Return its actual name."""
    return _design("box", doc_name, side_mm=side_mm)


@tool
def set_edge_finish(ctx: Context, doc_name: str, body: str, kind: Literal["Chamfer", "Fillet"],
                    size_mm: StrictFloat, edge_index: StrictInt = 1) -> CallToolResult:
    """Add or resize a single additive-box edge finish. Use a one-based edge index.
    Size is the equal-distance chamfer setback or fillet radius in mm.
    """
    return _design("finish", doc_name, body=body, kind=kind, size_mm=size_mm, edge_index=edge_index)


def _sketch(operation: str, doc_name: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().sketch_operation(operation, doc_name, options)
    except Exception as exc:
        result = {"success": False, "code": "SKETCH_RPC_FAILED", "mutation_outcome": "partial_or_unknown",
                  "error": f"{exc}. Check task and document state before retrying."}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def create_plate_sketches(ctx: Context, doc_name: str,
                          plane: Literal["XY", "XZ", "YZ"] = "XY") -> CallToolResult:
    """Create fully constrained BaseSketch and HoleSketch linked to existing plate parameters."""
    return _sketch("plate", doc_name, plane=plane)


@tool
def create_sketch(ctx: Context, doc_name: str, name: str,
                  plane: Literal["XY", "XZ", "YZ"] = "XY",
                  lines: list[list[StrictFloat]] | None = None,
                  circles: list[list[StrictFloat]] | None = None,
                  construction: list[StrictInt] | None = None,
                  arcs: list[list[StrictFloat]] | None = None,
                  ellipses: list[list[StrictFloat]] | None = None,
                  bsplines: list[list[list[StrictFloat]]] | None = None,
                  offset_mm: list[StrictFloat] | None = None,
                  require_closed: Annotated[bool, Field(strict=True)] = False) -> CallToolResult:
    """Create local geometry in mm, in this zero-based order: lines [x1,y1,x2,y2],
    circles [x,y,r], arcs [x,y,r,start_deg,positive_sweep_deg], ellipses
    [x,y,major_radius,minor_radius,angle_deg], cubic B-splines with 4-64 [x,y] poles each.
    Construction lists excluded indices. offset_mm is a world XYZ translation.
    Set require_closed to roll back an invalid profile.
    """
    extra = {key: value for key, value in (("arcs", arcs), ("ellipses", ellipses),
             ("bsplines", bsplines), ("offset_mm", offset_mm)) if value is not None}
    if require_closed:
        extra["require_closed"] = True
    return _sketch("create", doc_name, name=name, plane=plane, lines=lines or [],
                   circles=circles or [], construction=construction or [], **extra)


@tool
def add_sketch_constraint(ctx: Context, doc_name: str, name: str,
                          kind: Literal["Coincident", "Horizontal", "Vertical", "Equal",
                                        "DistanceX", "DistanceY", "Diameter", "Radius"],
                          first: StrictInt, second: StrictInt | None = None,
                          first_pos: StrictInt | None = None, second_pos: StrictInt | None = None,
                          value_mm: StrictFloat | None = None,
                          parameter: StrictStr | None = None) -> CallToolResult:
    """Add one constraint and roll back solver failures. Geometry indices start at zero.
    Positions 1/2 mean line or arc ends, 3 circle or arc center. Origin is second=-1, second_pos=1.
    Give parameter instead of value_mm to bind a named length. Radius supports arcs and circles.
    DistanceX/Y without first_pos dimension a line, otherwise a point from the origin.
    """
    return _sketch("constrain", doc_name, name=name, kind=kind, first=first, second=second,
                   first_pos=first_pos, second_pos=second_pos, value_mm=value_mm,
                   **({"parameter": parameter} if parameter is not None else {}))


@tool
def inspect_sketch(ctx: Context, doc_name: str, name: str,
                   require_closed: Annotated[bool, Field(strict=True)] = True) -> CallToolResult:
    """Report local and world geometry, solver state, constraint IDs, contours, area and errors.
    Solver conflict numbers start at one. Use require_closed=false for unfinished profiles.
    """
    return _sketch("inspect", doc_name, name=name, require_closed=require_closed)


def _named(operation: str, doc_name: str, values: dict[str, Any]) -> CallToolResult:
    try:
        result = get_freecad_connection().named_parameters(operation, doc_name, values)
    except Exception as exc:
        result = {"success": False, "code": "PARAMETER_RPC_FAILED", "mutation_outcome": "partial_or_unknown",
                  "error": f"{exc}. Check task and document state before retrying."}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def create_named_parameters(ctx: Context, doc_name: str, definitions: dict[str, dict[str, Any]],
                            bind_plate: bool = False) -> CallToolResult:
    """Create one named VarSet in an existing document. Each definition has dimension
    (length, angle, area or scalar), value (quantity or =expression), optional positive
    and source. Set bind_plate to expose existing PlateParams L, W, T, D, E.
    """
    return _named("create", doc_name, {"definitions": definitions, "bind_plate": bind_plate})


@tool
def get_named_parameters(ctx: Context, doc_name: str) -> CallToolResult:
    """Read stable IDs, units, computed values, original expressions and dependencies."""
    return _named("read", doc_name, {})


@tool
def update_named_parameters(ctx: Context, doc_name: str,
                            values: dict[str, StrictStr | StrictFloat] | None = None,
                            add: dict[str, dict[str, Any]] | None = None,
                            remove: list[str] | None = None,
                            rename: dict[str, str] | None = None) -> CallToolResult:
    """Apply one undoable batch of values, new definitions and unused names to remove.
    Expressions start with = and support names, numbers, parentheses and + - * /.
    Renaming is unsupported. Read back the graph after a reported failure.
    """
    options: dict[str, Any] = {"values": values or {}, "add": add or {}, "remove": remove or []}
    if rename is not None:
        options["rename"] = rename
    return _named("update", doc_name, options)


def _parameters(operation: str, doc_name: str, values: dict[str, Any]) -> CallToolResult:
    try:
        result = get_freecad_connection().plate_parameters(operation, doc_name, values)
    except Exception as exc:
        result = {"success": False, "code": "PARAMETER_RPC_FAILED", "mutation_outcome": "partial_or_unknown",
                  "error": f"{exc}. Check task and document state before retrying."}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def create_plate_parameters(ctx: Context, doc_name: str,
                            values: dict[str, StrictStr | StrictFloat] | None = None) -> CallToolResult:
    """Create a plate VarSet, linked test box and four center points, without cutting holes.
    Optional L, W, T, D, E override defaults 100, 60, 5, 6, 10 mm. Use an empty document.
    """
    return _parameters("create", doc_name, values if values is not None else {})


@tool
def get_plate_parameters(ctx: Context, doc_name: str) -> CallToolResult:
    """Read the plate schema, evaluated lengths in mm, expressions, bindings and center coordinates."""
    return _parameters("read", doc_name, {})


@tool
def update_plate_parameters(ctx: Context, doc_name: str, values: dict[str, StrictStr | StrictFloat]) -> CallToolResult:
    """Update L, W, T, D, E as one transaction. Numbers are mm. Strings accept mm, cm, m
    or a length expression such as =W + E + E. A literal removes a previous expression.
    Returns actual values, centers, dependencies and changed object names.
    """
    return _parameters("update", doc_name, values)


def _exchange(operation: str, **options: Any) -> CallToolResult:
    try:
        result = get_freecad_connection().exchange_file(operation, options)
    except Exception as exc:
        result = {"success": False, "code": "EXCHANGE_RPC_FAILED", "mutation_outcome": "partial_or_unknown",
                  "error": f"{exc}. Check document and disk state before retrying."}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def open_document(ctx: Context, path: str) -> CallToolResult:
    """Open a trusted FCStd by absolute path under an addon project root. Return its actual document name."""
    return _exchange("open_document", path=path)


@tool
def save_document_copy(ctx: Context, doc_name: str, path: str,
                       overwrite: Annotated[bool, Field(strict=True)] = False) -> CallToolResult:
    """Save an editable FCStd copy under a project root without rebinding or marking the source saved."""
    return _exchange("save_document_copy", doc_name=doc_name, path=path, overwrite=overwrite)


@tool
def close_document(ctx: Context, doc_name: str,
                   discard_changes: Annotated[bool, Field(strict=True)] = False) -> CallToolResult:
    """Close by internal name. Unsaved documents require discard_changes=true. Finish edits first."""
    return _exchange("close_document", doc_name=doc_name, discard_changes=discard_changes)


@tool
def import_step(ctx: Context, path: str) -> CallToolResult:
    """Read STEP solids into one feature in a new unsaved document. Use an absolute project path."""
    return _exchange("import_step", path=path)


@tool
def export_step(ctx: Context, doc_name: str, obj_name: str, path: str,
                overwrite: Annotated[bool, Field(strict=True)] = False) -> CallToolResult:
    """Write one solid feature in world coordinates to an absolute project STEP path."""
    return _exchange("export_step", doc_name=doc_name, obj_name=obj_name, path=path, overwrite=overwrite)


@tool
def export_stl(ctx: Context, doc_name: str, obj_name: str, path: str,
               linear_deflection_mm: Annotated[float, Field(gt=0, strict=True)] = 0.01,
               overwrite: Annotated[bool, Field(strict=True)] = False) -> CallToolResult:
    """Mesh one solid feature in world coordinates. STL numbers represent mm. Use an absolute project path."""
    return _exchange("export_stl", doc_name=doc_name, obj_name=obj_name, path=path,
                     linear_deflection_mm=linear_deflection_mm, overwrite=overwrite)


def _measurement(operation: str, doc_name: str, obj_name: str, frame: str = "world",
                 other: str | None = None, density: float | None = None) -> CallToolResult:
    try:
        result = get_freecad_connection().measure_geometry(operation, doc_name, obj_name, frame, other, density)
    except Exception as exc:
        result = {"success": False, "code": "MEASUREMENT_RPC_FAILED", "error": str(exc)}
    return CallToolResult(content=json_response(result), structuredContent=result,
                          isError=not result.get("success", False))


@tool
def inspect_shape(ctx: Context, doc_name: str, obj_name: str,
                  frame: Literal["local", "world"] = "world") -> CallToolResult:
    """Inspect an up-to-date solid feature by internal name. Return XYZ bounds, area,
    volume, solid count and homogeneous centroid. Local excludes object and parent
    placements. World includes both. Component volumes are summed without fusion.
    """
    return _measurement("inspect_shape", doc_name, obj_name, frame)


@tool
def get_mass_properties(ctx: Context, doc_name: str, obj_name: str,
                        density_kg_m3: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] | None = None,
                        frame: Literal["local", "world"] = "world") -> CallToolResult:
    """Return solid volume (mm³), homogeneous center of mass (XYZ mm) and mass (g).
    Supply uniform density in kg/m³ or omit for null mass. Overlapping solids count twice.
    """
    return _measurement("get_mass_properties", doc_name, obj_name, frame, density=density_kg_m3)


@tool
def measure_distance(ctx: Context, doc_name: str, obj_name: str, other_obj_name: str) -> CallToolResult:
    """Minimum distance (mm) between two named shapes in one document, in world coordinates.
    Zero alone cannot distinguish touching from overlap.
    """
    return _measurement("measure_distance", doc_name, obj_name, other=other_obj_name)


@tool
def get_object(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Get an object from a document.
    You can use this tool to get the properties of an object to see what you can check or edit.

    Args:
        doc_name: The name of the document to get the object from.
        obj_name: The name of the object to get.
        include_screenshot: Whether to return a screenshot of the document (default True).
            Set to False to save tokens when only the object data is needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        The object and a screenshot of the object.
    """
    return get_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        include_screenshot,
        view_name,
    )


@tool
def get_parts_list(ctx: Context) -> list[TextContent]:
    """Get the list of parts in the parts library addon.
    """
    return get_parts_list_operation(get_freecad_connection())


@tool
def reload_document(ctx: Context, doc_name: str) -> list[TextContent]:
    """Reopen a clean document after an external change to its .FCStd file.

    Requires an addon with guarded reload support (protocol 8 or later).
    Unsaved changes, active edits, or an unknown GUI state block the reload.
    Preserve GUI edits in a separate file to avoid overwriting external work.
    Check both copies before retrying.

    Args:
        doc_name: The name of the open document to reload. Must match
            the name shown by ``list_documents``.

    Returns:
        A message confirming the document was reloaded, or describing
        the failure (document not loaded, no associated file, etc).
        FreeCAD names the reopened document after the file stem, which
        can differ from ``doc_name`` ("HandleConcept3D" saved as
        handle-concept-3d.FCStd reopens as handle_concept_3d); the reply
        names the document you should use from then on.

    Examples:
        ```json
        {
            "doc_name": "chassis"
        }
        ```
    """
    return reload_document_operation(get_freecad_connection(), doc_name)


@tool
def list_documents(ctx: Context) -> list[TextContent]:
    """Get the list of open documents in FreeCAD.

    Returns:
        A list of document names.
    """
    return list_documents_operation(get_freecad_connection())


@tool
def get_rpc_status(ctx: Context) -> list[TextContent]:
    """Get RPC and FreeCAD GUI-dispatch health.

    This tool does not use FreeCAD's GUI thread, so it remains available after
    a GUI operation times out. A ``stuck`` state identifies the operation that
    is still running and indicates that FreeCAD may need to be restarted.
    ``version_check`` is "ok" or says whether the addon or the server needs
    updating.
    """
    return get_rpc_status_operation(get_freecad_connection())


@tool
def run_fem_analysis(
    ctx: Context,
    doc_name: str,
    analysis_name: str,
    timeout: FemTimeout = 600,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Run the CalculiX solver on an existing Fem::FemAnalysis container and return summary results.

    Prerequisites in the document, all created with `create_object`:
    - A Part-derived solid (e.g. Part::Box, PartDesign::Body) acting as the geometry.
    - A Fem::AnalysisPython container.
    - A material: type "Fem::MaterialCommon" with analysis_name set (built with
      ObjectsFem.makeMaterialSolid) and its Material given as a dict with units,
      e.g. {"Name": "Steel", "YoungsModulus": "210 GPa", "PoissonRatio": "0.3",
      "Density": "7900 kg/m^3"}. A dict read from the material library can
      come back empty; give the values.
    - A mesh: type "Fem::FemMeshGmsh" with analysis_name, Shape (the geometry)
      and CharacteristicLengthMax / CharacteristicLengthMin; it is generated
      when created. A section needs several elements across its thickness,
      or bending stress comes out far too low.
    - At least one Fem::ConstraintFixed and one Fem::ConstraintForce (or
      ConstraintPressure) whose References are faces of the geometry.
    - Set Force with its unit, e.g. "1000 N": create_object/edit_object reject
      unitless values. In existing documents and execute_code, a plain number
      uses millinewtons, so Force = 1000 applies 1 N. The force acts along the
      normal of the loaded face unless Direction links an edge or face;
      Reversed flips it.

    A SolverCcxTools is auto-created if the analysis has none. The reply
    lists mechanical loads captured in the same GUI operation as the solve
    (in N and MPa, with faces and direction). A failed load read stops the solve.
    Direction can be set to {"object_name": "Beam", "edge": "Edge1"}.

    The solver runs synchronously on the FreeCAD GUI thread. Other document
    operations queue behind it; get_rpc_status and get_async_status remain available.

    Returns max von Mises stress (MPa), max/min displacement (mm), node count,
    and the working directory CalculiX wrote to. On failure, returns the
    prerequisite-check or solver error along with the working directory for
    triage.

    Args:
        doc_name: Name of the FreeCAD document.
        analysis_name: Name of the Fem::AnalysisPython object.
        timeout: Seconds to wait for the solver (default 600).
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when only the numeric results are needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return run_fem_analysis_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        analysis_name,
        timeout,
        include_screenshot,
        view_name,
    )


@tool
def create_spatial_comment(
    ctx: Context,
    doc_name: str,
    text: str,
    anchor: dict[str, Any] | None = None,
    kind: Literal["edit_request", "approval"] = "edit_request",
    author: str = "user",
    thread_id: str | None = None,
    capture_thumbnail: bool = False,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create spatial feedback in FreeCAD.

    If anchor is omitted, the current FreeCAD selection is used. Anchors may target
    a point, object, or subelement such as Face1/Edge2/Vertex3.

    Args:
        doc_name: Name of the FreeCAD document.
        text: Comment text.
        anchor: Optional explicit anchor; defaults to the current FreeCAD selection.
        kind: Comment kind, either "edit_request" or "approval".
        author: Comment author label.
        thread_id: Optional thread id for grouping related comments.
        capture_thumbnail: Store the current screenshot in the comment sidecar.
        include_screenshot: Whether to return a screenshot of the model.
        view_name: The view orientation of the returned/stored screenshot.
    """
    return create_spatial_comment_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        text,
        anchor,
        kind,
        author,
        thread_id,
        capture_thumbnail,
        include_screenshot,
        view_name,
    )


@tool
def list_spatial_comments(
    ctx: Context,
    doc_name: str,
    status: Literal["open", "resolution_proposed", "resolved"] | None = None,
    object_name: str | None = None,
    include_resolved: bool = False,
    thread_id: str | None = None,
) -> ToolResponse:
    """List spatial feedback comments for a FreeCAD document."""
    return list_spatial_comments_operation(
        get_freecad_connection(),
        doc_name,
        status,
        object_name,
        include_resolved,
        thread_id,
    )


@tool
def propose_spatial_comment_resolution(
    ctx: Context,
    doc_name: str,
    comment_id: str,
    resolution_note: str,
) -> ToolResponse:
    """Mark a comment as resolution_proposed. A user must confirm final resolution in FreeCAD."""
    return propose_spatial_comment_resolution_operation(
        get_freecad_connection(),
        doc_name,
        comment_id,
        resolution_note,
    )


@tool
def delete_spatial_comment(
    ctx: Context, doc_name: str, comment_id: str
) -> ToolResponse:
    """Delete a spatial feedback comment."""
    return delete_spatial_comment_operation(
        get_freecad_connection(), doc_name, comment_id
    )


@tool
def get_current_selection_anchor(ctx: Context, doc_name: str) -> ToolResponse:
    """Return the current FreeCAD selection as a reusable spatial comment anchor."""
    return get_current_selection_anchor_operation(get_freecad_connection(), doc_name)


@mcp.prompt()
def asset_creation_strategy() -> str:
    if state.restricted_mode:
        return ("Use create_document, create_object, edit_object and delete_object. "
                "Restricted mode permits only native Part::Box, Cylinder, Cone, Sphere and Torus "
                "with numeric dimensions, Label and structured Placement. Use only documents "
                "returned by list_documents. Python, file loading and solvers are unavailable.")
    return ASSET_CREATION_STRATEGY


def _validate_host(value: str) -> str:
    """Validate that *value* is a valid IP address or hostname.

    Used as the ``type`` callback for the ``--host`` argparse argument.
    Raises ``argparse.ArgumentTypeError`` on invalid input.
    """
    import argparse

    import validators

    if validators.ipv6(value):
        raise argparse.ArgumentTypeError("IPv6 is not supported by the addon listener; use IPv4 or a hostname resolving to IPv4")
    if validators.ipv4(value) or validators.hostname(value):
        return value
    raise argparse.ArgumentTypeError(
        f"Invalid host: '{value}'. Must be a valid IPv4 address or hostname."
    )


def main() -> None:
    """Run the MCP server"""
    import argparse
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=f"mcp-freecad {__version__}")
    parser.add_argument("--restricted", action="store_true", help="Disable Python/headless/FEM and require an owner-configured restricted FreeCAD addon")
    parser.add_argument("--only-text-feedback", action="store_true", help="Only return text feedback")
    parser.add_argument("--rpc-port", type=parse_listen_port, default=9875, help="FreeCAD RPC port")
    parser.add_argument("--host", type=_validate_host, default="localhost", help="Host address of the FreeCAD RPC server to connect to (default: localhost)")
    parser.add_argument(
        "--auth-token",
        default=None,
        help="Auth token the FreeCAD RPC server requires (falls back to the "
        "FREECAD_MCP_TOKEN environment variable, which is preferable because "
        "other users can read command-line arguments; omit if the addon has "
        "no token set)",
    )
    parser.add_argument("--freecadcmd", default=None, help="Command that starts headless FreeCAD for execute_code_headless, e.g. 'flatpak run --command=freecadcmd org.freecad.FreeCAD' (default: auto-detect PATH, then Flatpak)")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="How MCP clients connect to this server (default: stdio). HTTP modes "
        "listen on loopback only unless --listen-host says otherwise.",
    )
    parser.add_argument("--listen-host", type=parse_listen_host, default=None, help=f"Address to listen on for HTTP transports (default: {DEFAULT_LISTEN_HOST}). A non-loopback address requires a listen token.")
    parser.add_argument("--listen-port", type=parse_listen_port, default=None, help=f"Port to listen on for HTTP transports (default: {DEFAULT_LISTEN_PORT})")
    parser.add_argument(
        "--listen-token",
        default=None,
        help="Bearer token HTTP clients must send (falls back to the "
        "FREECAD_MCP_LISTEN_TOKEN environment variable, which is preferable "
        "because other users can read command-line arguments). Required when "
        "listening on a non-loopback address.",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="HOST[:PORT]",
        help="Extra Host header value to accept for HTTP transports (repeatable). "
        "Loopback names are always accepted.",
    )
    parser.add_argument(
        "--allow-insecure-remote",
        action="store_true",
        default=os.environ.get("FREECAD_MCP_ALLOW_INSECURE_REMOTE") == "1",
        help="Allow listening on a non-loopback address without a token. Intended "
        "for containers whose published port is restricted to the host's loopback "
        "(-p 127.0.0.1:PORT:PORT). Also enabled by FREECAD_MCP_ALLOW_INSECURE_REMOTE=1.",
    )
    args = parser.parse_args()
    restricted_env = os.environ.get("FREECAD_MCP_RESTRICTED", "0")
    if restricted_env not in {"0", "1"}:
        parser.error("FREECAD_MCP_RESTRICTED must be 0 or 1")
    configure_restricted_mode(args.restricted or restricted_env == "1")
    listen_token = args.listen_token or os.environ.get("FREECAD_MCP_LISTEN_TOKEN") or None
    if args.transport == "stdio":
        given = [
            flag
            for flag, value in (
                ("--listen-host", args.listen_host),
                ("--listen-port", args.listen_port),
                ("--listen-token", args.listen_token),
                ("--allowed-host", args.allowed_host),
                ("--allow-insecure-remote", args.allow_insecure_remote),
            )
            if value
        ]
        if given:
            parser.error(f"{', '.join(given)} only apply to --transport streamable-http or sse")
    listen_host = args.listen_host or DEFAULT_LISTEN_HOST
    listen_port = args.listen_port or DEFAULT_LISTEN_PORT
    if args.transport != "stdio":
        try:
            validate_listen_config(listen_host, listen_token, args.allow_insecure_remote)
        except UnsafeListenConfigError as e:
            parser.error(str(e))
    state.only_text_feedback = args.only_text_feedback
    state.rpc_host = args.host
    state.rpc_port = args.rpc_port
    state.auth_token = args.auth_token or os.environ.get("FREECAD_MCP_TOKEN") or None
    from .headless import parse_command
    state.freecadcmd = parse_command(args.freecadcmd)
    logger.info(f"Only text feedback: {state.only_text_feedback}")
    logger.info(f"Connecting to FreeCAD RPC server at: {state.rpc_host}")
    if state.auth_token:
        logger.info("Auth token configured for RPC connection")
    if args.transport == "stdio":
        mcp.run()
    else:
        run_http(mcp, args.transport, listen_host, listen_port, listen_token, args.allowed_host, args.allow_insecure_remote)
