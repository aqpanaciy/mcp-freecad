"""Quadratic tetrahedra, consistent planar loads and CalculiX field reduction."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_mesh(path: Path) -> tuple[dict, list, list]:
    lines = iter(path.read_text(encoding="ascii").splitlines())
    points, cells, faces = {}, [], []
    for line in lines:
        if line == "$Nodes":
            count = int(next(lines))
            if not 10 <= count <= 80000:
                raise ValueError("Expected 10..80000 nodes")
            for _ in range(count):
                key, *coords = next(lines).split()
                xyz = tuple(map(float, coords))
                if (
                    len(xyz) != 3
                    or not all(map(math.isfinite, xyz))
                    or int(key) in points
                ):
                    raise ValueError("Invalid node")
                points[int(key)] = xyz
        if line == "$Elements":
            for _ in range(int(next(lines))):
                _, kind, tags, *row = map(int, next(lines).split())
                ids = row[tags:]
                if kind in (9, 11):
                    if (
                        len(set(ids)) != len(ids)
                        or len(ids) != (6 if kind == 9 else 10)
                        or any(n not in points for n in ids)
                    ):
                        raise ValueError("Invalid element")
                    if kind == 9:
                        faces.append(ids)
                    else:
                        # Gmsh orders the last two edge nodes opposite to Abaqus/CCX.
                        cells.append(ids[:8] + [ids[9], ids[8]])
    if not cells or not faces or set(points) != {n for cell in cells for n in cell}:
        raise ValueError("Incomplete quadratic tetrahedral mesh")
    return points, cells, faces


def surface(points: dict, faces: list, axis: int, value: float, area: float) -> dict:
    weights = {}
    for face in faces:
        if all(abs(points[n][axis] - value) < 1e-6 for n in face):
            a, b, c = (points[n] for n in face[:3])
            u, v = ([x - y for x, y in zip(p, a)] for p in (b, c))
            size = (
                math.hypot(*(u[i - 1] * v[i] - v[i - 1] * u[i] for i in range(3))) / 2
            )
            if size <= 0:
                raise ValueError("Degenerate surface triangle")
            for n in face:
                weights.setdefault(n, 0.0)
            # Integrals of the six quadratic shape functions on a flat triangle.
            for n in face[3:]:
                weights[n] += size / 3
    total = math.fsum(weights.values())
    if not weights or abs(total / area - 1) > 0.02:
        raise ValueError("End area mismatch, refine the mesh")
    return {n: w / total for n, w in weights.items()}


def nset(name: str, ids: Any) -> list[str]:
    return [f"*NSET,NSET={name}", *map(str, ids)]


def deck(folder: Path, p: dict) -> dict:
    pts, cells, faces = read_mesh(folder / "solid.msh")
    axis = p["axis"]
    lo, hi = p["planes_mm"]
    root, tip = [
        surface(pts, faces, axis, x, a) for x, a in zip((lo, hi), p["areas_mm2"])
    ]
    lines = [
        "*NODE",
        *(",".join([str(n), *(f"{v:.13g}" for v in xyz)]) for n, xyz in pts.items()),
        "*ELEMENT,TYPE=C3D10,ELSET=SOLID",
    ]
    middle = []
    for i, cell in enumerate(cells, 1):
        lines.append(",".join(map(str, [i, *cell])))
        x = sum(pts[n][axis] for n in cell[:4]) / 4
        if 0.25 < (x - lo) / (hi - lo) < 0.75:
            middle.append(i)
    mesh = folder / "mesh.inc"
    mesh.write_text("\n".join(lines) + "\n", encoding="ascii")
    boundary = ["ROOT,1,3"]
    if p["support"] == "axial":
        # Pin two in-plane translations at A, one rotation at B (largest lever).
        a = min(root, key=pts.get)
        _, b, span = max(
            (abs(pts[n][j] - pts[a][j]), n, j)
            for n in root
            for j in range(3)
            if j != axis
        )
        rot = 3 - axis - span
        boundary = [
            f"ROOT,{axis + 1},{axis + 1}",
            *(f"{a},{j + 1},{j + 1}" for j in range(3) if j != axis),
            f"{b},{rot + 1},{rot + 1}",
        ]
    mat = p["material"]
    data = [
        "*HEADING",
        "Linear elasticity mm N MPa",
        "*INCLUDE,INPUT=mesh.inc",
        *nset("ROOT", root),
        *nset("TIP", tip),
        "*MATERIAL,NAME=ISO",
        "*ELASTIC",
        f"{mat['young_mpa']:.12g},{mat['poisson']:.12g}",
        "*SOLID SECTION,ELSET=SOLID,MATERIAL=ISO",
        "*BOUNDARY",
        *boundary,
        "*STEP",
        "*STATIC",
        "*CLOAD",
    ]
    data.extend(
        f"{n},{p['component'] + 1},{w * p['force_n']:.13g}" for n, w in tip.items() if w
    )
    data.extend(
        [
            "*NODE PRINT,NSET=TIP",
            "U",
            "*NODE PRINT,NSET=ROOT",
            "RF",
            "*EL PRINT,ELSET=SOLID",
            "S",
            "*NODE FILE",
            "U,RF",
            "*EL FILE",
            "S",
            "*END STEP",
        ]
    )
    inp = folder / "solid.inp"
    inp.write_text("\n".join(data) + "\n", encoding="ascii")
    return {
        "nodes": len(pts),
        "elements": len(cells),
        "boundary": boundary,
        "mesh_sha256": digest(mesh),
        "input_sha256": digest(inp),
        "root": root,
        "tip": tip,
        "middle": middle,
        "points": pts,
    }


def reduce_fields(folder: Path, p: dict, mesh: dict) -> dict:
    rows = (folder / "solid.dat").read_text().splitlines()

    def block(label: str, size: int) -> list:
        (start,) = [i for i, line in enumerate(rows) if label in line.lower()]
        values = []
        for line in rows[start + 1 :]:
            if not line.strip():
                if values:
                    break
                continue
            row = list(map(float, line.split()))
            if len(row) != size or not all(map(math.isfinite, row)):
                raise ValueError("Invalid solver field")
            values.append(row)
        return values

    def nodes(name: str) -> dict:
        data = block("for set " + name, 4)
        result = {int(i): v for i, *v in data}
        if len(result) != len(data) or result.keys() != mesh[name].keys():
            raise ValueError("Incomplete node field")
        return result

    u, rf = nodes("tip"), nodes("root")
    stress = block("for set solid", 8)
    if len(stress) != mesh["elements"] * 4 or {
        (int(r[0]), int(r[1])) for r in stress
    } != {(i, j) for i in range(1, mesh["elements"] + 1) for j in range(1, 5)}:
        raise ValueError("Incomplete stress field")
    middle = set(mesh["middle"])
    sample = [r[2 + p["axis"]] for r in stress if r[0] in middle]
    reaction = [math.fsum(v[j] for v in rf.values()) for j in range(3)]
    d = p["component"]
    net = reaction.copy()
    net[d] += p["force_n"]
    control = p.get("control_mm")
    value = math.fsum(v[d] for v in u.values()) / len(u)
    if control is not None:
        (n,) = [n for n in u if math.dist(mesh["points"][n], control) < 1e-6]
        value = u[n][d]
    if not (folder / "solid.frd").stat().st_size:
        raise ValueError("Missing field file")
    return {
        "displacement_mm": value,
        "reaction_n": reaction,
        "balance_error": math.hypot(*net) / abs(p["force_n"]),
        "interior_axial_mpa": math.fsum(sample) / len(sample) if sample else None,
        "dat_sha256": digest(folder / "solid.dat"),
        "fields_sha256": digest(folder / "solid.frd"),
    }
