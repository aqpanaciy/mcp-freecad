"""Exercise the same validator used by MCP against released files in fresh processes."""
import hashlib
import json
from pathlib import Path
from typing import Any

from freecad_mcp.headless import run_headless
from freecad_mcp.validation import validate

SPECS = {"P1": dict(L=100, W=60, T=5, D=6, E=10), "P2": dict(L=120, W=70, T=8, D=8, E=10)}
DEFECTS = {"three.FCStd": "holes", "shifted.FCStd": "hole1.center", "shifted.step": "hole1.center",
           "blind.step": "hole1.through", "extra.FCStd": "bodies", "thick.FCStd": "thickness",
           "marker.FCStd": "body_link", "square.step": "outer_loops", "unbound.FCStd": "bindings"}


def markdown(report: dict[str, Any]) -> str:
    lines = ["# " + report["status"], "", "| Metric | Expected | Actual | Unit | Tolerance | Reason |",
             "|---|---|---|---|---|---|"]
    for row in report["checks"]:
        cells = [row[k] for k in ("metric", "expected", "actual", "unit", "tolerance", "reason")]
        lines.append("| " + " | ".join(str(c) if c is not None else "—" for c in cells) + " |")
    return "\n".join(lines)


def exercise(root: Path, command: list[str], repeat: int = 1) -> None:
    scenario = Path(__file__).with_name("validation_samples.py").resolve()
    addon = scenario.parents[2] / "addon/FreeCADMCP"
    for name, spec in SPECS.items():
        (root / (name+".json")).write_text(json.dumps(spec, indent=2))
    options = dict(ADDON_PATH=str(addon), OUTPUT_DIR=str(root), SPECS=SPECS)
    result = run_headless(f"import runpy; runpy.run_path({str(scenario)!r}, init_globals={options!r})", 60, command)
    assert result["success"] and "SAMPLES_READY" in result["output"], result["output"][-600:]
    valid = [name+suffix for name in SPECS for suffix in (".FCStd", ".step")]
    for file in valid + list(DEFECTS):
        path = root / file
        spec = json.loads((root / (path.stem if file in valid else "P1")).with_suffix(".json").read_text())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        previous = None
        for index in range(repeat):
            report = validate(path, spec, command, 60)
            target = root / f"{file}.{index+1}"
            Path(str(target)+".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            Path(str(target)+".md").write_text(markdown(report), encoding="utf-8")
            assert previous is None or previous == report, file
            previous = report
            assert digest == report["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
            failed = {c["metric"] for c in report["checks"] if not c["passed"]}
            print(file, index+1, report["status"], sorted(failed)[:6], flush=True)
            if file in valid:
                assert report["success"] and not failed, (file, failed)
            else:
                assert not report["success"] and DEFECTS[file] in failed, (file, failed)
                if file.startswith(("shifted", "square")):
                    assert "volume" not in failed
                if file == "extra.FCStd":
                    assert next(c["actual"] for c in report["checks"] if c["metric"] == "extra_solids") == 1
                if file.startswith("unbound"):
                    assert failed == {"bindings"}, failed
