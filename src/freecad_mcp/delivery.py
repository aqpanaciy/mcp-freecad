"""Run an engineering brief as a client of the trusted FreeCAD MCP server."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import time
import uuid
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import handoff, revisions
from .handoff import PARTS, PLATES, REVISIONS, RUNS, read, require, verify


def check_request(job: dict) -> None:
    require(isinstance(job, dict), "Expected JSON object")
    if "schema" in job:
        return revisions.validate(job)
    rev = job.get("revision")
    require(
        rev in REVISIONS and not set(job) - {"revision", "spec_mm", "brief"},
        "Expected P1, P2, A1 or B1",
    )
    if "brief" in job:
        require(isinstance(job["brief"], str), "brief must be text")
    if rev not in PLATES:
        require("spec_mm" not in job, "A1 and B1 have fixed independent specifications")
        return
    spec = job.get("spec_mm", {})
    require(isinstance(spec, dict), "Expected spec_mm object")
    if spec.get("T") is None:
        raise ValueError(
            "Clarification required: what is the plate thickness T in mm? No default allowed."
        )
    require(
        set(spec) == set("LWTDE")
        and all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in spec.values()),
        "Supply positive finite L,W,T,D,E in mm",
    )
    require(spec["E"] > spec["D"] / 2, "Hole breaks edge: require E > D/2")
    require(
        min(spec["L"], spec["W"]) > 2 * spec["E"] + spec["D"],
        "Require min(L,W) - 2E > D",
    )
    require(spec == PLATES[rev], f"Unsupported dimensions for {rev}")


def write(path: Path, data: object) -> None:
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex)
    with tmp.open("x", encoding="utf-8") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


async def invoke(client: ClientSession, tool: str, args: dict):
    response = await client.call_tool(tool, args)
    content = response.content[0].text
    try:
        value = json.loads(content)
    except ValueError:
        value = content
    failed = response.is_error if hasattr(response, "is_error") else response.isError
    if failed or isinstance(value, dict) and value.get("success") is False:
        if isinstance(value, dict):
            code = value.get("code")
            if code == "MISSING_SOLVER":
                raise RuntimeError(
                    "MISSING_SOLVER: B1 displacement and reaction unavailable. No FEM release."
                )
            raise RuntimeError(f"{tool}: {code}: {value.get('error', value.get('status'))}")
        raise RuntimeError(f"{tool}: {content}")
    return value


class Delivery:
    """One writer per revision. Never replay a mutation with an unknown outcome."""

    def __init__(self, root: Path, job: dict, send, agent: str):
        check_request(job)
        self.workspace = root.resolve(strict=True)
        self.versioned = "schema" in job
        self.root = (
            revisions.product_dir(self.workspace, job["product"])
            if self.versioned
            else self.workspace
        )
        self.job, self.send, self.agent = job, send, agent
        self.rev = job["revision"]
        self.target = (
            revisions.child(self.root, self.rev) if self.versioned else self.root / self.rev
        )
        self.work = self.root / f".{self.rev}.work"
        self.path = self.work / "pending"
        self.state = self.work / "state.json"

    def checkpoint(self, phase, **fields):
        self.info.update(phase=phase, **fields)
        write(self.state, self.info)

    async def call(self, tool, **args):
        require(not tool.startswith("execute_code"), "Only typed tools are permitted")
        entry = {"tool": tool, "arguments": args, "start": time.time()}
        log = self.work / "calls.jsonl"
        with log.open("a", encoding="utf-8") as stream:
            print(json.dumps(entry), file=stream, flush=True)
            try:
                value = await self.send(tool, args)
            except BaseException as exc:
                print(
                    json.dumps({"failed": tool, "error": str(exc), "end": time.time()}),
                    file=stream,
                )
                raise
            print(json.dumps({"completed": tool, "end": time.time()}), file=stream)
        return value

    async def open(self, path):
        data = await self.call("open_document", path=str(path))
        return data["document_name"]

    async def close(self, doc):
        await self.call("close_document", doc_name=doc, discard_changes=True)

    async def drawing(self, doc):
        args = {"doc_name": doc, "revision": self.rev}
        result = await self.call("export_drawing_package", directory=str(self.work), **args)
        source = Path(result["directory"])
        require(
            source.resolve().parent == self.work and not source.is_symlink(),
            "Unexpected export location",
        )
        source.rename(self.path / "drawing")
        checked = await self.call(
            "verify_drawing_package", directory=str(self.path / "drawing"), **args
        )
        checked["directory"] = "drawing"
        write(self.path / "FC11.json", checked)

    async def plate(self):
        spec = self.job["spec_mm"]
        if self.info["phase"] == "new":
            self.checkpoint("opening")
            if not self.info["parent"]:
                doc = self.info["name"]
                await self.call("create_document", name=doc)
                operation = "create_part_design_plate"
            else:
                # The accepted source is never edited, even in memory.
                copy = self.work / (self.info["name"] + ".FCStd")
                shutil.copyfile(self.root / self.info["parent"]["revision"] / "model.FCStd", copy)
                doc = await self.open(copy)
                operation = "update_plate_parameters"
            self.checkpoint("mutation_pending", doc=doc)
            await self.call(operation, doc_name=doc, values=spec)
        doc = self.info["doc"]
        body = await self.call("inspect_body", doc_name=doc)
        require(
            body["values_mm"] == spec and body["tip"] == "Pocket" and body["solid_count"] == 1,
            "Unconfirmed mutation. Stop and inspect the document.",
        )
        self.checkpoint("measured")
        if not self.versioned:
            mass = await self.call(
                "get_mass_properties", doc_name=doc, obj_name="Body", density_kg_m3=7850
            )
            write(self.path / "mass.json", mass)
        self.checkpoint("exporting")
        outputs = {
            "FCStd": ("save_document_copy", "model.FCStd"),
            "STEP": ("export_step", "plate.step"),
            "STL": ("export_stl", "plate.stl"),
        }
        for fmt in self.job.get("formats", outputs):
            tool, name = outputs[fmt]
            path = self.path / name
            args = {} if tool == "save_document_copy" else {"obj_name": "Body"}
            await self.call(tool, doc_name=doc, path=str(path), **args)
            if tool != "export_stl":
                report = await self.call("validate_geometry", path=str(path), spec=spec)
                write(self.path / (path.suffix[1:] + ".json"), report)
        if not self.versioned:
            await self.drawing(doc)
        await self.close(doc)

    async def assembly(self, doc, catalog):
        kit = self.path / "catalog"
        kit.mkdir()
        shutil.copyfile(catalog / "manifest.json", kit / "manifest.json")
        for item in read(kit / "manifest.json")["items"]:
            name = item["file"]
            require(
                Path(name).name == name and name.endswith(".FCStd") and ":" not in name,
                "Catalog filename",
            )
            source = catalog / name
            require(
                source.resolve().parent == catalog and handoff.sha(source) == item["sha256"],
                "Catalog hash",
            )
            shutil.copyfile(source, kit / name)
        shutil.copyfile(catalog / "LICENSE", kit / "LICENSE")
        names = []
        for sku in PARTS:
            pin = {"catalog_dir": str(kit), "sku": sku, "revision": "1"}
            match = await self.call("search_components", **pin)
            require(match["match"] == "unique", "Ambiguous component")
            part = await self.call(
                "insert_component",
                doc_name=doc,
                sha256=match["items"][0]["sha256"],
                **pin,
            )
            names.append(part["object_name"])
        await self.call(
            "create_assembly",
            doc_name=doc,
            shaft=names[0],
            offsets_mm=dict(zip(names[1:], [5, 3, 35])),
        )
        result = await self.call("solve_assembly", doc_name=doc)
        require(result["solver"]["return_code"] == 0, "Assembly solve failed")
        await self.call("save_document_copy", doc_name=doc, path=str(self.path / "model.FCStd"))
        await self.close(doc)
        doc = await self.open(self.path / "model.FCStd")
        write(
            self.path / "assembly.json",
            await self.call("inspect_assembly", doc_name=doc),
        )
        links = await self.call("audit_component_links", doc_name=doc, catalog_dir=str(kit))
        write(self.path / "links.json", links["links"])
        await self.drawing(doc)
        await self.close(doc)

    async def beam(self, doc):
        obj = {"doc_name": doc, "obj_name": "Box"}
        await self.call(
            "create_object",
            **obj,
            obj_type="Part::Box",
            obj_properties={"Length": 200, "Width": 10, "Height": 10},
            include_screenshot=False,
        )
        await self.call("save_document_copy", doc_name=doc, path=str(self.path / "model.FCStd"))
        for i, (n, load) in enumerate(RUNS):
            run = await self.call(
                "start_beam_study",
                **obj,
                output_dir=str(self.work),
                load=f"{load} N",
                young_mpa=200000,
                poisson=0.3,
                fixed_face="X_MIN",
                refinement=n,
            )
            for _ in range(360):
                await asyncio.sleep(0.2)
                result = await self.call("inspect_beam_study", run_id=run["run_id"])
                require(
                    result["state"] not in ("failed", "cancelled"),
                    "Beam study incomplete",
                )
                if result["state"] == "completed":
                    break
            else:
                raise TimeoutError("Check beam study before continuing")
            src = Path(result["directory"])
            require(
                src.resolve().parent == self.work and src.name == run["run_id"],
                "Unexpected solver path",
            )
            case = self.path / f"solve{i}"
            case.mkdir()
            for name in ("beam.inp", "mesh.inc", "beam.dat", "ccx.log", "inputs.json"):
                shutil.copyfile(src / name, case / name)
            result["directory"] = "."
            write(case / "report.json", result)
        await self.close(doc)

    async def run(self, catalog: Path | None = None, resume: bool = False):
        if self.versioned and self.target.exists():
            previous, result, _ = revisions.verify_chain(self.root, self.rev)
            require(previous == self.job, "Revision already issued for another request")
            return result
        elif self.target.exists():
            require(
                read(self.target / "request.json") == self.job,
                "Revision already issued for another request",
            )
            return verify(self.root, self.rev)
        started = time.time()
        status = await self.send("get_rpc_status", {})
        ready = time.time()
        policy = status["access_policy"]
        require(
            status["version_check"] == "ok"
            and status["gui_dispatch"]["ready"]
            and policy["mode"] == "trusted"
            and any(
                self.workspace.is_relative_to(Path(p).resolve()) for p in policy["project_roots"]
            ),
            "Expected ready trusted listener and permitted directory",
        )
        if self.versioned:
            parent = revisions.parent_info(self.root, self.job)
            self.root.mkdir(parents=True, exist_ok=True)
            revisions.child(self.root, self.work.name)
            if resume:
                handoff.inventory(self.work)
        else:
            if self.rev == "P2":
                verify(self.root, "P1")
            parent = handoff.parent_info(self.root, self.rev)
        if not self.versioned and self.rev == "A1":
            require(catalog is not None, "A1 requires --catalog")
            catalog = catalog.resolve(strict=True)
            require(
                any(catalog.is_relative_to(Path(p)) for p in policy["project_roots"]),
                "Outside project roots",
            )
        self.work.mkdir(exist_ok=resume)
        require(
            not self.work.is_symlink() and not self.work.is_junction(),
            "Linked work directory",
        )
        lock = self.work / "writer.lock"
        lock.touch(exist_ok=False)
        try:
            require(
                not self.path.is_symlink() and not self.path.is_junction(),
                "Linked staging directory",
            )
            with (self.work / "calls.jsonl").open("a", encoding="utf-8") as log:
                print(
                    json.dumps({"tool": "get_rpc_status", "arguments": {}, "start": started}),
                    file=log,
                )
                print(json.dumps({"completed": "get_rpc_status", "end": ready}), file=log)
            if resume:
                handoff.inventory(self.path)
                self.info = read(self.state)
                require(
                    self.info["job"] == self.job and self.info["parent"] == parent,
                    "Brief changed",
                )
                if self.info["phase"] != "sealed":
                    require(
                        (self.versioned or self.rev in PLATES)
                        and self.info["phase"] in ("mutation_pending", "measured")
                        and self.info["server"] == status["server_id"],
                        "Unknown outcome. Inspect before recovery.",
                    )
                self.info["resumes"] += 1
                require(self.info["resumes"] <= 3, "Recovery limit exceeded")
                write(self.state, self.info)
            else:
                self.info = {
                    "job": self.job,
                    "parent": parent,
                    "name": "Job" + uuid.uuid4().hex,
                    "server": status["server_id"],
                    "started": started,
                    "resumes": 0,
                    "agent": self.agent,
                }
                self.checkpoint("new")
                self.path.mkdir()
                write(self.path / "request.json", self.job)
            if self.info["phase"] != "sealed":
                if self.versioned or self.rev in PLATES:
                    await self.plate()
                else:
                    doc = self.info["name"]
                    self.checkpoint("building")
                    await self.call("create_document", name=doc)
                    if self.rev == "A1":
                        await self.assembly(doc, catalog)
                    else:
                        await self.beam(doc)
                self.checkpoint("checking")
                events = [
                    json.loads(line)
                    for line in (self.work / "calls.jsonl").read_text().splitlines()
                ]
                for event in events:
                    for key, arg in event.get("arguments", {}).items():
                        if isinstance(arg, str) and arg.startswith(str(self.root)):
                            event["arguments"][key] = Path(arg).relative_to(self.root).as_posix()
                write(self.path / "calls.json", events)
                result = (
                    revisions.measurements(self.path, self.job)
                    if self.versioned
                    else handoff.check_files(self.path, self.rev)
                )
                record = {
                    "revision": self.rev,
                    "files": handoff.inventory(self.path),
                    "parent": parent,
                    "measurements": result,
                    "agent": self.info["agent"],
                    "elapsed_s": time.time() - self.info["started"],
                    "calls": sum("tool" in event for event in events),
                    "mutation_retries": 0,
                    "resumes": self.info["resumes"],
                }
                if self.versioned:
                    record.update(revisions.metadata(self.job))
                write(self.path / "release.json", record)
                self.checkpoint("sealed", digest=handoff.sha(self.path / "release.json"))
            require(
                handoff.sha(self.path / "release.json") == self.info["digest"]
                and read(self.path / "release.json")["files"] == handoff.inventory(self.path)
                and (
                    revisions.parent_info(self.root, self.job)
                    if self.versioned
                    else handoff.parent_info(self.root, self.rev)
                )
                == parent,
                "Changed before publication",
            )
            if self.versioned:
                require(
                    read(self.path / "request.json") == self.job,
                    "Staged request changed",
                )
                require(
                    revisions.product_dir(self.workspace, self.job["product"]) == self.root
                    and revisions.child(self.root, self.rev) == self.target,
                    "Target changed",
                )
            if parent and not self.versioned:
                verify(self.root, "P1")
            require(not self.target.exists(), "Duplicate release")
            self.path.rename(self.target)
            if self.versioned:
                return revisions.verify_chain(self.root, self.rev)[1]
            return verify(self.root, self.rev)
        finally:
            lock.unlink()


async def run_client(args):
    job = read(args.request)
    check_request(job)
    params = StdioServerParameters(
        command=args.server,
        args=[
            "--host",
            "127.0.0.1",
            "--rpc-port",
            str(args.port),
            "--freecadcmd",
            str(args.freecadcmd),
            "--only-text-feedback",
        ],
        env=dict(os.environ),
    )
    async with stdio_client(params) as io, ClientSession(*io) as client:
        await client.initialize()

        async def send(tool, options):
            return await invoke(client, tool, options)

        return await Delivery(args.root, job, send, args.agent).run(args.catalog, args.resume)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("--freecadcmd", required=True, type=Path)
    parser.add_argument("--server", default="mcp-freecad")
    parser.add_argument("--port", type=int, default=9875)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--agent", default="Structured delivery client")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run_client(args)), indent=2))


if __name__ == "__main__":
    main()
