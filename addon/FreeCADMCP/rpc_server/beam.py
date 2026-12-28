"""FC-10: small linear cantilever benchmark. All FreeCAD access stays on the GUI thread."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from typing import Any


class BeamError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def number(value: Any) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def parameters(opts: dict) -> dict:
    e, nu = opts.get("young_mpa"), opts.get("poisson")
    if not (number(e) and 1 <= e <= 1e7 and number(nu) and -.999999 <= nu <= .499999):
        raise BeamError("INVALID_MATERIAL", "Specify Young's modulus in MPa and Poisson's ratio.")
    if opts.get("fixed_face") != "X_MIN":
        raise BeamError("INVALID_SUPPORT", "Clamp X_MIN to constrain all three translations.")
    n = opts.get("refinement")
    if type(n) is not int or not 1 <= n <= 6:
        raise BeamError("INVALID_MESH", "Specify refinement 1..6 (20n by n by n bricks).")
    load = opts.get("load")
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?) *N", load) if isinstance(load, str) else None
    if not match or not 1e-6 <= float(match[1]) <= 1e6:
        raise BeamError("INVALID_LOAD", "Use a positive force with units, e.g. '10 N' along -Z.")
    return dict(young_mpa=e, poisson=nu, refinement=n, fixed_face="X_MIN", force_z_n=-float(match[1]))


def dimensions(obj: Any) -> list[float]:
    if (obj is None or obj.TypeId != "Part::Box" or obj.getParentGeoFeatureGroup() is not None
            or not obj.Placement.isIdentity() or "Invalid" in obj.State or "Touched" in obj.State):
        raise BeamError("INVALID_GEOMETRY", "Select a recomputed top-level Part::Box at identity placement.")
    dims = [q.Value for q in (obj.Length, obj.Width, obj.Height)]
    if not all(.01 <= x <= 1e5 for x in dims) or not math.isclose(obj.Shape.Volume, math.prod(dims)):
        raise BeamError("INVALID_GEOMETRY", "Expected a rectangular solid with dimensions 0.01..100000 mm.")
    return dims


def deck(folder: Path, params: dict) -> dict:
    """C3D8I bricks with consistent nodal loads from uniform end traction."""
    n = params["refinement"]
    nx = 20 * n
    length, width, height = params["dimensions_mm"]
    stride = (n + 1)**2

    def node(i: int, j: int, k: int) -> int:
        return 1 + i * stride + j * (n + 1) + k

    lines = ["*NODE"]
    for i in range(nx + 1):
        for j in range(n + 1):
            for k in range(n + 1):
                lines.append(f"{node(i,j,k)},{length*i/nx:.12g},{width*j/n:.12g},{height*k/n:.12g}")
    lines.append("*ELEMENT,TYPE=C3D8I,ELSET=BEAM")
    count = 0
    for i in range(nx):
        for j in range(n):
            for k in range(n):
                count += 1
                ids = [node(x,y,z) for z in (k,k+1) for x,y in
                       ((i,j), (i+1,j), (i+1,j+1), (i,j+1))]
                lines.append(",".join(map(str, [count, *ids])))
    mesh = ("\n".join(lines)+"\n").encode("ascii")
    (folder/"mesh.inc").write_bytes(mesh)
    total = (nx + 1)*stride
    lines = ["*HEADING", "Cantilever mm N MPa", "*INCLUDE,INPUT=mesh.inc",
             "*NSET,NSET=ROOT,GENERATE", f"1,{stride},1",
             "*NSET,NSET=TIP,GENERATE", f"{total-stride+1},{total},1",
             "*MATERIAL,NAME=ISO", "*ELASTIC", f"{params['young_mpa']:.12g},{params['poisson']:.12g}",
             "*SOLID SECTION,ELSET=BEAM,MATERIAL=ISO", "*BOUNDARY", "ROOT,1,3",
             "*STEP", "*STATIC", "*CLOAD"]
    for j in range(n+1):
        for k in range(n+1):
            weight = (1 if j in (0,n) else 2) * (1 if k in (0,n) else 2)
            force = params["force_z_n"] * weight / (4*n*n)
            lines.append(f"{node(nx,j,k)},3,{force:.14g}")
    lines.extend(["*NODE PRINT,NSET=TIP", "U", "*NODE PRINT,NSET=ROOT", "RF", "*END STEP"])
    inp = ("\n".join(lines)+"\n").encode("ascii")
    (folder/"beam.inp").write_bytes(inp)
    return dict(element_type="C3D8I", nodes=total, elements=count, end_nodes=stride,
                mesh_sha256=hashlib.sha256(mesh).hexdigest(), input_sha256=hashlib.sha256(inp).hexdigest())


def results(folder: Path, params: dict) -> dict:
    data = (folder/"beam.dat").read_text().splitlines()
    size, total = params["end_nodes"], params["nodes"]

    def values(label: str, start: int) -> list[float]:
        header, = [i for i, line in enumerate(data) if label in line.lower()]
        rows = [line.split() for line in data[header+1:] if line.strip()][:size]
        if sorted(int(r[0]) for r in rows) != list(range(start, start+size)):
            raise ValueError(f"Incomplete {label} node set")
        z = [float(r[3]) for r in rows if len(r) == 4]
        if len(z) != size or not all(map(math.isfinite, z)):
            raise ValueError(f"Invalid {label} data")
        return z

    tip = math.fsum(values("for set tip", total-size+1))/size
    reaction = math.fsum(values("for set root", 1))
    length, width, height = params["dimensions_mm"]
    theory = params["force_z_n"] * length**3 / (3*params["young_mpa"] * (width*height**3/12))
    return dict(mean_tip_z_mm=tip, reaction_z_n=reaction, theory_z_mm=theory,
                relative_error=abs(tip/theory-1), balance_error=abs(1+reaction/params["force_z_n"]))


def failure(code: str, message: str, outcome: str = "not_started") -> dict:
    return dict(success=False, code=code, error=message, mutation_outcome=outcome)


class Job:
    """One external solve. The worker owns files and never calls FreeCAD."""

    def __init__(self, folder: Path, params: dict, binary: Path):
        self.folder = folder
        self.params = params
        self.binary = binary
        self.identity = dict(run_id=folder.name, directory=str(folder))
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.finalizing = False
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.result = failure("SOLVER_ERROR", "Worker interrupted.", "partial_or_unknown")

    def run(self) -> None:
        started = time.monotonic()
        result = self.result
        try:
            self.params.update(deck(self.folder, self.params))
            (self.folder/"inputs.json").write_text(json.dumps(self.params, indent=2))
            if self.cancel.is_set():
                raise BeamError("INTERRUPTED", "Cancelled before launching CalculiX.")
            with (self.folder/"ccx.log").open("wb") as stream:
                with subprocess.Popen([str(self.binary), "-i", "beam"], cwd=self.folder,
                                      stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                      env=dict(os.environ, OMP_NUM_THREADS="1"),
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                    while True:
                        if self.cancel.is_set() or time.monotonic()-started > 60:
                            proc.kill()
                            raise BeamError("INTERRUPTED", "CalculiX cancelled or timed out.")
                        try:
                            code = proc.wait(timeout=.05)
                            break
                        except subprocess.TimeoutExpired:
                            continue
            log = (self.folder/"ccx.log").read_text(errors="replace")
            version = re.search(r"CalculiX Version ([^,\s]+)", log)
            if code or not version or "Job finished" not in log or "*ERROR" in log:
                raise BeamError("SOLVER_ERROR", f"CalculiX exit {code}. See ccx.log.")
            result = dict(success=True, state="completed", calculix=version[1], **self.params,
                          **results(self.folder, self.params))
        except Exception as exc:
            result = failure(getattr(exc, "code", "SOLVER_ERROR"), str(exc), "partial_or_unknown")
        with self.lock:
            self.finalizing = True
        if self.cancel.is_set():
            result = failure("INTERRUPTED", "Calculation cancelled.", "partial_or_unknown")
        result.update(self.identity, elapsed_s=time.monotonic()-started)
        try:
            (self.folder/"report.json").write_text(json.dumps(result, indent=2, allow_nan=False))
            self.result = result
        except (ValueError, OSError) as exc:
            self.result = dict(failure("REPORT_ERROR", str(exc), "partial_or_unknown"), **self.identity)


class BeamStudy:
    """Exactly one current job per listener. Historical files are immutable snapshots."""

    job: Job | None = None

    def operation(self, app: Any, roots: tuple[Path, ...], action: str, opts: dict) -> dict:
        try:
            if action == "start":
                return self.start(app, roots, opts)
            job = self.job
            if not job or opts.get("run_id") != job.folder.name:
                return failure("UNKNOWN_RUN", "Run is unknown or superseded.")
            if action == "cancel":
                with job.lock:
                    if job.finalizing:
                        return failure("ALREADY_FINISHED", "Solver finished. Inspect the run.")
                    job.cancel.set()
                job.thread.join(timeout=1)
            elif action != "inspect":
                return failure("INVALID_ACTION", "Expected start, inspect or cancel.")
            if job.thread.is_alive():
                return dict(success=True, state="cancelling" if job.cancel.is_set() else "running", **job.identity)
            if not job.result["success"]:
                return job.result
            try:
                doc = app.listDocuments()[job.params["doc_name"]]
                obj = doc.getObject(job.params["obj_name"])
                current = obj is self.source and dimensions(obj) == job.params["dimensions_mm"]
            except Exception:
                current = False
            if not current:
                return dict(failure("STALE_RESULT", "Geometry changed or closed. Solve again."),
                            stale=True, **job.identity)
            return dict(job.result, stale=False)
        except Exception as exc:
            return failure(getattr(exc, "code", "BEAM_ERROR"), str(exc))

    def start(self, app: Any, roots: tuple[Path, ...], opts: dict) -> dict:
        if self.job and self.job.thread.is_alive():
            return dict(failure("BUSY", "Inspect or cancel the current solve."), **self.job.identity)
        params = parameters(opts)
        doc = app.listDocuments().get(opts["doc_name"])
        obj = doc.getObject(opts["obj_name"]) if doc else None
        dims = dimensions(obj)
        params.update(dimensions_mm=dims, doc_name=doc.Name, obj_name=obj.Name,
                      freecad=list(app.Version()[:3]))
        binary = Path(app.getHomePath())/"bin"/("ccx.exe" if os.name == "nt" else "ccx")
        if not binary.is_file():
            raise BeamError("MISSING_SOLVER", f"Bundled CalculiX missing: {binary}")
        path = Path(opts["output_dir"])
        if not path.is_absolute():
            raise BeamError("OUTPUT_DIR", "Provide an absolute output directory.")
        try:
            path = path.resolve(strict=True)
        except OSError as exc:
            raise BeamError("OUTPUT_DIR", str(exc)) from exc
        if not path.is_dir() or not any(path.is_relative_to(root) for root in roots):
            raise BeamError("OUTPUT_DIR", "Select an existing directory under configured project roots.")
        job = Job(Path(tempfile.mkdtemp(prefix="beam-", dir=path)), params, binary)
        job.thread.start()
        self.source, self.job = obj, job
        return dict(success=True, state="started", mutation_outcome="committed", **job.identity)
