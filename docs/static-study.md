# Linear static studies on a selected solid

FC-22 adds three trusted tools on the existing RPC 21 study channel. Install
the server and addon from the same commit. Restricted mode hides all three
tools and rejects direct study calls. These studies leave the document
unchanged. They do write files into a new subdirectory of an existing
absolute project directory.

## Before running a study

Use one recomputed top-level solid, such as a PartDesign Body. The fixed and
loaded ends must each be a single planar face at opposite extrema of one
global axis. Choose global millimetres, newtons and MPa. Supported physics
is small-displacement, isotropic linear elasticity with a uniform end load.
Contact, plasticity, dynamics and strength certification are outside this model.

The addon uses CalculiX (ccx) and Gmsh from FreeCAD's bin directory.
Check that both executables start. On the tested Windows 26.3 installation
the bundled Gmsh exited with 0xC0000142 at startup. We used Gmsh 4.15.0
from FreeCAD 1.1.4 with 26.3's own CalculiX 2.23. To select a compatible
Gmsh, set `FREECAD_STATIC_GMSH` to the absolute path of a trusted Gmsh
executable in the environment that launches FreeCAD. Restart FreeCAD.
The MCP request cannot supply a command or a solver deck.

## Example request

Create a 200 × 10 × 10 mm box at the origin in document Beam. Replace
the example path with an existing directory under a configured root.
Call `start_static_study` with these arguments.

```json
{
  "run_id": "B1-01",
  "doc_name": "Beam",
  "obj_name": "Box",
  "output_dir": "C:/models/studies",
  "timeout_s": 120,
  "spec": {
    "analysis": "linear_static",
    "revision": "B1-01",
    "material": {"young_mpa": 200000, "poisson": 0.3},
    "support": "clamp",
    "fixed_face": "X_MIN",
    "loaded_face": "X_MAX",
    "load": "-10 N Z",
    "sizes_mm": [6, 4, 3]
  }
}
```

- Use a unique run ID of 1–64 ASCII letters, digits, underscores or hyphens.
  The timeout of 1–600 seconds covers all three levels together.
- The model revision is a caller label. The addon hashes the selected
  solid's BREP snapshot. A saved FCStd container has its own file hash.
- Choose X, Y or Z. The support at the minimum plane can be `clamp`
  (all translations) or `axial` (normal roller with three additional
  scalar constraints to remove in-plane rigid motion). The latter allows
  lateral contraction and requires axial force.
- The load is a signed total force, e.g. `1000 N X`. Three strictly
  decreasing mesh size targets are required. The optional `control_mm`
  is a global [x,y,z] vertex on the loaded end. Without it, the reported
  displacement is the arithmetic mean over all loaded end nodes. The
  component follows the load axis and keeps its global sign.
- Missing material, invalid support, missing restraint, incompatible force
  units, invalid mesh and unsupported analysis return `INVALID_MATERIAL`,
  `INVALID_SUPPORT`, `UNRESTRAINED`, `INVALID_LOAD`, `INVALID_MESH` and
  `UNSUPPORTED_ANALYSIS` respectively. A missing executable returns
  `MISSING_SOLVER` or `MISSING_MESHER`. A meshing failure is reported
  as `INVALID_MESH`. Check gmsh.log for process errors.

Poll `inspect_static_study` with the run ID and the **current** spec,
including after a lost start response. One FC-22 job can run per listener.
An overlapping start returns BUSY. IDs cannot be reused on this listener.
After a restart, inspect the saved files before starting another job.
Only the latest run is available for live inspection. Changed inputs,
geometry, missing or modified report, deck, mesh include or result fields
invalidate a completed result with STALE_RESULT. Historical files remain
snapshots. Use `cancel_static_study` with run_id and poll if cancelling.
CANCELLED, TIMEOUT and SOLVER_ERROR are terminal failures. An output folder
or an intermediate mesh alone does not establish success.

## Interpreting a completed study

The directory contains model.brep, inputs.json and an atomically published
report.json. Each numbered folder contains solid.geo, solid.msh, mesh.inc,
solid.inp, logs, solid.dat (TIP displacements, ROOT forces and integration
point stresses) and solid.frd (nodal fields). Paths in each level are
relative to the study directory. To repeat a solve, run `ccx -i solid`
in a **copy** of a numbered folder.

Gmsh uses straight-sided C3D10 tetrahedra with curvature sizing. Circle targets rise from 8 to 10 to 12 points per turn across the three levels. A level
is rejected above 80,000 nodes or if either end's triangulated area differs
by more than 2% from the source. Uniform traction is integrated on each
quadratic triangle, giving equal loads at its three midside nodes.
`interior_axial_mpa` is the unweighted mean of axial integration point
stresses in elements whose centroids lie in the middle half of the span.
It is a diagnostic for uniform tension. It is not a peak stress estimate.

Check `suitable_for_comparison` and `reasons` even on completed jobs.
Acceptance requires increasing element counts, at most 2% change relative
to the final displacement and a vector force residual at most 1% of the
applied load at every level. Zero final displacement leaves the ratio
undefined. These checks do not establish physical validity or local stress
convergence. Check mesh resolution and the small-displacement assumption
independently.

The [GUI cases](../tests/native/static_cases.py) cover B1, twice its load,
a 100 × 10 × 10 mm tension bar B2, a drilled bracket and a deliberately
unreliable short specimen. The bracket is extruded 22 mm along Z. For
10,000 N axial tension with free lateral contraction, the independent
solution at (40,10,22) is FL/(EA), about 0.00116566 mm using the drawing
area 943.67423 mm². The bracket check excludes singular peak stresses.
