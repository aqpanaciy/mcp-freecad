"""Offline acceptance of legacy and versioned releases. Standalone, standard library only."""

import hashlib
import json
import math
import struct
import zipfile
from collections import Counter
from pathlib import Path

PLATES = {
    "P1": {"L": 100, "W": 60, "T": 5, "D": 6, "E": 10},
    "P2": {"L": 120, "W": 70, "T": 8, "D": 8, "E": 10},
}
PARTS = ["SHAFT-10X40", "BUSHING-20X30", "WASHER-20X2", "WASHER-20X2"]
RUNS = [(1, 10), (2, 10), (4, 10), (4, 10), (4, 20)]
REVISIONS = (*PLATES, "A1", "B1")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def inventory(folder):
    files = {}
    for path in folder.rglob("*"):
        require(not path.is_symlink() and not path.is_junction(), f"External link: {path}")
        if path.is_file() and path != folder / "release.json":
            files[path.relative_to(folder).as_posix()] = sha(path)
    return files


def check_mesh(path, spec, volume):
    """Read binary STL in mm. Check opposed edge pairs, signed volume and envelope."""
    raw = path.read_bytes()
    (count,) = struct.unpack_from("<I", raw, 80)
    require(count and len(raw) == 84 + 50 * count, "Invalid binary STL")
    edges = Counter()
    points, volumes = set(), []
    for row in struct.iter_unpack("<12fH", raw[84:]):
        a, b, c = row[3:6], row[6:9], row[9:12]
        points.update((a, b, c))
        edges.update(((a, b), (b, c), (c, a)))
        volumes.append(
            sum(a[i] * (b[i - 2] * c[i - 1] - b[i - 1] * c[i - 2]) for i in range(3)) / 6
        )
    require(all(a != b and n == 1 and edges[b, a] == 1 for (a, b), n in edges.items()), "Open STL")
    for key, column in zip("LWT", zip(*points)):
        require(abs(min(column)) <= 0.05 and abs(max(column) - spec[key]) <= 0.05, "STL bounds")
    actual = math.fsum(volumes)
    require(abs(actual / volume - 1) <= 0.005, "STL volume")
    return {"triangles": count, "volume_mm3": actual}


def check_profile(path, spec):
    lines = path.read_text(encoding="ascii").splitlines()
    tags = list(zip(map(int, lines[::2]), lines[1::2], strict=True))
    require(tags[tags.index((9, "$INSUNITS")) + 1] == (70, "4"), "DXF units")
    entities = []
    for key, value in tags[tags.index((2, "ENTITIES")) + 1 :]:
        if key == 0:
            if value == "ENDSEC":
                break
            entities.append([])
        entities[-1].append((key, value))
    poly, *holes = entities
    l, w, d, e = (spec[k] for k in "LWDE")
    require(
        poly[0] == (0, "LWPOLYLINE")
        and (8, "OUTLINE") in poly
        and (70, "1") in poly
        and (90, "4") in poly
        and not any(k == 42 for k, _ in poly),
        "DXF outline",
    )
    require(
        [float(v) for k, v in poly if k in (10, 20)] == [0, 0, l, 0, l, w, 0, w], "DXF vertices"
    )
    centers = []
    for hole in holes:
        tags = dict(hole)
        require(tags[0] == "CIRCLE" and tags[8] == "HOLES" and float(tags[40]) == d / 2, "DXF hole")
        centers.append((float(tags[10]), float(tags[20])))
    require(
        sorted(centers) == sorted((x, y) for x in (e, l - e) for y in (e, w - e)), "DXF centers"
    )


def check_plate(folder, rev):
    spec = PLATES[rev]
    l, w, t, d = (spec[k] for k in "LWTD")
    volume = (l * w - math.pi * d * d) * t
    mass = read(folder / "mass.json")
    require(
        mass["density"] == 7850
        and abs(mass["mass"] / (volume * 0.00785) - 1) <= 1e-6
        and abs(mass["volume"] / volume - 1) <= 1e-6
        and math.dist(mass["center_of_mass"], [l / 2, w / 2, t / 2]) <= 1e-4,
        "Mass properties",
    )
    for ext in ("FCStd", "step"):
        report = read(folder / f"{ext}.json")
        file = folder / ("model.FCStd" if ext == "FCStd" else "plate.step")
        require(
            report["status"] == "accepted"
            and report["spec_mm"] == spec
            and report["sha256"] == sha(file),
            f"FC-07 {ext} source",
        )
        checks = {r["metric"]: r for r in report["checks"]}
        require(
            {"volume", "holes", "bounds", "centroid", "thickness", "valid", "solids", "faces"}
            <= checks.keys()
            and all(r["passed"] is True for r in checks.values()),
            "FC-07 checks",
        )
        require(
            abs(checks["volume"]["actual"] / volume - 1) <= (1e-6 if ext == "FCStd" else 1e-5),
            "Volume",
        )
        if ext == "FCStd":
            require(
                checks["resize"]["actual"] and checks["tip"]["actual"] == "Pocket", "Editable tree"
            )
        else:
            require(b"END-ISO-10303-21;" in file.read_bytes()[-4096:], "Incomplete STEP")
    check_profile(folder / "drawing/plate.dxf", spec)
    mesh = check_mesh(folder / "plate.stl", spec, volume)
    return {"volume_mm3": mass["volume"], "mass_g": mass["mass"], "mesh": mesh}


def check_assembly(folder):
    report = read(folder / "assembly.json")
    instances = report["instances"]
    joints = report["joints"]
    require(len(instances) == len(joints) == 4, "Expected four constrained parts")
    for i, (part, joint, z) in enumerate(
        zip(instances, joints, [(0, 40), (5, 35), (3, 5), (35, 37)], strict=True)
    ):
        require(
            part["sku"] == PARTS[i]
            and part["position_mm"] == [0, 0, z[0]]
            and part["z_mm"] == list(z)
            and joint["enabled"]
            and joint["component"] == part["object_name"]
            and joint["kind"] == ("Revolute" if i else "Ground")
            and joint["dof"] == int(i > 0)
            and (not i or (joint["offset_mm"] == z[0] and abs(joint["residual_mm"]) <= 0.0001)),
            "Assembly position or constraint",
        )
    pairs = report["pairs"]
    require(
        report["interference_free"]
        and report["solver"]["dof"] == 3
        and len(pairs) == 6
        and all(p["common_mm3"] <= 1e-4 for p in pairs)
        and sum(p["state"] == "contact" for p in pairs) == 2,
        "Assembly pairs",
    )
    gaps = [p for p in pairs if "radial_clearance_mm" in p]
    require(
        len(gaps) == 3
        and all(
            abs(p["radial_clearance_mm"] - 0.1) <= 0.0001
            and abs(p["diametral_clearance_mm"] - 0.2) <= 0.0001
            for p in gaps
        ),
        "Clearances",
    )
    bom = read(folder / "drawing/bom.json")
    require(
        bom == [dict(row, position=i) for i, row in enumerate(report["bom"], 1)]
        and [(r["sku"], r["revision"], r["quantity"]) for r in bom]
        == [(sku, "1", PARTS.count(sku)) for sku in sorted(set(PARTS))],
        "BOM mismatch",
    )
    links = read(folder / "links.json")
    require(len(links) == 4 and all(r["resolved"] for r in links), "Broken catalog links")
    catalog = read(folder / "catalog/manifest.json")["items"]
    for row in bom:
        require(
            any(
                item["sku"] == row["sku"]
                and item["revision"] == row["revision"]
                and item["sha256"] == row["sha256"]
                and item["file"] == row["sku"] + "-r1.FCStd"
                for item in catalog
            ),
            "Catalog manifest mismatch",
        )
        require(
            sha(folder / f"catalog/{row['sku']}-r1.FCStd") == row["sha256"]
            and sorted(row["instances"])
            == sorted(
                r["instance"]
                for r in links
                if r["sku"] == row["sku"] and r["sha256"] == row["sha256"]
            ),
            "Component mismatch",
        )
    return {"positions": len(bom), "instances": len(links)}


def check_beam(folder):
    rows = []
    for i, (n, load) in enumerate(RUNS):
        path = folder / f"solve{i}"
        r = read(path / "report.json")
        inputs = read(path / "inputs.json")
        require(
            r["fixed_face"] == "X_MIN"
            and not r["stale"]
            and r["elapsed_s"] > 0
            and all(
                inputs[k] == r[k]
                for k in (
                    "refinement",
                    "fixed_face",
                    "dimensions_mm",
                    "young_mpa",
                    "poisson",
                    "force_z_n",
                    "mesh_sha256",
                    "input_sha256",
                )
            ),
            "Beam input mismatch",
        )
        require(
            r["state"] == "completed"
            and r["force_z_n"] == -load
            and r["refinement"] == n
            and r["dimensions_mm"] == [200, 10, 10]
            and r["young_mpa"] == 200000
            and r["poisson"] == 0.3
            and r["element_type"] == "C3D8I"
            and r["elements"] == 20 * n**3
            and r["nodes"] == (20 * n + 1) * (n + 1) ** 2
            and r["mesh_sha256"] == sha(path / "mesh.inc")
            and r["input_sha256"] == sha(path / "beam.inp")
            and b"Job finished" in (path / "ccx.log").read_bytes(),
            "CalculiX inputs or log",
        )
        values = [
            line.split()
            for line in (path / "beam.dat").read_text().splitlines()
            if line.strip() and line.split()[0].isdigit() and len(line.split()) == 4
        ]
        size = (n + 1) ** 2
        require(len(values) == 2 * size, "Incomplete node data")
        tip = math.fsum(float(v[-1]) for v in values[:size]) / size
        reaction = math.fsum(float(v[-1]) for v in values[size:])
        require(
            tip < 0
            and abs(tip - r["mean_tip_z_mm"]) < 1e-8
            and abs(reaction / load - 1) <= 0.01
            and abs(reaction - r["reaction_z_n"]) < 1e-5,
            "Displacement or reaction",
        )
        rows.append(r)
    u = [r["mean_tip_z_mm"] for r in rows]
    require(
        abs(u[2] / -0.16 - 1) <= 0.05
        and abs(u[1] / u[2] - 1) <= 0.02
        and u[2] == u[3]
        and rows[2]["input_sha256"] == rows[3]["input_sha256"]
        and rows[3]["mesh_sha256"] == rows[4]["mesh_sha256"]
        and abs(u[4] / u[3] / 2 - 1) <= 0.01,
        "Convergence or linearity",
    )
    return {"tip_mm": u[2], "reaction_n": rows[2]["reaction_z_n"], "ratio": u[4] / u[3]}


def parent_info(root, rev):
    if rev != "P2":
        return None
    return {
        "revision": "P1",
        "manifest_sha256": sha(root / "P1/release.json"),
        "changes": {
            k: [PLATES["P1"][k], v] for k, v in PLATES["P2"].items() if v != PLATES["P1"][k]
        },
    }


def check_files(folder, rev):
    require(rev in REVISIONS, "Unknown revision")
    names = ["calls.json", "request.json", "model.FCStd"]
    if rev == "A1":
        names.extend(["catalog/manifest.json", "catalog/LICENSE"])
    if rev == "B1":
        names.extend(f"solve{i}/inputs.json" for i in range(len(RUNS)))
    require(all((folder / name).is_file() for name in names), "Incomplete delivery")
    events = read(folder / "calls.json")
    require(
        events and not any(e.get("tool", "").startswith("execute_code") for e in events),
        "Invalid MCP history",
    )
    request = read(folder / "request.json")
    require(
        request["revision"] == rev and request.get("spec_mm") == PLATES.get(rev), "Request mismatch"
    )
    with zipfile.ZipFile(folder / "model.FCStd") as archive:
        require(not archive.testzip() and "Document.xml" in archive.namelist(), "FCStd archive")
    if rev == "B1":
        return check_beam(folder)
    path = folder / "drawing"
    report = read(folder / "FC11.json")
    meta = read(path / "manifest.json")
    names = {"sheet.pdf", "sheet.svg", "sheet.FCStd", "bom.json" if rev == "A1" else "plate.dxf"}
    require(
        report["success"]
        and meta["model"]["revision"] == rev
        and report["model"] == meta["model"]
        and meta["sha256"] == report["sha256"] == {k: sha(path / k) for k in names},
        "FC-11 mismatch",
    )
    require((path / "sheet.pdf").read_bytes().startswith(b"%PDF-"), "Missing PDF")
    with zipfile.ZipFile(path / "sheet.FCStd") as archive:
        require(
            not archive.testzip() and b"TechDraw::DrawViewPart" in archive.read("Document.xml"),
            "TechDraw",
        )
    if rev == "A1":
        return check_assembly(folder)
    return check_plate(folder, rev)


def verify(root, rev):
    require(rev in REVISIONS, "Unknown revision")
    if rev == "P2":
        verify(root, "P1")
    folder = root / rev
    require(not folder.is_symlink() and not folder.is_junction(), "Linked revision")
    files = inventory(folder)
    record = read(folder / "release.json")
    require(
        record["revision"] == rev and record["files"] == files,
        "Missing, changed or unexpected files",
    )
    require(record["parent"] == parent_info(root, rev), "Stale parent")
    result = check_files(folder, rev)
    require(result == record["measurements"], "Measurements changed")
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("revisions", nargs="+")
    parser.add_argument("--product", help="Verify a plate/1 product with the installed module")
    args = parser.parse_args()
    for revision in args.revisions:
        if args.product is None:
            result = verify(args.directory, revision)
        else:
            from .revisions import product_dir, verify_chain

            folder = product_dir(args.directory.resolve(strict=True), args.product)
            result = verify_chain(folder, revision)[1]
        print(revision, "accepted", result)
