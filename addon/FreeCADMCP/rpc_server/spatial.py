"""Forward kinematics for ordered, open trees of rigid FreeCAD parts."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
from typing import Any
from uuid import uuid4

from rpc_server import catalog
from rpc_server.assembly import LINEAR_MM, PENETRATION_MM3, JointError, number
from rpc_server.measurements import _shape

ROOT = "Root"
DEFAULT_ROTATION = [0, 0, 1, 0]
ZERO = [0, 0, 0]


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", value
    ):
        raise ValueError("Expected a short catalog or joint identifier.")
    return value


def vector(values: Any, size: int) -> list:
    if not isinstance(values, list) or len(values) != size:
        raise ValueError(f"Expected {size} coordinates.")
    return [number(x) for x in values]


def frame(app: Any, row: dict) -> Any:
    axis = vector(row.get("rotation", DEFAULT_ROTATION), 4)
    if math.hypot(*axis[:3]) < 1e-10:
        raise ValueError("Rotation axis must be nonzero.")
    origin = vector(row.get("position_mm", ZERO), 3)
    return app.Placement(
        app.Vector(*origin), app.Rotation(app.Vector(*axis[:3]), axis[3])
    )


def joint_pose(app: Any, row: dict) -> Any:
    offset = frame(app, row)
    value = number(row.get("value", 0))
    if row["joint"] == "Slider":
        return offset.multiply(app.Placement(app.Vector(0, 0, value), app.Rotation()))
    if row["joint"] == "Revolute":
        return offset.multiply(
            app.Placement(app.Vector(), app.Rotation(app.Vector(0, 0, 1), value))
        )
    if value or row["joint"] != "Fixed":
        raise JointError("Invalid fixed joint", row["name"])
    return offset


def inputs(nodes: list) -> None:
    if not isinstance(nodes, list) or not 2 <= len(nodes) <= 64:
        raise ValueError("Expected 2 to 64 nodes.")
    groups = {ROOT}
    names = {ROOT}
    count = 0
    for row in nodes:
        name = identifier(row["name"])
        if name in names or row["parent"] not in groups:
            raise JointError("Duplicate name or unknown parent", name)
        if set(row) - {
            "name",
            "parent",
            "joint",
            "position_mm",
            "rotation",
            "part",
            "module",
        }:
            raise ValueError("Unexpected node field.")
        if row["joint"] not in ("Fixed", "Slider", "Revolute"):
            raise JointError("Unknown joint", name)
        if ("module" in row) == ("part" in row):
            raise ValueError("Specify exactly one module or part per node.")
        if "module" in row:
            identifier(row["module"])
            groups.add(name)
        else:
            count += 1
        names.add(name)
    if count < 2 or groups - {r["parent"] for r in nodes}:
        raise ValueError("Expected at least two leaves and no empty modules.")


def drive(rows: list, commands: list) -> None:
    if not isinstance(commands, list):
        raise TypeError("Expected a list of drives.")
    by_name = {r["name"]: r for r in rows}
    previous = {}
    values = {}
    labels = set()
    for cmd in commands:
        label = identifier(cmd["id"])
        target = identifier(cmd["joint"])
        if label in labels or target not in by_name:
            raise JointError("Unknown joint or duplicate drive", target, label)
        labels.add(label)
        row = by_name[target]
        key = {"Slider": "translation_mm", "Revolute": "rotation_deg"}.get(row["joint"])
        if key is None or set(cmd) != {"id", "joint", key}:
            raise JointError("Motion forbidden", target, label)
        value = number(cmd[key])
        if target in previous and value != values[target]:
            raise JointError("Inconsistent drives", target, previous[target], label)
        previous[target] = label
        values[target] = value
    for name, value in values.items():
        by_name[name]["value"] = value


def custom(spec: dict) -> Any:
    import FreeCAD as App
    import Part

    kind = spec["kind"]
    required = {"sku", "revision", "length", "bore", "kind"}
    if kind not in ("plate", "round") or set(spec) != required | (
        {"width", "depth"} if kind == "plate" else {"outer"}
    ):
        raise ValueError("Expected a plate or round specification.")
    identifier(spec["sku"])
    identifier(spec["revision"])
    length = number(spec["length"])
    bore = number(spec["bore"])
    if length <= 0 or bore < 0:
        raise ValueError("Invalid length or bore.")
    if kind == "plate":
        x, y = number(spec["width"]), number(spec["depth"])
        if min(x, y) <= bore:
            raise ValueError("Invalid plate.")
        solid = Part.makeBox(x, y, length, App.Vector(-x / 2, -y / 2, 0))
    else:
        diameter = number(spec["outer"])
        if diameter <= bore:
            raise ValueError("Invalid diameter.")
        solid = Part.makeCylinder(diameter / 2, length)
    return solid.cut(Part.makeCylinder(bore / 2, length)) if bore else solid


def resolve(root: Any, spec: dict) -> tuple:
    if "sha256" not in spec:
        shape = custom(spec)
        digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
        return dict(
            spec, sha256=digest, material="unspecified", source="embedded"
        ), shape
    if set(spec) != {"sku", "revision", "sha256"} or root is None:
        raise ValueError("Supply a catalog and a complete revision pin.")
    item = next(
        (i for i in catalog.manifest(root) if all(i[k] == v for k, v in spec.items())),
        None,
    )
    if not item or "kind" not in item:
        raise ValueError("Missing or modified schema 2 part.")
    return item, catalog.component(root, item, spec["sha256"])


def store(obj: Any, prop: str, value: str) -> None:
    obj.addProperty("App::PropertyString", prop, "Spatial")
    setattr(obj, prop, value)
    obj.setEditorMode(prop, 1)


def build(doc: Any, nodes: list, prepared: dict) -> dict:
    root = doc.addObject("App::Part", "SpatialRoot")
    store(root, "SpatialRecipe", "")
    objects = {ROOT: root}
    for r in nodes:
        name = r["name"]
        obj = (
            doc.addObject("App::Part", "Module")
            if "module" in r
            else doc.addObject("Part::Feature", "Leaf")
        )
        objects[r["parent"]].addObject(obj)
        objects[name] = obj
        obj.Label = name
        r["object_name"] = obj.Name
        r["instance"] = uuid4().hex
        store(obj, "SpatialInstance", r["instance"])
        if name in prepared:
            item, shape = prepared[name]
            obj.Shape = shape
            if "file" in item:
                for k, v in (
                    ("Instance", r["instance"]),
                    ("SKU", item["sku"]),
                    ("Revision", item["revision"]),
                    ("SHA256", item["sha256"]),
                    ("Spec", json.dumps(item, sort_keys=True)),
                ):
                    store(obj, "Catalog" + k, v)
            r["part"] = item
    return {"nodes": nodes, "pose": {}}


def check_leaf(obj: Any, item: dict) -> None:
    from rpc_server import catalog_v2
    from rpc_server.measurements import _only_solids

    spec = {k: v for k, v in item.items() if k not in ("file", "sha256")}
    if "file" in item:
        catalog_v2.validate_spec(spec)
        reference = catalog_v2.geometry(spec)
    else:
        spec.pop("source")
        spec.pop("material")
        if (
            hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
            != item["sha256"]
        ):
            raise ValueError("Embedded specification changed.")
        reference = custom(spec)
    actual = _shape(obj.Document, obj.Name, "local")
    if (
        not _only_solids(actual)
        or len(actual.Solids) != 1
        or not actual.Solids[0].isClosed()
        or abs(actual.Volume - reference.Volume) > 1e-6
        or actual.cut(reference).Volume > 1e-6
        or reference.cut(actual).Volume > 1e-6
    ):
        raise ValueError(f"{obj.Name}: shape differs from its spatial specification.")


def check_tree(doc: Any, recipe: dict) -> dict:
    inputs(
        [
            {
                k: v
                for k, v in r.items()
                if k not in ("value", "object_name", "instance")
            }
            for r in recipe["nodes"]
        ]
    )
    objects = {ROOT: doc.SpatialRoot}
    ids = set()
    for row in recipe["nodes"]:
        obj = doc.getObject(row["object_name"])
        if (
            obj is None
            or obj.SpatialInstance != row["instance"]
            or obj.SpatialInstance in ids
            or obj.getParentGeoFeatureGroup() != objects[row["parent"]]
            or obj.TypeId != ("App::Part" if "module" in row else "Part::Feature")
        ):
            raise ValueError("Assembly membership or identity changed.")
        ids.add(obj.SpatialInstance)
        objects[row["name"]] = obj
        item = row.get("part", {})
        if "file" in item and (
            obj.CatalogInstance != obj.SpatialInstance
            or json.loads(obj.CatalogSpec) != item
            or (obj.CatalogSKU, obj.CatalogRevision, obj.CatalogSHA256)
            != (item["sku"], item["revision"], item["sha256"])
        ):
            raise ValueError("Catalog identity changed.")
        if "part" in row:
            check_leaf(obj, item)
    if doc.SpatialRoot.getParentGeoFeatureGroup() or any(
        o not in objects.values()
        and o.TypeId not in ("App::Origin", "App::Point", "App::Line", "App::Plane")
        for o in doc.Objects
    ):
        raise ValueError("Unmanaged assembly member.")
    return objects


def solve(app: Any, doc: Any, recipe: dict, write: bool, objects: dict) -> dict:
    frames = {ROOT: frame(app, recipe["pose"])}
    if write:
        doc.SpatialRoot.Placement = frames[ROOT]
    for r in recipe["nodes"]:
        placement = joint_pose(app, r)
        frames[r["name"]] = frames[r["parent"]].multiply(placement)
        if write:
            objects[r["name"]].Placement = placement
    if write:
        doc.SpatialRoot.SpatialRecipe = json.dumps(recipe, sort_keys=True)
        doc.recompute()
    if any("Invalid" in o.State for o in doc.Objects):
        raise ValueError("Invalid assembly dependency.")
    for name, obj in objects.items():
        delta = frames[name].inverse().multiply(obj.getGlobalPlacement())
        if delta.Base.Length > LINEAR_MM or min(
            delta.Rotation.Angle, abs(math.tau - delta.Rotation.Angle)
        ) > math.radians(0.001):
            raise JointError("Unsatisfied placement", name)
    return report(app, doc, objects, recipe, write)


def report(app: Any, doc: Any, objects: dict, recipe: dict, write: bool) -> dict:
    joints = []
    shapes = {}
    instances = []
    flat = {}
    tree = {ROOT: []}
    for r in recipe["nodes"]:
        name = r["name"]
        obj = objects[name]
        pose = obj.getGlobalPlacement()
        kind = r["joint"]
        joints.append(
            {
                "name": name,
                "parent": r["parent"],
                "kind": kind,
                "dof": int(kind != "Fixed"),
                "value": r.get("value", 0),
                "axis": list(pose.Rotation.multVec(app.Vector(0, 0, 1))),
                "position_mm": list(pose.Base),
                "quaternion": list(pose.Rotation.Q),
            }
        )
        node = {
            "name": name,
            "object_name": obj.Name,
            "instance": obj.SpatialInstance,
            "quantity": 1,
        }
        tree[r["parent"]].append(node)
        if "module" in r:
            tree[name] = []
            node.update(module=r["module"], children=tree[name])
            continue
        shape = _shape(doc, obj.Name, "world")
        if (
            len(shape.Solids) != 1
            or not shape.Solids[0].isClosed()
            or shape.Volume <= 0
        ):
            raise ValueError("Invalid spatial component.")
        shapes[name] = shape
        item = r["part"]
        spec = {k: item[k] for k in ("sku", "revision", "sha256", "material")}
        node.update(spec)
        instances.append(dict(node, parent=r["parent"], volume_mm3=shape.Volume))
        key = item["sku"], item["revision"]
        entry = flat.setdefault(key, dict(spec, quantity=0, instances=[]))
        if entry["sha256"] != spec["sha256"]:
            raise ValueError("Inconsistent revision identity.")
        entry["quantity"] += 1
        entry["instances"].append(obj.SpatialInstance)
    pairs = []
    for left, right in itertools.combinations(shapes, 2):
        a, b = shapes[left], shapes[right]
        volume = a.common(b).Volume
        distance = a.distToShape(b)[0]
        if (
            not math.isfinite(volume)
            or not math.isfinite(distance)
            or volume < 0
            or distance < 0
        ):
            raise ValueError("Invalid pair measurement.")
        state = (
            "penetration"
            if volume > PENETRATION_MM3
            else "contact"
            if distance < 1e-7
            else "clear"
        )
        pairs.append(
            {
                "objects": [left, right],
                "common_mm3": volume,
                "distance_mm": distance,
                "state": state,
            }
        )
    return {
        "instances": instances,
        "joints": joints,
        "pairs": pairs,
        "bom": [flat[k] for k in sorted(flat)],
        "bom_tree": tree[ROOT],
        "interference_free": not any(p["state"] == "penetration" for p in pairs),
        "solver": {
            "engine": "local-frame tree",
            "dof": sum(j["dof"] for j in joints),
            "return_code": 0 if write else None,
            "conflicts": [],
        },
    }


def replace(objects: dict, recipe: dict, opts: dict, root: Any) -> None:
    row = next((r for r in recipe["nodes"] if r["name"] == opts["component"]), None)
    if row is None or "file" not in row.get("part", {}):
        raise ValueError("Select a pinned leaf by node name.")
    old = row["part"]
    item, shape = resolve(root, {k: opts[k] for k in ("sku", "revision", "sha256")})
    if (
        any(item[k] != old[k] for k in ("sku", "kind", "size", "unit"))
        or item["revision"] == old["revision"]
    ):
        raise ValueError("Expected another revision of the same interface.")
    for key in ("bore", "outer", "flats", "wall"):
        if item["dimensions"].get(key) != old["dimensions"].get(key):
            raise ValueError("Replacement changes a mating dimension.")
    obj = objects[row["name"]]
    obj.Shape = shape
    obj.CatalogRevision = item["revision"]
    obj.CatalogSHA256 = item["sha256"]
    obj.CatalogSpec = json.dumps(item, sort_keys=True)
    row["part"] = item


def snapshot(doc: Any) -> list:
    """Verify transaction recovery including member poses and pins."""
    return [
        (
            o.Name,
            list(o.Placement.Base),
            list(o.Placement.Rotation.Q),
            getattr(o, "CatalogSpec", None),
            getattr(o, "SpatialInstance", None),
            o.Shape.Volume if o.TypeId == "Part::Feature" else None,
        )
        for o in doc.Objects
        if o.TypeId in ("App::Part", "Part::Feature")
    ]


def execute(app: Any, gui: Any, roots: tuple, operation: str, opts: dict) -> dict:
    result = {"success": False, "mutation_outcome": "not_started"}
    try:
        docs = app.listDocuments()
        doc = docs[opts["doc_name"]]
        root = (
            catalog.directory(opts["catalog_dir"], roots)
            if opts.get("catalog_dir")
            else None
        )
        before = [o.Name for o in doc.Objects]
        if operation == "spatial_create":
            if before:
                raise ValueError("Create in an empty document.")
            nodes = json.loads(json.dumps(opts["nodes"], allow_nan=False))
            inputs(nodes)
            prepared = {
                r["name"]: resolve(root, r["part"]) for r in nodes if "part" in r
            }
            for r in nodes:
                joint_pose(app, r)
            previous = None
        else:
            previous = doc.SpatialRoot.SpatialRecipe
            recipe = json.loads(previous)
            objects = check_tree(doc, recipe)
            if operation == "inspect":
                result.update(solve(app, doc, recipe, False, objects), success=True)
                return result
            if operation == "spatial_drive":
                drive(recipe["nodes"], opts.get("drives", []))
                for k in ("position_mm", "rotation"):
                    if opts.get(k) is not None:
                        recipe["pose"][k] = opts[k]
                frame(app, recipe["pose"])
            elif operation not in ("replace", "solve"):
                raise ValueError("Unsupported spatial operation.")
        if not doc.UndoMode or any(
            d.HasPendingTransaction
            or (gui and gui.getDocument(n).getInEdit() is not None)
            for n, d in docs.items()
        ):
            raise ValueError("Enable undo and finish pending edits.")
        original = snapshot(doc)
        doc.openTransaction("MCP spatial " + operation)
        result["mutation_outcome"] = "partial_or_unknown"
        try:
            if operation == "spatial_create":
                recipe = build(doc, nodes, prepared)
                doc.recompute()
                objects = check_tree(doc, recipe)
            elif operation == "replace":
                replace(objects, recipe, opts, root)
                doc.recompute()
                objects = check_tree(doc, recipe)
            after = solve(app, doc, recipe, True, objects)
            if not after["interference_free"]:
                result["rejected_pairs"] = [
                    p for p in after["pairs"] if p["state"] == "penetration"
                ]
                raise ValueError("Interference. Candidate rejected.")
            doc.commitTransaction()
            if doc.HasPendingTransaction:
                raise RuntimeError("Transaction remains open.")
        except Exception:
            if doc.HasPendingTransaction:
                doc.abortTransaction()
            doc.recompute()
            if (
                not doc.HasPendingTransaction
                and before == [o.Name for o in doc.Objects]
                and snapshot(doc) == original
                and (previous is None or previous == doc.SpatialRoot.SpatialRecipe)
            ):
                result["mutation_outcome"] = "rolled_back"
            raise
        result.update(after, success=True, mutation_outcome="committed")
    except Exception as exc:  # noqa: BLE001 - FreeCAD exceptions must cross RPC as structured outcomes.
        result.update(
            code="SPATIAL_ERROR", error=str(exc), conflicts=getattr(exc, "joints", [])
        )
    return result
