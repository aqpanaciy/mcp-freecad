"""Versioned plate requests and offline verification of a product's revision chain."""

import re
import sys
from pathlib import Path

from .handoff import inventory, read, require, sha
from .validation import matches, references

FORMATS = {"FCStd": ("model.FCStd", "FCStd.json"), "STEP": ("plate.step", "step.json")}
FIELDS = {
    "schema",
    "family",
    "product",
    "revision",
    "parent",
    "unit",
    "spec_mm",
    "tolerances",
    "formats",
}


def identifier(value: str) -> None:
    require(
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value)
        and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", value, re.IGNORECASE),
        "Invalid or reserved ID",
    )


def positive(value: object) -> bool:
    return type(value) in (float, int) and 0 < value <= sys.float_info.max


def validate(job: dict) -> None:
    require(job.get("schema") == "plate/1", "Unsupported request schema")
    require(
        set(job) == FIELDS and job["family"] == "four-hole-plate",
        "Invalid fields or family",
    )
    for field in ("product", "revision"):
        identifier(job[field])
    if job["parent"] is not None:
        identifier(job["parent"])
        require(job["parent"].lower() != job["revision"].lower(), "Self parent")
    require(job["unit"] == "mm", "Unsupported unit, expected mm")
    spec = job["spec_mm"]
    require(isinstance(spec, dict), "Expected spec_mm object")
    require(spec.get("T") is not None, "Clarification required: what is thickness T in mm?")
    require(
        set(spec) == set("LWTDE") and all(map(positive, spec.values())),
        "Supply positive finite L,W,T,D,E in mm",
    )
    require(spec["E"] > spec["D"] / 2, "Hole breaks edge: require E > D/2")
    require(
        min(spec["L"], spec["W"]) > 2 * spec["E"] + spec["D"],
        "Holes overlap or touch: require min(L,W) - 2E > D",
    )
    area = float(spec["L"]) * spec["W"]
    require(positive(area) and positive(area * spec["T"]), "Non-finite plate volume")
    tol = job["tolerances"]
    require(
        isinstance(tol, dict)
        and set(tol) == {"linear_mm", "volume_relative"}
        and all(map(positive, tol.values())),
        "Expected positive finite tolerances",
    )
    formats = job["formats"]
    require(
        isinstance(formats, list)
        and formats
        and all(isinstance(k, str) and k in FORMATS for k in formats)
        and len(formats) == len(set(formats)),
        "Unsupported or duplicate format. Choose FCStd and/or STEP. Drawings unavailable.",
    )


def child(root: Path, name: str) -> Path:
    """Reject links, Windows short aliases and case collisions before writing."""
    path = root / name
    require(not path.is_symlink() and not path.is_junction(), "Linked path")
    if root.exists():
        names = [p.name for p in root.iterdir() if p.name.casefold() == name.casefold()]
        require(names == ([name] if path.exists() else []), "Name collision")
    return path


def product_dir(root: Path, product: str) -> Path:
    identifier(product)
    folder = child(child(root, "products"), product)
    require(not folder.exists() or folder.is_dir(), "Occupied product ID")
    return folder


def measurements(folder: Path, job: dict) -> dict:
    spec = job["spec_mm"]
    tol = job["tolerances"]
    expected = {"request.json", "calls.json"}
    for fmt in job["formats"]:
        expected.update(FORMATS[fmt])
    require(set(inventory(folder)) == expected, "Missing or unexpected delivery files")
    calls = [e for e in read(folder / "calls.json") if "tool" in e]
    mutation = "update_plate_parameters" if job["parent"] else "create_part_design_plate"
    operations = [
        e for e in calls if e["tool"] in ("update_plate_parameters", "create_part_design_plate")
    ]
    require(
        len(operations) == 1
        and operations[0]["tool"] == mutation
        and operations[0]["arguments"]["values"] == spec,
        "Unexpected plate mutation",
    )
    result = {}
    for fmt in job["formats"]:
        filename, report = FORMATS[fmt]
        data = read(folder / report)
        require(
            data["status"] == "accepted"
            and data["success"] is True
            and data["format"] == fmt
            and data["spec_mm"] == spec
            and data["sha256"] == sha(folder / filename),
            f"Invalid {fmt} source",
        )
        checks = {c["metric"]: c for c in data["checks"]}
        refs = references(spec, fmt == "FCStd")
        require(
            len(data["checks"]) == len(checks) == len(refs) and checks.keys() == refs.keys(),
            "Incomplete geometry checks",
        )
        for key, (target, unit, limit) in refs.items():
            check = checks[key]
            if unit == "mm":
                limit = min(limit, tol["linear_mm"])
            if unit == "mm³":
                limit = min(limit, target * tol["volume_relative"])
            require(
                check["passed"] is True and matches(target, check["actual"], limit),
                f"{fmt} outside tolerance: {key}",
            )
        result[fmt] = {
            key: checks[key]["actual"] for key in ("volume", "centroid", "bounds", "holes")
        }
    return result


def metadata(job: dict) -> dict:
    return {
        "schema": "release/1",
        **{k: job[k] for k in ("family", "product", "revision")},
    }


def link(job: dict, previous: dict, digest: str) -> dict:
    require("FCStd" in previous["formats"], "Parent needs a native FCStd tree")
    old = previous["spec_mm"]
    return {
        "revision": previous["revision"],
        "manifest_sha256": digest,
        "changes_mm": {k: [old[k], v] for k, v in job["spec_mm"].items() if old[k] != v},
    }


def verify_chain(folder: Path, revision: str) -> tuple[dict, dict, str]:
    """Walk backwards without recursion and validate each edge against the original request."""
    seen = set()
    child_job = child_record = None
    while True:
        identifier(revision)
        require(revision not in seen, "Revision cycle")
        seen.add(revision)
        directory = child(folder, revision)
        manifest = child(directory, "release.json")
        files = inventory(directory)
        record = read(manifest)
        require(
            record["files"] == files and "request.json" in files,
            "File inventory mismatch",
        )
        job = read(directory / "request.json")
        validate(job)
        require(
            job["revision"] == revision
            and job["product"] == folder.name
            and all(record[k] == v for k, v in metadata(job).items()),
            "Wrong identity",
        )
        result = measurements(directory, job)
        require(result == record["measurements"], "Measurements changed")
        digest = sha(manifest)
        if child_job is None:
            head = (job, result, digest)
        else:
            require(child_record["parent"] == link(child_job, job, digest), "Stale parent")
        if job["parent"] is None:
            require(record["parent"] is None, "Unexpected parent")
            return head
        child_job, child_record = job, record
        revision = job["parent"]


def parent_info(folder: Path, job: dict) -> dict | None:
    if job["parent"] is None:
        return None
    previous, _, digest = verify_chain(folder, job["parent"])
    return link(job, previous, digest)
