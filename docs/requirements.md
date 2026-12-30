# Geometry requirements

Call `verify_requirements` with an absolute project path, 1–256 requirements
and an optional positive reader timeout in seconds (default 60). The server
uses the local addon's trusted project roots. Restricted mode hides this tool.
Only open files you trust. A separate FreeCADCmd process isolates crashes
but does not sandbox file contents. No GUI document or source file is edited.
The existing `validate_geometry` plate contract is unchanged.

Example for a flange exported as STEP (replace the path):

```json
{
  "path": "/projects/flange.step",
  "requirements": [
    {"id":"width","object":"$model","frame":"world","quantity":"size_x","expected":100,"unit":"mm","tolerance":0.001,"required":true},
    {"id":"count","object":"$model","frame":"world","quantity":"holes","expected":7,"unit":"count","tolerance":0,"required":true},
    {"id":"left","object":"$model","frame":"world","quantity":"hole_x","index":1,"expected":-35,"unit":"mm","tolerance":0.001,"required":true},
    {"id":"angle","object":"$model","frame":"world","quantity":"hole_angle","index":1,"expected":0,"unit":"deg","tolerance":0.01,"required":true},
    {"id":"stock","object":"$model","frame":"world","quantity":"volume","expected":68455.3039217216,"unit":"mm3","relative":true,"tolerance":0.000001,"required":true}
  ]
}
```

All examples use unique IDs. At least one row must be mandatory. Use world
coordinates and `$model` for the whole imported shape. For FCStd, you can
also name a top-level Part Design Body by internal name. A body selection
ignores other bodies. Include a whole-model solids check to detect extras.
The native reader supports standalone bodies and simple Part features
(Feature, Box, Cylinder, Sphere, Cone). Nested parts and links are unsupported.

| Quantity | Unit | Meaning |
|---|---|---|
| size_x, size_y, size_z | mm | Axis-aligned bounding box spans |
| solids, holes | count | Closed solids or complete inward cylindrical walls |
| volume | mm3 | Shape volume |
| axis_x, axis_y, axis_angle | mm or deg | Outer cylindrical wall axis, selected by index |
| hole_x, hole_y, hole_angle, diameter | mm or deg | Inner cylindrical wall, selected by index |
| distance | mm | XY distance between two Z-parallel hole axes, using index and other |
| tree | exact | Ordered array of Body group entries such as `Disk:PartDesign::Pad` |
| tip | exact | Internal name of the Body Tip |
| solver | exact | Expect true for nonempty sketches that solve without reported constraint errors. Remaining degrees of freedom are allowed |
| resized_volume | mm3 | Result after changing a length on the disposable copy and recomputing |

Cylinder axes use the point nearest the origin and the unsigned angle from
the Z axis in degrees (0–90). Each list is sorted by X, Y, diameter, angle
rounded to seven decimal places. Indices start at 1. Use coordinates together
with diameters to guard against reordering. The reader counts full 360°
cylindrical faces. A stepped bore can contribute multiple walls. Blind and
through holes are not distinguished. Split cylinders and noncircular bores
are outside this contract.

History rows require the Body name. Exact checks use zero tolerance and
deviation 0 for equality or 1 for mismatch. For a resize probe supply a
positive `value_mm` and `parameter` such as `Disk.Length` for a Pad or
`McpParameters.Mcp_Journal` for a named length. The reader checks a volume
change, unchanged Tip, recalculation and recovery of the original volume.
The STEP reader imports geometry directly. No history is inferred.

The server checks the source SHA-256 before and after the read. The reader
receives only selectors and probe inputs. Numeric checks use absolute
deviation ≤ tolerance. With `relative:true`, the absolute limit is
`abs(expected) * tolerance`. An expectation of zero therefore requires
an exact zero. Use absolute tolerance for near-zero values.

Each check echoes the request and adds actual, deviation, limit and verdict
(pass, fail or unsupported). Unsupported quantities and absent selections
have null actual and deviation. A mandatory failure or unsupported row
returns rejected. Optional failures appear in warnings by ID. Invalid
requests, unreadable files, incomplete results, crashes and timeouts return
incomplete. Only accepted is a success. The response includes FreeCAD and
Open CASCADE versions when measurement completes. Correct the input or
retry a failed read without changing the model.
