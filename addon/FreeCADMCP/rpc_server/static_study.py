"""FC-22 single-solid static studies. Only snapshots cross the GUI boundary."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from .beam import BeamError, failure, number
from .static_mesh import deck, digest, reduce_fields


def binary(bin_dir: Path, name: str) -> Path:
    if name == "gmsh" and os.environ.get("FREECAD_STATIC_GMSH"):
        path = Path(os.environ["FREECAD_STATIC_GMSH"])
        if not path.is_absolute():
            raise BeamError("MISSING_MESHER", "Expected an absolute Gmsh path.")
        return path
    return bin_dir / (name + ".exe" if os.name == "nt" else name)


def validate(spec: dict) -> dict:
    if spec.get("analysis") != "linear_static" or set(spec) - {
        "analysis",
        "revision",
        "material",
        "support",
        "fixed_face",
        "loaded_face",
        "load",
        "sizes_mm",
        "control_mm",
    }:
        raise BeamError("UNSUPPORTED_ANALYSIS", "Specify only linear_static options.")
    if not isinstance(spec.get("revision"), str) or not spec["revision"].strip():
        raise BeamError("INVALID_REVISION", "Supply a model revision.")
    m = spec.get("material")
    if (
        not isinstance(m, dict)
        or set(m) != {"young_mpa", "poisson"}
        or not (
            number(m["young_mpa"])
            and 1 <= m["young_mpa"] <= 1e7
            and number(m["poisson"])
            and -0.99 < m["poisson"] < 0.499
        )
    ):
        raise BeamError("INVALID_MATERIAL", "Specify young_mpa and poisson.")
    if not spec.get("support"):
        raise BeamError("UNRESTRAINED", "A support is required.")
    fixed = spec.get("fixed_face")
    if spec["support"] not in ("clamp", "axial") or fixed not in (
        "X_MIN",
        "Y_MIN",
        "Z_MIN",
    ):
        raise BeamError(
            "INVALID_SUPPORT", "Select clamp or axial and the minimum end plane."
        )
    axis = "XYZ".index(fixed[0])
    if spec.get("loaded_face") != fixed[0] + "_MAX":
        raise BeamError("INVALID_FACE", "Select the opposite maximum end plane.")
    load = spec.get("load")
    match = (
        re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?) N ([XYZ])", load)
        if isinstance(load, str)
        else None
    )
    if not match or not 1e-6 <= abs(float(match[1])) <= 1e8:
        raise BeamError("INVALID_LOAD", "Specify signed total force, e.g. -10 N Z.")
    component = "XYZ".index(match[2])
    if spec["support"] == "axial" and component != axis:
        raise BeamError("INVALID_LOAD", "Axial support requires axial traction.")
    sizes = spec.get("sizes_mm")
    if (
        not isinstance(sizes, list)
        or len(sizes) != 3
        or not all(number(x) and 0.01 <= x <= 10000 for x in sizes)
        or not sizes[0] > sizes[1] > sizes[2]
    ):
        raise BeamError(
            "INVALID_MESH", "Supply three strictly decreasing positive sizes in mm."
        )
    c = spec.get("control_mm")
    if c is not None and not (
        isinstance(c, list) and len(c) == 3 and all(map(number, c))
    ):
        raise BeamError("INVALID_CONTROL", "Expected a loaded vertex in mm.")
    return dict(
        **deepcopy(spec), axis=axis, component=component, force_n=float(match[1])
    )


def snapshot(app: Any, opts: dict) -> tuple:
    p = validate(opts["spec"])
    doc = app.listDocuments().get(opts["doc_name"])
    obj = doc.getObject(opts["obj_name"]) if doc else None
    if (
        obj is None
        or obj.getParentGeoFeatureGroup() is not None
        or any(x in obj.State for x in ("Invalid", "Touched"))
    ):
        raise BeamError("INVALID_GEOMETRY", "Select a recomputed top-level solid.")
    if not hasattr(obj, "Shape") or obj.Shape.isNull():
        raise BeamError("INVALID_GEOMETRY", "Select an object with a solid shape.")
    shape = obj.Shape
    if (
        len(shape.Solids) != 1
        or not shape.isValid()
        or shape.Volume <= 0
        or len(shape.Faces) != len(shape.Solids[0].Faces)
    ):
        raise BeamError("INVALID_GEOMETRY", "A single valid solid is required.")
    shape = shape.Solids[0].cleaned()
    axis = p["axis"]
    verts = [tuple(v.Point) for v in shape.Vertexes]
    box = shape.optimalBoundingBox(False, False)
    planes = [getattr(box, "XYZ"[axis] + suffix) for suffix in ("Min", "Max")]
    areas = []
    for i, x in enumerate(planes):
        faces = [
            f
            for f in shape.Faces
            if f.Surface.TypeId == "Part::GeomPlane"
            and all(abs(tuple(v.Point)[axis] - x) < 1e-7 for v in f.Vertexes)
            and abs(abs(tuple(f.normalAt(0, 0))[axis]) - 1) < 1e-8
        ]
        if len(faces) != 1:
            raise BeamError(
                "INVALID_SUPPORT" if i == 0 else "INVALID_FACE",
                "Expected one planar end face.",
            )
        areas.append(faces[0].Area)
    control = p.get("control_mm")
    if control is not None and (
        abs(control[axis] - planes[1]) > 1e-7
        or min(math.dist(control, v) for v in verts) > 1e-7
    ):
        raise BeamError("INVALID_CONTROL", "Control must be a loaded end vertex.")
    if (
        shape.Volume / p["sizes_mm"][-1] ** 3 > 6000
        or shape.Area / p["sizes_mm"][-1] ** 2 > 10000
    ):
        raise BeamError("INVALID_MESH", "Mesh estimate exceeds budget.")
    raw = shape.exportBrepToString().encode("ascii")
    p.update(
        doc_name=doc.Name,
        obj_name=obj.Name,
        model_sha256=hashlib.sha256(raw).hexdigest(),
        planes_mm=planes,
        areas_mm2=areas,
        freecad=list(app.Version()[:3]),
        units=["mm", "N", "MPa"],
        element_type="C3D10",
    )
    return obj, raw, p


def quality(rows: list) -> dict:
    last = rows[-1]["displacement_mm"]
    delta = abs((last - rows[-2]["displacement_mm"]) / last) if last else None
    reasons = []
    if delta is None or delta > 0.02:
        reasons.append("displacement_not_converged")
    if any(row["balance_error"] > 0.01 for row in rows):
        reasons.append("unbalanced_forces")
    if any(a["elements"] >= b["elements"] for a, b in itertools.pairwise(rows)):
        reasons.append("no_refinement")
    return {
        "relative_change": delta,
        "reasons": reasons,
        "suitable_for_comparison": not reasons,
    }


class StaticJob:
    def __init__(self, folder: Path, p: dict, bin_dir: Path, timeout: int, run_id: str):
        self.folder, self.p, self.bin_dir, self.timeout = folder, p, bin_dir, timeout
        self.identity = {"run_id": run_id, "directory": str(folder)}
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.result: dict = {}

    def execute(self, folder: Path, name: str, args: list) -> str:
        exe = binary(self.bin_dir, name)
        log = folder / (name + ".log")
        self.check()
        with (
            log.open("wb") as stream,
            subprocess.Popen(
                [str(exe), *args],
                cwd=folder,
                stdout=stream,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as proc,
        ):
            try:
                while proc.poll() is None:
                    self.check()
                    self.cancel.wait(0.05)
            finally:
                if proc.poll() is None:
                    proc.kill()
        output = log.read_text(errors="replace")
        if proc.returncode or "*ERROR" in output or "Error   :" in output:
            raise BeamError(
                "INVALID_MESH" if name == "gmsh" else "SOLVER_ERROR",
                f"{name} exit {proc.returncode}. See {log.name}.",
            )
        return output

    def check(self) -> None:
        if self.cancel.is_set():
            raise BeamError("CANCELLED", "Study cancelled.")
        if time.monotonic() > self.deadline:
            raise BeamError("TIMEOUT", "Study exceeded time limit.")

    def solve(self, index: int, size: float) -> dict:
        folder = self.folder / str(index)
        folder.mkdir()
        # Refine the polygonal representation of curved boundaries as well as the volume.
        circle_points = 6 + 2 * index
        (folder / "solid.geo").write_text(
            'SetFactory("OpenCASCADE");\nMerge "../model.brep";\n'
            f"Mesh.MeshSizeFromCurvature={circle_points}; Mesh.MinimumCirclePoints={circle_points}; Mesh.SecondOrderLinear=1; Mesh.MeshSizeMin={min(size, 1.1)};\nMesh.MeshSizeMax={size};\n"
            "Mesh.ElementOrder=2;\nMesh.MshFileVersion=2.2;\n",
            encoding="ascii",
        )
        log = self.execute(
            folder,
            "gmsh",
            ["-3", "solid.geo", "-nt", "1", "-nopopup", "-o", "solid.msh"],
        )
        try:
            mesh = deck(folder, self.p)
        except (ValueError, IndexError, OSError, StopIteration) as exc:
            raise BeamError("INVALID_MESH", str(exc)) from exc
        output = self.execute(folder, "ccx", ["-i", "solid"])
        version = re.search(r"CalculiX Version ([^,\s]+)", output)
        if not version or "Job finished" not in output:
            raise BeamError("SOLVER_ERROR", "Incomplete solver run.")
        result = reduce_fields(folder, self.p, mesh)
        info = {
            k: v
            for k, v in mesh.items()
            if k not in ("tip", "root", "points", "middle")
        }
        return dict(
            **info,
            **result,
            size_mm=size,
            circle_points=circle_points,
            calculix=version[1],
            deck=f"{index}/solid.inp",
            fields=f"{index}/solid.frd",
            gmsh=re.search(r"\[Gmsh ([^,]+),", log)[1],
        )

    def intact(self, rows: list) -> bool:
        """Check model, deck, mesh and field files against the in-memory snapshot."""
        try:
            if digest(self.folder / "model.brep") != self.p["model_sha256"]:
                return False
            if (
                json.loads((self.folder / "inputs.json").read_text(encoding="utf-8"))
                != self.p
            ):
                return False
            for index, row in enumerate(rows, 1):
                for name, key in (
                    ("solid.inp", "input_sha256"),
                    ("mesh.inc", "mesh_sha256"),
                    ("solid.dat", "dat_sha256"),
                    ("solid.frd", "fields_sha256"),
                ):
                    if digest(self.folder / str(index) / name) != row[key]:
                        return False
            return True
        except (OSError, ValueError):
            return False

    def run(self) -> None:
        self.deadline = time.monotonic() + self.timeout
        try:
            rows = [self.solve(i, size) for i, size in enumerate(self.p["sizes_mm"], 1)]
            if not self.intact(rows):
                raise BeamError(
                    "STALE_RESULT", "Study artifacts changed during the solve."
                )
            self.check()
            result = dict(
                success=True,
                state="completed",
                inputs=self.p,
                levels=rows,
                **quality(rows),
            )
        except Exception as exc:  # noqa: BLE001 - RPC and worker boundaries
            result = failure(getattr(exc, "code", "SOLVER_ERROR"), str(exc), "failed")
        with self.lock:
            if self.cancel.is_set():
                result = failure("CANCELLED", "Study cancelled.", "failed")
            result.update(self.identity)
            try:
                tmp = self.folder / "report.tmp"
                tmp.write_text(
                    json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
                )
                tmp.replace(self.folder / "report.json")
                self.result = result
            except (OSError, ValueError) as exc:
                self.result = dict(
                    **failure("REPORT_ERROR", str(exc), "failed"), **self.identity
                )


class StaticStudy:
    def __init__(self) -> None:
        self.job: StaticJob | None = None
        self.used: set[str] = set()

    def operation(self, app: Any, roots: tuple, action: str, opts: dict) -> dict:
        try:
            key = opts.get("run_id")
            if not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", key):
                raise BeamError("INVALID_ID", "Supply a unique run_id.")
            job = self.job
            if action == "static_start":
                if job and job.thread.is_alive():
                    return dict(
                        **failure("BUSY", "Inspect the active run."), **job.identity
                    )
                if key in self.used:
                    return failure("DUPLICATE_ID", "Inspect this run or use a new ID.")
                obj, raw, p = snapshot(app, opts)
                timeout = opts.get("timeout_s", 120)
                if type(timeout) != int or not 1 <= timeout <= 600:
                    raise BeamError("INVALID_TIMEOUT", "Expected 1..600 seconds.")
                path = Path(opts["output_dir"])
                if (
                    not path.is_absolute()
                    or not path.is_dir()
                    or not any(path.resolve().is_relative_to(root) for root in roots)
                ):
                    raise BeamError(
                        "OUTPUT_DIR",
                        "Choose an existing directory under a project root.",
                    )
                bin_dir = Path(app.getHomePath()) / "bin"
                for tool, code in (
                    ("ccx", "MISSING_SOLVER"),
                    ("gmsh", "MISSING_MESHER"),
                ):
                    if not binary(bin_dir, tool).is_file():
                        raise BeamError(code, f"Bundled {tool} unavailable.")
                folder = Path(tempfile.mkdtemp(prefix="static-", dir=path.resolve()))
                (folder / "model.brep").write_bytes(raw)
                (folder / "inputs.json").write_text(
                    json.dumps(p, indent=2), encoding="utf-8"
                )
                job = StaticJob(folder, p, bin_dir, timeout, key)
                job.thread.start()
                self.job, self.source = job, obj
                self.used.add(key)
                return dict(
                    success=True,
                    state="started",
                    mutation_outcome="committed",
                    **job.identity,
                )
            if not job or key != job.identity["run_id"]:
                return failure(
                    "STALE_RESULT" if key in self.used else "UNKNOWN_RUN",
                    "Unknown or superseded run.",
                )
            if action == "static_cancel":
                with job.lock:
                    if job.result:
                        return failure("ALREADY_FINISHED", "Inspect this run.")
                    job.cancel.set()
                job.thread.join(timeout=1)
            elif action != "static_inspect":
                return failure("INVALID_ACTION", "Unknown study operation.")
            if job.thread.is_alive():
                return dict(
                    success=True,
                    state="cancelling" if job.cancel.is_set() else "running",
                    **job.identity,
                )
            if not job.result["success"]:
                return deepcopy(job.result)
            try:
                obj, _, p = snapshot(
                    app,
                    {
                        "doc_name": job.p["doc_name"],
                        "obj_name": job.p["obj_name"],
                        "spec": opts["spec"],
                    },
                )
                current = (
                    obj is self.source
                    and p == job.p
                    and job.intact(job.result["levels"])
                    and json.loads(
                        (job.folder / "report.json").read_text(encoding="utf-8")
                    )
                    == job.result
                )
            except (
                ValueError,
                KeyError,
                TypeError,
                RuntimeError,
                OSError,
                AttributeError,
            ):
                current = False
            if not current:
                return dict(
                    **failure(
                        "STALE_RESULT", "Model, specification or artifacts changed."
                    ),
                    stale=True,
                    **job.identity,
                )
            return dict(deepcopy(job.result), stale=False)
        except Exception as exc:  # noqa: BLE001 - RPC and worker boundaries
            return failure(getattr(exc, "code", "STATIC_ERROR"), str(exc))
