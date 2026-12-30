"""Drawing-derived targets independent of builder measurements."""

import math

TREES = {
    "Shaft": "Turning:Sketch Turn:Revolution Recess:Sketch Ring:Groove",
    "Flange": "Rim:Sketch Disk:Pad Pilot:Sketch Bolt:Hole Bolts:PolarPattern",
    "Bracket": "AngleSection:Sketch AnglePad:Pad Bevel:Chamfer Round:Fillet Guide0:Sketch Pilot0:Hole Pair:Mirrored Guide1:Sketch Pilot1:Hole Row:LinearPattern",
}


def targets(case: str, native: bool, changed: bool = True) -> list[dict]:
    rows = []

    def add(
        q: str, e: object, u: str = "mm", t: float = 1e-5, **kwargs: object
    ) -> None:
        rows.append(
            dict(
                id=q + str(kwargs.get("index", "")),
                object="$model",
                frame="world",
                quantity=q,
                unit=u,
                expected=e,
                tolerance=t,
                required=True,
                **kwargs,
            )
        )

    pi = math.pi
    points = []
    if case == "Shaft":
        dims = (30, 30, 50)
        volume = (7906 if changed else 7276) * pi
        parameter, value, after = "McpParameters.Mcp_Journal", 12, 8596 * pi
        for q in ["axis_x", "axis_y", "axis_angle"]:
            add(q, 0, "deg" if q.endswith("angle") else "mm", index=1)
    elif case == "Flange":
        dims = (100, 100, 12 if changed else 10)
        area = pi * (50**2 - 15**2 - 6 * 4**2)
        volume = dims[2] * area
        parameter, value, after = "Disk.Length", 11, 11 * area
        points = [(0, 0, 30)] + [
            (35 * math.cos(i * pi / 3), 35 * math.sin(i * pi / 3), 8) for i in range(6)
        ]
    else:
        assert case == "Bracket"
        dims = (80, 40, 22 if changed else 20)
        area = 980 - 0.5 - (1 - pi / 4) * 2.25 - 5 * pi * 2.25
        volume = dims[2] * area
        parameter, value, after = "AnglePad.Length", 21, 21 * area
        points = [(x, y, 3) for x, y in [(-10, 3), (10, 3), (-20, 7), (0, 7), (20, 7)]]
    for axis, dim in zip("xyz", dims):
        add("size_" + axis, dim)
    add("solids", 1, "count", 0)
    add("holes", len(points), "count", 0)
    add("volume", volume, "mm3", 1e-7, relative=True)
    points.sort(key=lambda p: tuple(round(v, 7) for v in p))
    for i, (x, y, d) in enumerate(points, 1):
        for q, v in [("hole_x", x), ("hole_y", y), ("diameter", d)]:
            add(q, v, index=i)
        add("hole_angle", 0, "deg", index=i)
    if points:
        add("distance", math.dist(points[0][:2], points[1][:2]), index=1, other=2)
    if native:
        tree = [
            s.replace(":Sketch", ":Sketcher::SketchObject")
            if s.endswith(":Sketch")
            else s.replace(":", ":PartDesign::")
            for s in TREES[case].split()
        ]
        for q, v in [("tree", tree), ("tip", tree[-1].split(":")[0]), ("solver", True)]:
            add(q, v, "exact", 0)
            rows[-1]["object"] = "Body"
        add(
            "resized_volume",
            after,
            "mm3",
            1e-7,
            relative=True,
            parameter=parameter,
            value_mm=value,
        )
        rows[-1]["object"] = "Body"
    return rows
