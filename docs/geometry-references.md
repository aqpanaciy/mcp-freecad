# Geometric references

Use matching RPC 21 builds in trusted mode. A reference records the
geometry of one selection on a Part Design body or a plain `Part::Feature`.
Use the document and object's internal names. References belong to the
object. A name starts with an ASCII letter, uses letters, digits or
underscores and has at most 64 characters.

## Select and use a reference

In a new document called Demo, use `create_cube_body` with
`{"doc_name":"Demo","side_mm":20}`. Use the returned body name
(`Cube` below). Check the intended edge before the initial capture.

1. Call `capture_geometry_reference` with
   `{"doc_name":"Demo","obj_name":"Cube","reference":"Corner","subelement":"Edge1"}`.
   FreeCAD labels start at 1. Capture rejects a duplicate name.
2. Save an FCStd copy. Reopen it and supply the returned document name
   when calling `resolve_geometry_reference` with
   `{"doc_name":"Demo","obj_name":"Cube","reference":"Corner"}`.
3. Inspect the result. For a unique compatible edge, call
   `set_part_design_feature` with
   `{"doc_name":"Demo","body":"Cube","name":"Bevel","kind":"Chamfer","size_mm":1,"reference":"Corner"}`.

The feature request resolves the selection again on the GUI thread before
starting its transaction. A reference and an explicit index are mutually
exclusive. Chamfer and Fillet require an edge, Thickness requires a face.
An unresolved or incompatible request returns `REFERENCE_REQUIRED` and
`not_started`. It includes the resolution report. A successful response
describes the input geometry at the time of the operation. The cut may
itself remove that geometry. Existing native feature links keep FreeCAD's
own recompute behaviour. The guard applies to new calls using `reference`.

## Read a result

| Status | Meaning | Next action |
|---|---|---|
| found | One match within all tolerances | Inspect `selected` and the current subelement label |
| ambiguous | Multiple exact matches or multiple similar alternatives without an exact match | Compare candidates and ask for an explicit choice |
| lost | No unique match or a missing or stale source | Check `success` and `error`, recompute stale dependencies, then resolve again |

A successful read can report ambiguity or loss. Only `found` has a
`selected` value. The original index is retained for audit. Matching
does not fall back to it. Each candidate gives its current label, local
geometry, world centre and available directions, match classification
and an opaque `choice` token. Similar candidates may share size and
orientation while differing in position. Candidates marked `different`
have the same geometric type and require deliberate review.

## Replace or cancel

Pass the exact `choice` of the reviewed candidate to
`reassign_geometry_reference` with the same `doc_name`, `obj_name`,
`reference` and `confirm=true`. The addon recomputes the token against
the current geometry and record. A changed candidate, stale token, wrong
type, missing confirmation or indistinguishable replacement fails.
Cancel by omitting the call or setting `confirm=false`. The latter returns
an error without a write. Successful replacements append the old and new
local selections, choice and reason to `record.history`.

Capture and reassignment use undo transactions and verify the selection
again after recompute. Persist the accepted state with an FCStd save.
The JSON property `McpGeometryReferences` belongs to the source object.
STEP export carries geometry only. If a reply is lost, check RPC status
and resolve the named reference to inspect its ID, selection and history.
Use `inspect_body` after a feature call. Avoid replaying an uncertain write.

## Scope and tolerances

- Supported selections are planes, cylinders, straight edges, circles,
  circular arcs and vertices. Faces must have line or circular boundaries.
- Centres and endpoints are local to the object. World coordinates include
  its global placement. Circle centres are geometric centres. Face centres
  are surface centroids.
- Matching compares local position, type and the applicable geometric
  properties, including radius, direction, area, wire count and unordered
  boundary geometry. Position and length tolerance is 10⁻⁶ mm, area
  tolerance 10⁻⁶ mm² and direction tolerance 10⁻⁸ on unit vectors.
- Changes to the selected geometry itself can require confirmation, even
  when a designer regards the feature as unchanged. Geometrically identical
  replacements at the same location cannot be distinguished by geometry
  alone. Use a separate revision when design intent changes.

See the [native replay cases](../tests/native/reference_scenario.py) and
[GUI checks](../scripts/check_freecad_gui.py) for examples.
