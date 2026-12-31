# FreeCAD MCP

<!-- mcp-name: io.github.aqpanaciy/mcp-freecad -->

[![Tests](https://github.com/aqpanaciy/mcp-freecad/actions/workflows/test.yml/badge.svg?branch=aqpanaciy)](https://github.com/aqpanaciy/mcp-freecad/actions/workflows/test.yml)
[Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Quick start](#quick-start) · [Tool index](#tool-index) · [Engineering examples](#engineering-examples)

Use Codex, Claude Desktop or another Model Context Protocol (MCP) client to
inspect a FreeCAD document, build an editable part, check its geometry and
export files for review. The FreeCAD addon handles CAD operations inside the
application. A separate Python server exposes them to the MCP client.

This is the [aqpanaciy fork](https://github.com/aqpanaciy/mcp-freecad) of
[neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp). The default
branch, `aqpanaciy`, includes engineering milestones FC-01 through FC-23.
**Install both components from the same checkout.** The FC-13 candidate uses the package and command `mcp-freecad` (1.0.0rc1),
release 1.0.0-rc.1 and RPC 17. This development checkout uses RPC 21 for geometric references. See the [installation and rollback guide](docs/release.md).
Use a separate environment from upstream. Both distributions import `freecad_mcp`.

| Current scope | Verified configuration |
| --- | --- |
| MCP interface | 74 tools in trusted mode, 13 in restricted mode, RPC protocol 21 |
| FreeCAD | Windows GUI and native checks on 26.3 and 1.1.4 |
| External server | Python 3.12+, CI on 3.12 and 3.13, MCP SDK 1.x and 2.x |
| End-to-end examples | Two plate revisions, a shaft assembly and a separate CalculiX beam study |

For selected-solid studies, check the [Gmsh setup for Windows 26.3](docs/static-study.md#before-running-a-study) before launching FreeCAD.

## What you can do

| Milestone | Capability | Scope |
| --- | --- | --- |
| [FC-01](https://github.com/aqpanaciy/mcp-freecad/issues/1) | Check the addon, RPC compatibility and GUI readiness | Test with isolated FreeCAD profiles and inspect task state after a timeout |
| [FC-02](https://github.com/aqpanaciy/mcp-freecad/issues/2) | Inspect solids and measure distances, area, volume, centroid and mass | Specify the coordinate frame and material density where applicable |
| [FC-03](https://github.com/aqpanaciy/mcp-freecad/issues/3) | Open and close documents, save copies, import STEP and export STEP or STL | Use configured project directories for file exchange |
| [FC-04](https://github.com/aqpanaciy/mcp-freecad/issues/4) | Edit linked dimensions with units and expressions in one transaction | Plate length, width, thickness, hole diameter and edge offset |
| [FC-05](https://github.com/aqpanaciy/mcp-freecad/issues/5) | Create sketches, add constraints and inspect profiles | Lines, circles, construction geometry and dedicated plate sketches |
| [FC-06](https://github.com/aqpanaciy/mcp-freecad/issues/6) | Build and inspect editable Part Design bodies and apply a chamfer or fillet to a box edge | Plate and cube workflows |
| [FC-07](https://github.com/aqpanaciy/mcp-freecad/issues/7) | Reopen exported files in an independent FreeCADCmd process | Check plate geometry in FCStd and STEP, plus tree and rebuild behavior in FCStd |
| [FC-08](https://github.com/aqpanaciy/mcp-freecad/issues/8) | Search a local catalog, insert revision-pinned components and audit links | Match by SKU, revision and SHA-256 |
| [FC-09](https://github.com/aqpanaciy/mcp-freecad/issues/9) | Solve a native assembly, adjust joints, replace parts and inspect the bill of materials (BOM) | Coaxial shaft and rings, contact, clearance and interference checks |
| [FC-10](https://github.com/aqpanaciy/mcp-freecad/issues/10) | Start, poll or cancel a CalculiX study and detect stale results | Cantilever benchmark with mesh refinement, reaction and load scaling checks |
| [FC-11](https://github.com/aqpanaciy/mcp-freecad/issues/11) | Export and verify TechDraw sheets, PDF, SVG, plate DXF and assembly BOM | Fixed P1, P2 and A1 templates. Re-export after a change |
| [FC-12](https://github.com/aqpanaciy/mcp-freecad/issues/12) | Run structured jobs over MCP and verify a portable delivery | Revision links, file hashes, call history and checkpoints for supported recovery cases |
| [FC-13](docs/release.md) | Install a matched server and addon | Checksum verification, paired upgrades and rollback |
| [FC-14](docs/plate-revisions.md) | Release a four-hole plate under user-defined product and revision IDs | Select FCStd and/or STEP, update a copy of the parent tree and verify the chain offline |
| [FC-15](docs/named-parameters.md) | Store named quantities and expressions in a document | Unit checks, dependency graph, transactional updates and plate bindings |
| [FC-16](docs/sketch-curves.md) | Build and inspect arcs, ellipses and cubic B-splines | Plane offsets, named dimensions, solver diagnostics and profile checks |
| [FC-17](docs/part-design.md) | Build and resize native Part Design features | Pads, pockets, turning, holes, patterns, dress-ups, lofts and sweeps |
| [FC-18](docs/geometry-references.md) | Preserve named geometric selections across rebuilds | Local and world geometry, ambiguity checks, confirmed replacements and change history |
| [FC-19](docs/requirements.md) | Verify FCStd and STEP against user requirements | Independent measurements, tolerances and native history checks |
| [FC-20](docs/catalog.md) | Publish and search local fasteners, bearings and profiles | Exact size filters, immutable revisions and portable component links |
| [FC-21](docs/spatial-assembly.md) | Build and drive spatial assembly trees | Fixed, revolute and slider joints, subassemblies, pair checks and two BOM views |
| [FC-22](docs/static-study.md) | Run a linear static study on one selected solid | Three Gmsh meshes, CalculiX fields, convergence, reaction balance and stale result checks |
| [FC-23](docs/model-sheet.md) | Issue and verify model-bound TechDraw sheets | P3, P5, P6 and A3, two formats, measured dimensions, section and BOM leaders |
| [FC-24 · ESKD-0.2 prototype](docs/eskd.md) | Generate and check training drafts | P3 drawing and A3 axial section with separate specification. Expert acceptance pending |

## Quick start

### 1. Get the matching server and addon

Install FreeCAD and [uv](https://docs.astral.sh/uv/). Run these commands in a
terminal outside FreeCAD. The addon uses FreeCAD's bundled Python.

```sh
git clone --branch aqpanaciy https://github.com/aqpanaciy/mcp-freecad.git
cd mcp-freecad
uv sync --locked --python 3.12
uv run --locked mcp-freecad --version
```

Copy [addon/FreeCADMCP](addon/FreeCADMCP) into the active FreeCAD profile's
`Mod` directory. Check that `Mod/FreeCADMCP/InitGui.py` exists and that the
profile contains only one copy of the addon. On Windows, FreeCAD 26.3 typically
uses `%APPDATA%\FreeCAD\v26-3\Mod`. To find the actual path, run this in the
FreeCAD Python console.

```python
import os
print(os.path.join(FreeCAD.getUserAppDataDir(), "Mod"))
```

### 2. Configure local access

Trusted mode is the default. It includes Python execution with the permissions
of the host process. Only connect clients you trust. Project roots constrain
supported file operations and do not sandbox Python. For a smaller tool set,
enable [restricted mode](docs/restricted-mode.md) on both sides.

1. For the file examples, create a dedicated project directory. With RPC
   stopped, merge the following entry into `freecad_mcp_settings.json` in
   FreeCAD's user application data directory, one level above `Mod`. Replace
   the sample path with an existing absolute directory. Preserve other settings.

   ```json
   {"project_roots": ["C:/CAD/work"]}
   ```

2. Restart FreeCAD, select the **MCP Addon** workbench and keep remote access
   disabled. Use **FreeCAD MCP → Set Auth Token** to configure a shared token.
   Supply the same value to the server through `FREECAD_MCP_TOKEN` in its
   launch environment. Keep secrets out of the repository.
3. Click **Start RPC Server**. Optionally select **Auto-Start Server** for
   future launches. Keep FreeCAD open for GUI operations.

### 3. Connect an MCP client

Use the absolute path to this checkout and the path to your FreeCADCmd
executable. The examples below use Windows paths. The MCP client must be able
to find `uv`. Use its absolute path if needed.

**Codex** — add this table to `~/.codex/config.toml`. Make the token available
in the environment that launches Codex.

```toml
[mcp_servers.freecad-mcp]
command = "uv"
args = ["--directory", "C:/src/mcp-freecad", "run", "--locked", "mcp-freecad", "--host", "127.0.0.1", "--freecadcmd", "C:/FreeCAD/bin/FreeCADCmd.exe"]
env_vars = ["FREECAD_MCP_TOKEN"]
```

**Claude Desktop** — merge this server into `claude_desktop_config.json`.
Ensure the server receives the token through its environment.

```json
{
  "mcpServers": {
    "freecad-mcp": {
      "command": "uv",
      "args": ["--directory", "C:/src/mcp-freecad", "run", "--locked", "mcp-freecad", "--host", "127.0.0.1", "--freecadcmd", "C:/FreeCAD/bin/FreeCADCmd.exe"]
    }
  }
}
```

Restart the client and try this read-only request.

> Call `get_rpc_status` and `list_documents`. Report the protocol version,
> GUI readiness, access mode and project roots. Leave the documents unchanged.

Expect `protocol_version` 21, `version_check` equal to `ok` and
`gui_dispatch.ready` equal to `true`. An empty document list is valid.
If the tools appear but calls fail, check the listener on `127.0.0.1:9875`,
the token and the active FreeCAD profile. After an update, restart both
components and check the protocol again.

## Engineering examples

### Build a part interactively

> Create a new document and use `create_part_design_plate` for a 100 × 60 × 5 mm
> plate. Add four Ø6 mm through holes with centers 10 mm from the adjacent
> edges as part of the plate operation. Inspect the Body and report its volume
> and mass at 7,850 kg/m³. Use typed tools only. Leave the document unsaved.

The reference result is a single solid with a volume of about **29,434.51 mm³**
and a mass of **231.06 g**. The plate tools accept other valid dimensions.
The packaged delivery client and drawing templates have a narrower scope.

### Reproduce a structured job

For custom dimensions and revision IDs, use the [versioned plate workflow](docs/plate-revisions.md)
from this checkout. The published FC-13 candidate predates this client feature.

The original FC-12 client also accepts the following legacy JSON requests.
An agent or a person must supply the dimensions and resolve missing information
before running the job. A free-text description alone is insufficient.

Save the following as `P1.json` in your working directory.

```json
{"revision": "P1", "spec_mm": {"L": 100, "W": 60, "T": 5, "D": 6, "E": 10}}
```

With a trusted local listener running, use a fresh, existing directory under
a configured project root. Run from the checkout with `FREECAD_MCP_TOKEN` set
in this terminal if authentication is enabled.

```sh
uv run --locked python -m freecad_mcp.delivery P1.json "C:/CAD/work/job-01" --freecadcmd "C:/FreeCAD/bin/FreeCADCmd.exe"
uv run --locked python -m freecad_mcp.handoff "C:/CAD/work/job-01" P1
```

| Job | Inputs and outputs |
| --- | --- |
| P1 | The JSON above. Outputs include editable FCStd, STEP, STL, a drawing package, geometry reports and a manifest |
| P2 | Use `"revision": "P2"` with L=120, W=70, T=8, D=8 and E=10 mm in the same job directory. Updates a copy of P1 and records its parent hash |
| A1 | Use `{"revision":"A1"}` and `--catalog` pointing to the [revision 1 sample catalog](scripts/build_component_catalog.py). Expect a shaft, a bushing and two washers across three BOM rows |
| B1 | Use `{"revision":"B1"}` with bundled CalculiX. Tests a separate 200 × 10 × 10 mm cantilever at 10 N and 20 N. It makes no strength claim for the plate or assembly |

Each published revision contains `request.json`, `calls.json` and `release.json`.
After a lost reply, inspect the task and document before retrying. The client
allows up to three `--resume` attempts at supported checkpoints and stops on
an unconfirmed mutation. Keep the hidden work directory for recovery.

To verify a transferred set offline, copy [handoff.py](src/freecad_mcp/handoff.py)
beside the revision directories and run `python handoff.py . P1 P2 A1 B1`
with Python 3.12+. Include only delivered jobs and keep P1 with P2. The checker
verifies the file inventory, hashes, reports and selected numerical results.
It does not rerun FreeCAD or CalculiX. Verify the archive digest separately
if the source of the package is uncertain.

## Tool index

The trusted server registers these 74 tools. Check argument schemas in your
MCP client or see the [server source](src/freecad_mcp/server.py).

| Task | Tools |
| --- | --- |
| Connection and tasks | `get_rpc_status`, `get_task_status`, `get_async_status` |
| Documents | `list_documents`, `create_document`, `open_document`, `reload_document`, `save_document_copy`, `close_document` |
| Objects and views | `get_objects`, `get_object`, `create_object`, `edit_object`, `delete_object`, `get_view` |
| Measurement | `inspect_shape`, `measure_distance`, `get_mass_properties` |
| Exchange and validation | `import_step`, `export_step`, `export_stl`, `validate_geometry`, [`verify_requirements`](docs/requirements.md) |
| [Named parameters](docs/named-parameters.md) | `create_named_parameters`, `get_named_parameters`, `update_named_parameters` |
| Plate parameters | `create_plate_parameters`, `get_plate_parameters`, `update_plate_parameters` |
| [Sketcher](docs/sketch-curves.md) | `create_sketch`, `create_plate_sketches`, `add_sketch_constraint`, `inspect_sketch` |
| [Geometry references](docs/geometry-references.md) | `capture_geometry_reference`, `resolve_geometry_reference`, `reassign_geometry_reference` |
| [Part Design](docs/part-design.md) | `set_part_design_feature`, `create_part_design_plate`, `create_cube_body`, `inspect_body`, `set_edge_finish` |
| [Parts and catalogs](docs/catalog.md) | `get_parts_list`, `insert_part_from_library`, `search_components`, `insert_component`, `audit_component_links` |
| Assembly | `create_assembly`, `create_spatial_assembly`, `drive_spatial_assembly`, `inspect_assembly`, `solve_assembly`, `set_assembly_joint`, `replace_assembly_component` |
| FEM | `run_fem_analysis`, `start_beam_study`, `inspect_beam_study`, `cancel_beam_study`, `start_static_study`, `inspect_static_study`, `cancel_static_study` |
| Drawings | `export_drawing_package`, `verify_drawing_package`, `publish_model_sheet`, `verify_model_sheet`, `publish_eskd_draft`, `verify_eskd_draft` |
| Spatial review | `get_current_selection_anchor`, `create_spatial_comment`, `list_spatial_comments`, `propose_spatial_comment_resolution`, `delete_spatial_comment` |
| Python execution | `execute_code`, `execute_code_async`, `execute_code_headless` |

## Documentation and examples

The inherited guides cover the original project. Use the fork checkout and
launch commands above wherever a guide refers to the upstream repository
or package.

- [Installation and addon paths](docs/installation.md) · [Configuration and HTTP transport](docs/configuration.md) · [Restricted mode](docs/restricted-mode.md) · [Docker](docs/docker.md)
- [All tool contracts](docs/contracts.md) · [Core tools](docs/tools.md) · [GUI, background and headless execution](docs/execution.md) · [Agent skill](skills/freecad-mcp/SKILL.md)
- [Demos and integrations](docs/examples.md) · [FC-12 test harness](scripts/check_delivery.py) · [Delivery client](src/freecad_mcp/delivery.py)

<details>
<summary>Upstream demo — designing a flange in FreeCAD</summary>

![Designing a flange in FreeCAD](assets/freecad_mcp4.gif)

</details>

## Contributing

See the [roadmap](ROADMAP.md) and [repository guidelines](AGENTS.md).
Run `uv run --locked pytest -q` for the Python suite. Native tests require
FreeCADCmd and CalculiX. For changes to CAD workflows, also reproduce the
affected operations in a clean FreeCAD profile and record the versions used.
Report problems in [Issues](https://github.com/aqpanaciy/mcp-freecad/issues)
with a minimal example and any sensitive paths or tokens removed.

[MIT license](LICENSE) · [Upstream contributors](https://github.com/neka-nat/freecad-mcp/graphs/contributors) · [Fork contributors](https://github.com/aqpanaciy/mcp-freecad/graphs/contributors)
