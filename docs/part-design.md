# Parametric Part Design

Use `set_part_design_feature` in trusted mode with a matching RPC 21 pair.
RPC 20 supports explicit indices. With RPC 21, supply a [named reference](geometry-references.md) in place of `index` for Chamfer, Fillet or Thickness.
Pass an open document's internal `doc_name`, a unique feature `name`, a
`kind` from the table and optionally the target `body` (default `Body`).
Pad, Revolution, Loft and Sweep can start a new body. Other operations
require a valid body with a Tip. Keep managed plate bodies on the
[plate workflow](plate-revisions.md).

## Inputs

Use distinct, unused [sketches](sketch-curves.md) by internal name. A successful
operation moves them into the body. Profiles must be closed and valid.
Place them in body-local coordinates before the call. Lengths are positive
millimetres, axes are X, Y or Z and planes are XY, XZ or YZ through the body origin.

| kind | Additional arguments | Behaviour |
|---|---|---|
| Pad | profile, size_mm | Extrude along the profile normal |
| Pocket | profile, optional size_mm | Cut against the normal, through all by default |
| Revolution | profile, axis | Full turn |
| Groove | profile, axis | Full subtractive turn |
| Hole | profile, size_mm | Circular guides, through all, diameter in mm |
| Mirror | source, plane | Mirror one feature |
| PolarPattern | source, axis, count | Full circle, count includes the original |
| LinearPattern | source, axis, count, pitch_mm | Total length equals pitch times (count − 1) |
| Chamfer | index, size_mm | One-based edge of the current Tip, equal setback |
| Fillet | index, size_mm | One-based edge of the current Tip, radius |
| Thickness | index, size_mm | Open the selected one-based face and offset inward |
| Loft | profile, section | Add material between two sections |
| Sweep | profile, path | Add material along one continuous sketch path |

Use a Pad, Pocket, Hole, Revolution or Groove as the source in the same body.
Counts range from 2 to 360. Use full, non-overlapping copies. The server
checks material change against the source volume difference to detect
clipped or missing copies. This check alone does not establish feature locations.

## Example

In an empty document called Demo, send each row as a separate tool call in order.

| Tool | Arguments |
|---|---|
| create_sketch | `{"doc_name":"Demo","name":"Rim","circles":[[0,0,50],[0,0,15]]}` |
| set_part_design_feature | `{"doc_name":"Demo","name":"Disk","kind":"Pad","profile":"Rim","size_mm":10}` |
| create_sketch | `{"doc_name":"Demo","name":"Pilot","circles":[[35,0,4]],"offset_mm":[0,0,15]}` |
| set_part_design_feature | `{"doc_name":"Demo","name":"Bolt","kind":"Hole","profile":"Pilot","size_mm":8}` |
| set_part_design_feature | `{"doc_name":"Demo","name":"Bolts","kind":"PolarPattern","source":"Bolt","axis":"Z","count":6}` |
| set_part_design_feature | `{"doc_name":"Demo","name":"Disk","kind":"Pad","resize":true,"size_mm":12}` |

The Tip stays Bolts after resizing Disk. Volume changes from 21790π to
26148π mm³. For more cases see [the executable examples](../tests/native/feature_cases.py).

## Editing and recovery

Set `resize=true` with the same body, feature name, kind and a new `size_mm`
only for Pad, Pocket, Hole, Chamfer, Fillet or Thickness. Resizing a through
Pocket changes it to a finite depth. Reusing an existing name in create mode
fails. Expressions should be edited at their source.

Results include `feature`, `parents`, `tip`, `recomputed`, feature tree and
`volume_mm3`. Recheck indices after geometry changes. When a Pad changes
height, the addon can repair missing references on a chain of single-edge
dress-ups on straight vertical edges spanning z=0 to the pad height.
It requires a unique XY match and reports `repaired_edges`. Other edge
references depend on FreeCAD's native mapping.

For a failed call check `error` and `mutation_outcome`. A preflight rejection
is `not_started`. A verified transaction rollback is `rolled_back`.
For `partial_or_unknown` or a lost response check RPC status, list objects
and use `inspect_body` to verify the feature, parents, dimensions and Tip
before retrying. Keep an accepted FCStd copy for recovery.
