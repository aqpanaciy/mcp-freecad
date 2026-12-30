# Spatial assemblies

Use the FC-21 server and addon in trusted mode. The existing native shaft
solver is still available through `create_assembly`. Spatial trees have a
separate forward kinematics solver. It evaluates exact local datum frames
in parent order and writes the result to FreeCAD App::Part containers and
Part::Feature leaves. Each joint connects its parent frame to one child.
This supports open kinematic trees. Closed loops, arbitrary face mates,
force equilibrium and physical bearing performance are outside this model.

## Create and drive

Create an empty document called Demo. Pass these arguments to
`create_spatial_assembly`. All lengths are mm and angles are degrees.

```json
{
  "doc_name": "Demo",
  "nodes": [
    {
      "name": "Housing", "parent": "Root", "joint": "Fixed",
      "part": {"kind":"plate","sku":"BLOCK","revision":"1","width":40,"depth":40,"length":30,"bore":12}
    },
    {
      "name": "Rotor", "parent": "Root", "joint": "Revolute",
      "module":"RotorUnit", "position_mm":[0,0,-5]
    },
    {
      "name":"Shaft", "parent":"Rotor", "joint":"Fixed",
      "part":{"kind":"round","sku":"SHAFT","revision":"1","outer":10,"length":40,"bore":0}
    }
  ]
}
```

The shaft has 1 mm radial clearance and one rotational degree of freedom.
Use `drive_spatial_assembly` to rotate the entire assembly and turn the
rotor relative to its local datum in one transaction.

```json
{
  "doc_name":"Demo",
  "position_mm":[10,20,30],
  "rotation":[0,1,0,90],
  "drives":[{"id":"SetAngle","joint":"Rotor","rotation_deg":35}]
}
```

A drive sets an absolute coordinate. Omitted coordinates retain their
stored values. Use an empty drives array to move only the root. Root pose
is a rigid placement of the grounded system and adds no internal freedom.
Inspect the result using `inspect_assembly`. For this example the world
shaft origin is [5,20,30] and its axis points along +X.

## Tree and joint contract

- Supply 2–64 nodes in parent-first order with at least two solid leaves.
  Use unique ASCII identifiers of 1–63 characters starting with a letter
  or digit, then letters, digits, underscore, dot or hyphen. The reserved
  parent Root is the grounded frame. Only modules may have children.
- Each node needs name, parent, joint and exactly one of module or part.
  Repeat a module by listing another subtree with separate node names
  and the same module label. Each occurrence gets independent placements
  and instance IDs. Module labels describe occurrences without linking edits.
- Optional position_mm defaults to [0,0,0]. Optional rotation is
  [axisX,axisY,axisZ,angle] with a nonzero axis, default [0,0,1,0].
  Compose parent world transform, local datum and local joint motion in
  that order. Each joint starts at zero.

| Joint | Relative freedom | Drive field |
|---|---|---|
| Fixed | 0 | No movement permitted |
| Revolute | 1 rotation about local Z | rotation_deg |
| Slider | 1 translation along local Z | translation_mm |

Each command needs a unique id and the target node name in joint.
Two different settings for the same joint fail together with both IDs
in conflicts. The reported DOF count is the sum of independent joint
coordinates. A commanded position does not convert a free joint to Fixed.
No friction or contact constraint is inferred from the measured gaps.

## Geometry, pins and replacement

Embedded plate and round definitions require a SKU, revision, positive
length along +Z and bore diameter (zero for a solid). A plate is centred
in XY with width along X and depth along Y. A round needs an outer diameter.
The bore must be smaller than the outer diameter or both plate dimensions.
For embedded parts the BOM hash identifies the canonical JSON definition.

For catalog leaves pass the absolute `catalog_dir` for one [schema 2
catalog](catalog.md) and supply exactly the sku, revision and sha256 fields
from a selected `search_components` result as the part object. Geometry
and pins are embedded. The external directory is supplied at call time.
Use `replace_assembly_component` with the node name as component and a new
pin from the catalog. Replacement requires another revision of the same
SKU, kind, size and unit with unchanged mating dimensions (bore, outer,
flats and wall where applicable). A length change must also pass the
intersection check. The operation retains the instance ID and joint.
The report includes the recalculated gaps and updated BOM.

## Inspection, portability and recovery

- `inspect_assembly` checks the stored membership, identity, local solid
  and global poses without changing the model. `solve_assembly` reapplies
  the saved joint coordinates after opening a document. The solver return
  code is 0 on success and null for inspection. Poses are reported in world
  mm with rotation quaternions [x,y,z,w] and a world direction for local Z.
- `bom_tree` contains module occurrences with children and individual leaves.
  `bom` groups only leaves by SKU and revision, with quantity, material,
  digest and instance IDs. Mixing two digests for a single key fails.
- Each unordered solid pair reports minimum surface distance in mm and
  common volume in mm³. Volume over 0.0001 mm³ is penetration. Otherwise
  distance under 0.0000001 mm is contact. Contacts are reported and allowed.
  Interfering candidates are rejected with rejected_pairs and the last
  committed poses are retained if rollback succeeds.
- Save using `save_document_copy`. Move the document and catalog together.
  Reopen and solve, then call `audit_component_links` with the relocated
  directory. Audit checks external pins. Inspect separately for changes to
  the embedded shape. Embedded plate and round leaves have no external link.
- Check mutation_outcome. On partial_or_unknown inspect the actual document
  and instance IDs before retrying. Keep the last accepted file until a new
  copy has passed inspection. No assembly tool saves over the original file.
