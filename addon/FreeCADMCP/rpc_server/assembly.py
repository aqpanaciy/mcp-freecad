"""Native FreeCAD Assembly for a grounded shaft and revolute catalog components."""
from __future__ import annotations

import csv
import io
import itertools
import json
import math
from pathlib import Path
from typing import Any

from rpc_server import catalog
from rpc_server.measurements import _shape

PENETRATION_MM3 = 1e-4
LINEAR_MM = 1e-4


class JointError(ValueError):
    def __init__(self, message: str, *joints: str):
        self.joints = list(joints)
        super().__init__(f"{message}: {', '.join(joints)}")


def number(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Expected a finite offset in mm.")
    return float(value)


def specification(obj: Any) -> dict:
    item = json.loads(obj.CatalogSpec)
    if (item["sku"], item["revision"], item["sha256"]) != (
            obj.CatalogSKU, obj.CatalogRevision, obj.CatalogSHA256):
        raise ValueError(f"{obj.Name}: inconsistent catalog identity.")
    return item


def parts(doc: Any) -> dict:
    objects = {o.Name: o for o in doc.Objects if "CatalogInstance" in o.PropertiesList}
    if len(objects) < 2 or len({o.CatalogInstance for o in objects.values()}) != len(objects):
        raise ValueError("Expected distinct catalog instances.")
    for obj in objects.values():
        specification(obj)
        if obj.TypeId != "Part::Feature" or not obj.CatalogInstance:
            raise ValueError(f"Invalid component: {obj.Name}")
    return objects


def build(app: Any, doc: Any, objects: dict, shaft: Any, offsets: dict) -> None:
    import JointObject as joint_api
    assembly = doc.addObject("Assembly::AssemblyObject", "Assembly")
    group = assembly.newObject("Assembly::JointGroup", "Joints")
    for obj in objects.values():
        assembly.addObject(obj)
        z = offsets.get(obj.Name, 0)
        obj.Placement = app.Placement(app.Vector(0, 0, z), app.Rotation())
    ground = group.newObject("App::FeaturePython", "GroundShaft")
    joint_api.GroundedJoint(ground, shaft)
    if app.GuiUp:
        joint_api.ViewProviderGroundedJoint(ground.ViewObject)
    for name, z in offsets.items():
        joint = group.newObject("App::FeaturePython", "Mate_" + name)
        joint_api.Joint(joint, joint_api.JointTypes.index("Revolute"))
        # Explicit local datum frames avoid relying on generated face orientations.
        joint.Detach1 = joint.Detach2 = True
        joint.Reference1 = (shaft, ["Face1", "Face1"])
        joint.Reference2 = (objects[name], ["Face1", "Face1"])
        joint.Placement1 = app.Placement(app.Vector(0, 0, z), app.Rotation())
        joint.Placement2 = app.Placement()
        if app.GuiUp:
            joint_api.ViewProviderJoint(joint.ViewObject)


def constraints(doc: Any, objects: dict) -> tuple:
    assembly, group = doc.getObject("Assembly"), doc.getObject("Joints")
    if (assembly is None or assembly.TypeId != "Assembly::AssemblyObject" or group not in assembly.Group
            or set(o.Name for o in assembly.Group if o != group and o not in group.Group) != set(objects)):
        raise ValueError("Expected one managed shaft assembly with its original components.")
    grounds = [j for j in group.Group if hasattr(j, "ObjectToGround")]
    if len(grounds) != 1 or grounds[0].ObjectToGround not in objects.values():
        raise JointError("Missing or conflicting ground", "GroundShaft", *(j.Name for j in grounds))
    ground = grounds[0]
    shaft = ground.ObjectToGround
    if specification(shaft)["family"] != "shaft":
        raise JointError("Ground is not the shaft", ground.Name)
    mates = {}
    for j in group.Group:
        if j == ground:
            continue
        if (getattr(j, "JointType", None) != "Revolute" or not j.Reference1 or not j.Reference2
                or j.Reference1[0] != shaft or j.Reference2[0] not in objects.values()
                or j.Reference2[0] == shaft):
            raise JointError("Incompatible joint", ground.Name, j.Name)
        name = j.Reference2[0].Name
        if name in mates:
            raise JointError("Multiple mates for " + name, mates[name].Name, j.Name)
        mates[name] = j
    for name in objects.keys() - {shaft.Name} - mates.keys():
        raise JointError("Missing joint", "Mate_" + name)
    return assembly, ground, shaft, mates


def bom(objects: dict) -> tuple:
    rows = {}
    for obj in objects.values():
        spec = specification(obj)
        key = (obj.CatalogSKU, obj.CatalogRevision)
        row = rows.setdefault(key, dict(sku=key[0], revision=key[1], sha256=obj.CatalogSHA256,
                                        material=spec["material"], quantity=0, instances=[]))
        if row["sha256"] != obj.CatalogSHA256:
            raise ValueError(f"Distinct hashes for {key}")
        row["quantity"] += 1
        row["instances"].append(obj.CatalogInstance)
    ordered = [rows[k] for k in sorted(rows)]
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["sku", "revision", "quantity", "material", "sha256", "instances"])
    for row in ordered:
        writer.writerow([row["sku"], row["revision"], row["quantity"], row["material"],
                         row["sha256"], " ".join(row["instances"])])
    return ordered, output.getvalue()


def report(app: Any, doc: Any, objects: dict, code: int | None) -> dict:
    import Part
    assembly, ground, shaft, mates = constraints(doc, objects)
    shapes = {}
    instances, joints, pairs = [], [], []
    axis = app.Vector(0, 0, 1)
    if any("Invalid" in o.State for o in doc.Objects):
        raise JointError("Invalid assembly dependency", *(o.Name for o in doc.Objects if "Invalid" in o.State))
    if not shaft.Placement.isIdentity():
        raise JointError("Ground displaced", ground.Name)
    joints.append(dict(name=ground.Name, kind="Ground", component=shaft.Name, enabled=True, dof=0))
    for name, obj in objects.items():
        shape = _shape(doc, name, "world")
        if len(shape.Solids) != 1 or not shape.Solids[0].isClosed():
            raise ValueError(f"{name}: expected one closed solid.")
        shapes[name] = shape
        box = shape.optimalBoundingBox(False)
        radii = sorted(face.Surface.Radius for face in shape.Faces if isinstance(face.Surface, Part.Cylinder))
        dims = specification(obj)["dimensions"]
        expected = [dims["outer"]/2] if obj == shaft else [dims["bore"]/2, dims["outer"]/2]
        if len(radii) != len(expected) or math.dist(radii, expected) > LINEAR_MM:
            raise ValueError(f"{name}: catalog radii do not match geometry.")
        local = _shape(doc, name, "local")
        cylinders = [face.Surface for face in local.Faces if isinstance(face.Surface, Part.Cylinder)]
        if any(math.hypot(c.Center.x, c.Center.y) > LINEAR_MM or
               abs(c.Axis.z) < math.cos(math.radians(.001)) for c in cylinders):
            raise ValueError(f"{name}: off-axis catalog geometry.")
        bounds = local.optimalBoundingBox(False)
        xyz = [bounds.XMin, bounds.YMin, bounds.ZMin, bounds.XMax, bounds.YMax, bounds.ZMax]
        r = dims["outer"]/2
        volume = math.pi * (r**2 - (dims["bore"]/2)**2) * dims["length"]
        if (math.dist(xyz, [-r, -r, 0, r, r, dims["length"]]) > LINEAR_MM
                or not math.isclose(local.Volume, volume, rel_tol=1e-6)):
            raise ValueError(f"{name}: catalog dimensions do not match geometry.")
        instances.append(dict(object_name=name, instance=obj.CatalogInstance, sku=obj.CatalogSKU,
                              revision=obj.CatalogRevision, position_mm=list(obj.getGlobalPlacement().Base),
                              z_mm=[box.ZMin, box.ZMax], volume_mm3=shape.Volume))
        if obj == shaft:
            shaft_radius = radii[0]
            continue
        j = mates[name]
        offset = j.Placement1.Base.z
        if (j.EnableAngleMin or j.EnableAngleMax or not j.Detach1 or not j.Detach2 or not j.Placement2.isIdentity()
                or not j.Offset1.isIdentity() or not j.Offset2.isIdentity()
                or not j.Placement1.Rotation.isIdentity()
                or math.hypot(j.Placement1.Base.x, j.Placement1.Base.y) > LINEAR_MM):
            raise JointError("Unsupported datum frame", j.Name)
        delta = (obj.Placement.Base - j.Placement1.Base).Length
        tilt = obj.Placement.Rotation.multVec(axis).getAngle(axis)
        if not j.Suppressed and (delta > LINEAR_MM or tilt > math.radians(.001)):
            raise JointError("Unsatisfied joint", ground.Name, j.Name)
        joints.append(dict(name=j.Name, kind=j.JointType, component=name, enabled=not j.Suppressed,
                           offset_mm=offset, residual_mm=delta, dof=6 if j.Suppressed else 1))
    for left, right in itertools.combinations(objects, 2):
        a, b = shapes[left], shapes[right]
        volume = a.common(b).Volume
        distance = a.distToShape(b)[0]
        if not math.isfinite(volume) or not math.isfinite(distance) or volume < 0:
            raise ValueError(f"Cannot measure {left} / {right}")
        state = "penetration" if volume > PENETRATION_MM3 else "contact" if distance < 1e-7 else "clear"
        pair = dict(objects=[left, right], common_mm3=volume, distance_mm=distance, state=state)
        if shaft.Name in (left, right):
            other = right if left == shaft.Name else left
            radius = min(f.Surface.Radius for f in shapes[other].Faces if isinstance(f.Surface, Part.Cylinder))
            gap = radius - shaft_radius
            pair.update(radial_clearance_mm=gap, diametral_clearance_mm=2*gap)
            # Nominal diameters do not account for an eccentric or disengaged shaft.
            placement = objects[other].Placement
            if placement.Rotation.multVec(axis).getAngle(axis) < 1e-8:
                eccentricity = math.hypot(placement.Base.x, placement.Base.y)
                pair["axis_distance_mm"] = eccentricity
                shaft_length = specification(shaft)["dimensions"]["length"]
                ring_length = specification(objects[other])["dimensions"]["length"]
                if (eccentricity < radius and placement.Base.z < shaft_length
                        and placement.Base.z + ring_length > 0):
                    pair["minimum_radial_gap_mm"] = gap - eccentricity
        pairs.append(pair)
    rows, csv_text = bom(objects)
    return dict(instances=instances, joints=joints, pairs=pairs, bom=rows, bom_csv=csv_text,
                solver=dict(engine="Assembly::AssemblyObject", return_code=code,
                            dof=sum(j["dof"] for j in joints), conflicts=[]),
                interference_free=not any(p["state"] == "penetration" for p in pairs))


def replacement(roots: tuple[Path, ...], opts: dict, obj: Any) -> tuple:
    root = catalog.directory(opts["catalog_dir"], roots)
    item = next((i for i in catalog.manifest(root)
                 if i["sku"] == opts["sku"] and i["revision"] == opts["revision"]), None)
    if not item:
        raise ValueError("Replacement revision not found.")
    old = specification(obj)
    if any(item[k] != old[k] for k in ("family", "dimensions", "unit", "mates")):
        raise ValueError("Incompatible replacement dimensions or mating datums.")
    return item, catalog.component(root, item, opts["sha256"])


def replace(obj: Any, item: dict, shape: Any) -> None:
    placement = obj.Placement
    obj.Shape = shape
    obj.Placement = placement
    obj.CatalogSKU = item["sku"]
    obj.CatalogRevision = item["revision"]
    obj.CatalogSHA256 = item["sha256"]
    obj.CatalogSpec = json.dumps(item, sort_keys=True)
    obj.Label = f"{item['sku']} r{item['revision']}"

def snapshot(doc: Any, objects: dict) -> tuple:
    return ([o.Name for o in doc.Objects],
            [(o.CatalogInstance, o.CatalogSpec, o.Label, list(o.Placement.Base), list(o.Placement.Rotation.Q),
              o.Shape.Volume) for o in objects.values()],
            [(j.Name, j.Suppressed, list(j.Placement1.Base)) for j in doc.Objects if hasattr(j, "JointType")])


def assembly_operation(app: Any, gui: Any, roots: tuple[Path, ...], operation: str, opts: dict) -> dict:
    result = dict(success=False, mutation_outcome="not_started")
    try:
        doc = app.listDocuments()[opts["doc_name"]]
        if operation in ("spatial_create", "spatial_drive") or hasattr(doc.getObject("SpatialRoot"), "SpatialRecipe"):
            from rpc_server.spatial import execute
            return execute(app, gui, roots, operation, opts)
        import Assembly  # noqa: F401
        docs = app.listDocuments()
        doc = docs[opts["doc_name"]]
        objects = parts(doc)
        if operation == "inspect":
            result.update(report(app, doc, objects, None), success=True)
            return result
        if not doc.UndoMode or any(d.HasPendingTransaction or (gui and gui.getDocument(n).getInEdit() is not None)
                                   for n, d in docs.items()):
            raise ValueError("Enable undo and finish pending edits and transactions.")
        if operation == "create":
            shaft = objects[opts["shaft"]]
            offsets = {name: number(z) for name, z in opts["offsets_mm"].items()}
            if (set(offsets) != objects.keys()-{shaft.Name} or len(doc.Objects) != len(objects)
                    or specification(shaft)["family"] != "shaft"):
                raise ValueError("Supply one offset for each other catalog part in an unassembled document.")
        else:
            assembly, ground, shaft, mates = constraints(doc, objects)
            if operation == "joint":
                joint = mates[opts["component"]]
                enabled = opts["enabled"]
                radial = number(opts["radial_mm"])
                z = joint.Placement1.Base.z if opts.get("offset_mm") is None else number(opts["offset_mm"])
                if type(enabled) is not bool or (enabled and radial != 0):
                    raise JointError("Radial displacement conflicts with coaxiality", joint.Name)
            elif operation == "replace":
                target = objects[opts["component"]]
                item, shape = replacement(roots, opts, target)
            elif operation != "solve":
                raise ValueError("Unknown assembly operation.")
        before = snapshot(doc, objects)
        doc.openTransaction("MCP assembly " + operation)
        result["mutation_outcome"] = "partial_or_unknown"
        try:
            if operation == "create":
                build(app, doc, objects, shaft, offsets)
            elif operation == "joint":
                joint.Suppressed = True
                joint.Placement1 = app.Placement(app.Vector(0, 0, z), app.Rotation())
                obj = objects[opts["component"]]
                obj.Placement = app.Placement(app.Vector(radial, 0, z), obj.Placement.Rotation)
                joint.Suppressed = not enabled
            elif operation == "replace":
                replace(target, item, shape)
            assembly, ground, shaft, mates = constraints(doc, objects)
            doc.recompute()
            code = assembly.solve()
            doc.recompute()
            if code != 0 or any("Invalid" in o.State for o in doc.Objects):
                raise JointError(f"Assembly solve failed ({code})", ground.Name,
                                 *(j.Name for j in mates.values() if not j.Suppressed))
            after = report(app, doc, objects, code)
            if operation == "joint" and not enabled:
                if math.dist([radial, 0, z], list(obj.Placement.Base)) > LINEAR_MM:
                    raise JointError("Suppressed component did not reach requested position", joint.Name)
            if operation == "replace" and not after["interference_free"]:
                raise ValueError("Replacement would leave interference.")
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Transaction remains open.")
        except Exception:
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            if not doc.HasPendingTransaction and snapshot(doc, objects) == before:
                result["mutation_outcome"] = "rolled_back"
            raise
        result.update(after, success=True, mutation_outcome="committed")
    except Exception as exc:
        result.update(code="ASSEMBLY_ERROR", error=str(exc), conflicts=getattr(exc, "joints", []))
    return result
