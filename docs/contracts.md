# Tool contracts for RPC 21

[Quick start](../README.md) · [Examples and result formats](tools.md) · [Restricted mode](restricted-mode.md)

The table is generated from both live stdio discovery modes with
`uv run --locked python scripts/tool_reference.py`. Both means trusted or
restricted. Restricted operations also require an eligible document.
Use each tool's MCP input schema for types, enumerations and defaults.
An em dash means there are no arguments in that column.

<!-- discovery -->

| Tool | Mode | Required | Optional |
|---|---|---|---|
| `add_sketch_constraint` | Trusted | doc_name, name, kind, first | second, first_pos, second_pos, value_mm, parameter |
| `audit_component_links` | Trusted | doc_name, catalog_dir | — |
| `cancel_beam_study` | Trusted | run_id | — |
| `cancel_static_study` | Trusted | run_id | — |
| `capture_geometry_reference` | Trusted | doc_name, obj_name, reference, subelement | — |
| `close_document` | Trusted | doc_name | discard_changes |
| `create_assembly` | Trusted | doc_name, shaft, offsets_mm | — |
| `create_cube_body` | Trusted | doc_name | side_mm |
| `create_document` | Both | name | — |
| `create_named_parameters` | Trusted | doc_name, definitions | bind_plate |
| `create_object` | Both | doc_name, obj_type, obj_name | analysis_name, obj_properties, include_screenshot, view_name |
| `create_part_design_plate` | Trusted | doc_name | values |
| `create_plate_parameters` | Trusted | doc_name | values |
| `create_plate_sketches` | Trusted | doc_name | plane |
| `create_sketch` | Trusted | doc_name, name | plane, lines, circles, construction, arcs, ellipses, bsplines, offset_mm, require_closed |
| `create_spatial_assembly` | Trusted | doc_name, nodes | catalog_dir |
| `create_spatial_comment` | Trusted | doc_name, text | anchor, kind, author, thread_id, capture_thumbnail, include_screenshot, view_name |
| `delete_object` | Both | doc_name, obj_name | include_screenshot, view_name |
| `delete_spatial_comment` | Trusted | doc_name, comment_id | — |
| `drive_spatial_assembly` | Trusted | doc_name, drives | position_mm, rotation |
| `edit_object` | Both | doc_name, obj_name, obj_properties | include_screenshot, view_name |
| `execute_code` | Trusted | code | include_screenshot, view_name, timeout, rollback |
| `execute_code_async` | Trusted | code | — |
| `execute_code_headless` | Trusted | code | timeout |
| `export_drawing_package` | Trusted | doc_name, revision, directory | — |
| `export_step` | Trusted | doc_name, obj_name, path | overwrite |
| `export_stl` | Trusted | doc_name, obj_name, path | linear_deflection_mm, overwrite |
| `get_async_status` | Trusted | — | job_id |
| `get_current_selection_anchor` | Trusted | doc_name | — |
| `get_mass_properties` | Both | doc_name, obj_name | density_kg_m3, frame |
| `get_named_parameters` | Trusted | doc_name | — |
| `get_object` | Both | doc_name, obj_name | include_screenshot, view_name |
| `get_objects` | Both | doc_name | include_screenshot, view_name |
| `get_parts_list` | Trusted | — | — |
| `get_plate_parameters` | Trusted | doc_name | — |
| `get_rpc_status` | Both | — | — |
| `get_task_status` | Both | — | task_id |
| `get_view` | Both | view_name | width, height, focus_object |
| `import_step` | Trusted | path | — |
| `insert_component` | Trusted | doc_name, catalog_dir, sku, revision, sha256 | position_mm |
| `insert_part_from_library` | Trusted | relative_path | include_screenshot, view_name |
| `inspect_assembly` | Trusted | doc_name | — |
| `inspect_beam_study` | Trusted | run_id | — |
| `inspect_body` | Trusted | doc_name | body |
| `inspect_shape` | Both | doc_name, obj_name | frame |
| `inspect_sketch` | Trusted | doc_name, name | require_closed |
| `inspect_static_study` | Trusted | run_id, spec | — |
| `list_documents` | Both | — | — |
| `list_spatial_comments` | Trusted | doc_name | status, object_name, include_resolved, thread_id |
| `measure_distance` | Both | doc_name, obj_name, other_obj_name | — |
| `open_document` | Trusted | path | — |
| `propose_spatial_comment_resolution` | Trusted | doc_name, comment_id, resolution_note | — |
| `publish_eskd_draft` | Trusted | source, profile, revision, directory, issue_id, metadata | — |
| `publish_model_sheet` | Trusted | source, profile, revision, directory, issue_id | paper, main_view, scale, previous, confirm |
| `reassign_geometry_reference` | Trusted | doc_name, obj_name, reference, choice | confirm |
| `reload_document` | Trusted | doc_name | — |
| `replace_assembly_component` | Trusted | doc_name, component, catalog_dir, sku, revision, sha256 | — |
| `resolve_geometry_reference` | Trusted | doc_name, obj_name, reference | — |
| `run_fem_analysis` | Trusted | doc_name, analysis_name | timeout, include_screenshot, view_name |
| `save_document_copy` | Trusted | doc_name, path | overwrite |
| `search_components` | Trusted | — | catalog_dir, sku, revision, family, kind, size, unit |
| `set_assembly_joint` | Trusted | doc_name, component, enabled | offset_mm, radial_mm |
| `set_edge_finish` | Trusted | doc_name, body, kind, size_mm | edge_index |
| `set_part_design_feature` | Trusted | doc_name, name, kind | body, profile, section, path, size_mm, source, axis, plane, count, pitch_mm, index, reference, resize |
| `solve_assembly` | Trusted | doc_name | — |
| `start_beam_study` | Trusted | doc_name, obj_name, output_dir, load | young_mpa, poisson, fixed_face, refinement |
| `start_static_study` | Trusted | run_id, doc_name, obj_name, output_dir, spec | timeout_s |
| `update_named_parameters` | Trusted | doc_name | values, add, remove, rename |
| `update_plate_parameters` | Trusted | doc_name, values | — |
| `validate_geometry` | Trusted | path, spec | timeout |
| `verify_drawing_package` | Trusted | doc_name, revision, directory | — |
| `verify_eskd_draft` | Trusted | source, profile, revision, directory, issue_id, metadata | — |
| `verify_model_sheet` | Trusted | source, profile, revision, directory, issue_id | — |
| `verify_requirements` | Trusted | path, requirements | timeout |

<!-- discovery -->

## Units and failures

Use internal document and object names, not translated labels. Distances,
coordinates, offsets and radii are mm, areas mm², volumes mm³, mass g and
density kg/m³. Plate lengths may include units or supported expressions.
Use absolute paths under existing project roots on the FreeCAD host for file
exchange. IDs, counts, flags, names and hashes are dimensionless.

Check MCP errors, returned text and structured success flags. A protocol warning
requires checking `get_rpc_status` before editing. On a timeout read task state
before retrying a mutation. Preserve the last known good document. The
following rules apply to every tool in the corresponding README group.

| Group | Input conventions and failure handling |
|---|---|
| Connection and tasks | Use the returned task or job ID. A missing ID or stale heartbeat cannot confirm completion. |
| Documents | Use an existing name for operations on open documents. Save changes first. Check for duplicate names, unsaved edits, missing paths or blocked roots. |
| Objects and views | Use FreeCAD property units and image dimensions in pixels. Inspect per-property errors, missing objects and unavailable views. |
| Measurement | Choose local or world coordinates where supported. Empty or invalid shapes, unsupported frames and nonpositive densities fail. Missing density leaves mass unset. |
| Exchange and validation | STEP and STL represent geometry. STL coordinates are in mm. Check file creation, import errors, solid count and each validation metric. A failed subprocess does not establish validity. |
| [Named parameters](named-parameters.md) | Lengths in mm, angles in deg, areas in mm² and dimensionless scalars. Check named references, dimensions, cycles, divisors, consumers and mutation_outcome. |
| Plate parameters | L, W, T, D, E mean length, width, thickness, diameter and inset in mm. Check units, cyclic references and invalid clearances. |
| [Sketcher](sketch-curves.md) | Supply geometry in the sketch plane and dimensional constraint values in mm. Check solver state, degrees of freedom and open or conflicting profiles. |
| Part Design | A managed plate requires an empty document. Check Tip, recompute and solid count. A bad edge index or excessive finish radius can fail the operation. |
| Parts and catalogs | Resolve SKU, revision and SHA-256. Stop on ambiguous matches, unresolved links or checksum errors. |
| Assembly | Offsets are axial, clearances in mm and common volumes in mm³. Solver success alone does not exclude collisions. Check interference, conflicts and BOM after a replacement. |
| FEM | For beam studies use a force string such as `10 N`, Young's modulus in MPa, dimensionless Poisson ratio and integer refinement. Displacements are mm and reactions N. Check solver availability, cancellation, staleness and convergence. For general FEM see [FEM analysis](tools.md#fem-analysis). |
| Drawings | P1, P2 and A1 are fixed references. Check revision, source geometry and file hashes. Re-export changed sheets. |
| Spatial review | Anchors reference a document and object. Resolve missing selections or stale anchors before accepting a proposed resolution. See [comments](tools.md#spatial-feedback-comments). |
| Python execution | Trusted only. Durations are seconds unless a field specifies another unit. Inspect exceptions, timeouts, rollback status and external effects. See [execution](execution.md). |
