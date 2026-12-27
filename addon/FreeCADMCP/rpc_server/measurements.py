"""Read-only measurements on detached BRep copies, in FreeCAD's native mm."""
from __future__ import annotations

import math
from typing import Any

UNITS = {"length": "mm", "area": "mm²", "volume": "mm³", "density": "kg/m³", "mass": "g"}


class MeasurementError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _shape(doc: Any, name: str | None, frame: str) -> Any:
    if not isinstance(name, str) or not name:
        raise MeasurementError("INVALID_OBJECT", "Expected an internal object name.")
    obj = doc.getObject(name)
    if obj is None:
        raise MeasurementError("OBJECT_NOT_FOUND", f"Object '{name}' does not exist in '{doc.Name}'.")
    if obj.isDerivedFrom("App::Link"):
        if obj.LinkedObject is None:
            raise MeasurementError("BROKEN_LINK", f"Link '{name}' has no target.")
        raise MeasurementError("UNSUPPORTED_LINK", "Measure the source feature, not a link instance.")
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        raise MeasurementError("EMPTY_SHAPE", f"Object '{name}' has no shape.")
    if "Touched" in obj.State or "Invalid" in obj.State:
        raise MeasurementError("STALE_SHAPE", f"Recompute or repair '{name}' before measuring it.")
    # Shape already includes the feature placement but not its enclosing App::Part.
    local = obj.Placement.inverse()
    transform = obj.getGlobalPlacement().multiply(local) if frame == "world" else local
    detached = shape.copy()
    detached.Placement = transform.multiply(detached.Placement)
    if not detached.isValid():
        raise MeasurementError("INVALID_SHAPE", f"Invalid BRep on '{name}'.")
    return detached


def _only_solids(shape: Any) -> bool:
    if shape.ShapeType in ("Compound", "CompSolid"):
        return all(_only_solids(child) for child in shape.childShapes())
    return shape.ShapeType == "Solid"


def _properties(shape: Any, density: float | None) -> dict[str, Any]:
    solids = shape.Solids
    if not solids:
        if shape.ShapeType == "Shell" and not shape.isClosed():
            raise MeasurementError("OPEN_SHELL", "An open shell has no enclosed volume.")
        raise MeasurementError("NOT_SOLID", "Mass properties require a solid.")
    if not _only_solids(shape):
        raise MeasurementError("MIXED_SHAPE", "The compound contains non-solid components.")
    if any(not s.isClosed() for s in solids):
        raise MeasurementError("OPEN_SHELL", "The shape contains an open solid.")
    # Sum component masses without fusing solids. Overlapping material counts twice.
    volumes = [s.Volume for s in solids]
    volume = math.fsum(volumes)
    if not all(v > 0 and math.isfinite(v) for v in volumes):
        raise MeasurementError("INVALID_VOLUME", "Expected positive solid volumes.")
    centers = [tuple(s.CenterOfMass) for s in solids]
    center = [math.fsum(v * c[i] for v, c in zip(volumes, centers)) / volume for i in range(3)]
    if not all(math.isfinite(x) for x in center):
        raise MeasurementError("INVALID_CENTER", "No finite volume centroid.")
    result = {"solid_count": len(solids), "volume": volume, "center_of_mass": center,
              "density": None, "mass": None, "mass_status": "DENSITY_UNKNOWN"}
    if density is not None:
        if type(density) not in (int, float) or not math.isfinite(density) or density <= 0:
            raise MeasurementError("INVALID_DENSITY", "Expected a positive finite density in kg/m³.")
        mass = volume * 1e-6 * density
        if not math.isfinite(mass) or mass <= 0:
            raise MeasurementError("INVALID_DENSITY", "Mass outside the numeric range.")
        result.update(density=float(density), mass=mass, mass_status="AVAILABLE")
    return result


def measure(doc: Any, operation: str, name: str, frame: str = "world",
            other: str | None = None, density: float | None = None) -> dict[str, Any]:
    """Measure without recomputing, changing placements or opening transactions."""
    result = {"document": doc.Name, "object": name, "frame": frame, "units": UNITS}
    try:
        if operation not in ("inspect_shape", "get_mass_properties", "measure_distance"):
            raise MeasurementError("INVALID_OPERATION", "Unknown measurement.")
        if frame not in ("local", "world") or (operation == "measure_distance" and frame != "world"):
            raise MeasurementError("INVALID_FRAME", "Distance requires world coordinates. Use local or world for properties.")
        shape = _shape(doc, name, frame)
        if operation == "measure_distance":
            target = _shape(doc, other, frame)
            distance = shape.distToShape(target)[0]
            if not math.isfinite(distance) or distance < 0:
                raise MeasurementError("INVALID_DISTANCE", "No finite minimum distance.")
            result.update(other_object=other, distance=distance)
        else:
            result.update(shape_type=shape.ShapeType, **_properties(shape, density))
            if operation == "inspect_shape":
                box = shape.optimalBoundingBox(False)
                result.update(area=shape.Area, bounds={
                    "min": [box.XMin, box.YMin, box.ZMin],
                    "max": [box.XMax, box.YMax, box.ZMax],
                    "size": [box.XLength, box.YLength, box.ZLength],
                })
        return dict(result, success=True)
    except MeasurementError as exc:
        return dict(result, success=False, code=exc.code, error=str(exc))
    except Exception as exc:
        return dict(result, success=False, code="MEASUREMENT_FAILED", error=str(exc))
