# Curves and solver diagnostics

Use matching RPC 21 (or FC-16/17 RPC 19/20) server and addon builds in trusted mode. Open a document
called `Demo`. Pass the following arguments to `create_sketch` to create a
slot with a construction centreline.

```json
{
  "doc_name": "Demo", "name": "Slot", "plane": "XY",
  "lines": [[0,-5,30,-5], [30,5,0,5], [0,0,30,0]],
  "construction": [2],
  "arcs": [[30,0,5,-90,180], [0,0,5,90,180]],
  "require_closed": true
}
```

Inspect with `inspect_sketch` and `{"doc_name":"Demo","name":"Slot"}`.
Expect one contour and 378.539816 mm². The slot can have free degrees of
freedom even though its profile is closed.

## Input and readback

Lengths are millimetres. Angles are counterclockwise in degrees from the
local positive X axis. Geometry indices start at zero in the following order.

| Array | One entry |
| --- | --- |
| lines | [x1, y1, x2, y2] |
| circles | [cx, cy, radius] |
| arcs | [cx, cy, radius, start, sweep] with 0 < sweep < 360 |
| ellipses | [cx, cy, major radius, minor radius, angle] with major > minor > 0 |
| bsplines | 4–64 [x, y] control points for an open clamped cubic with uniform knot spacing. Adjacent poles and the two ends must be distinct. |

Radii must be positive. Use `construction` for indices excluded from the
profile. Add the optional world translation `offset_mm` (three numbers)
to (u,v,0), (u,0,v) or (0,u,v) for XY, XZ or YZ respectively.
For example, create a draft with these arguments.

```json
{
  "doc_name":"Demo", "name":"Curves", "plane":"YZ", "offset_mm":[7,-3,11],
  "arcs":[[3,2,5,0,90]], "ellipses":[[25,10,8,3,30]],
  "bsplines":[[[0,0],[4,12],[12,8],[16,0]]]
}
```

Inspect drafts with `require_closed=false`. Each geometry entry gives its
current `index`, FreeCAD `geometry_id`, local data and transformed `world`
data. Spline samples use normalized parameter values 0, ¼, ½, ¾ and 1.
Directions use rotation only. The arc starts at world (7,5,13).

## Dimensions and recovery

For a circle or circular arc at index 0, call `add_sketch_constraint` with
`{"doc_name":"Demo","name":"Curves","kind":"Radius","first":0,"parameter":"Bore"}`
after defining a positive [named length](named-parameters.md) called Bore.
DistanceX, DistanceY, Diameter and Radius accept a length reference in place
of `value_mm`. Read the updated sketch after changing a dimension.

* Check `solver_state` and `dof` separately from `closed_profile`.
  Healthy states are `under_constrained` and `fully_constrained`.
  For `conflict` or `redundant`, match `conflicts` or `redundant` to the
  one-based constraint `number`. The API uses zero-based `index` for editing.
  For `invalid`, inspect stale dependencies and recompute before retrying.
* Creation accepts drafts by default. Set `require_closed=true` to roll back
  an open or self-intersecting sketch. Inspection defaults to this stricter
  check and can return `INVALID_SKETCH` with diagnostics. Pad and Pocket
  require `solid_ready`. Further solid modelling checks still apply.
* Invalid input can fail before editing. A solver rejection during editing
  returns diagnostics for the attempted change. Check `mutation_outcome`
  for rollback. After a lost reply, list objects and inspect the sketch,
  constraints and expressions before deciding whether to repeat a write.
