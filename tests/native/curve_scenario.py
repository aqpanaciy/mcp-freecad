"""Run in separate FreeCADCmd processes to verify native curve and solver data."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import FreeCAD as App
import Part
import Sketcher

POLES = [[0, 0], [4, 12], [12, 8], [16, 0]]
ORIGIN = [7, -3, 11]


def run(root: Path, phase: str) -> None:
    from rpc_server import named_parameters, sketches

    file = root / "Curves.FCStd"
    doc = App.newDocument("Curves") if phase == "write" else App.openDocument(str(file))
    doc.UndoMode = 1
    log = []

    def op(action: str, name: str, ok: bool = True, **opts: Any) -> dict:
        if action == "create":
            opts = {"lines": [], "circles": [], "construction": [], **opts}
        reply = sketches.sketches(doc, action, dict(name=name, **opts))
        log.append(reply)
        assert reply["success"] == ok and not doc.HasPendingTransaction, str(reply)[:500]
        return reply

    def close(actual: list, expected: list) -> None:
        assert math.dist(actual, expected) < 1e-7, (actual, expected)

    def verify() -> None:
        for plane in ("XY", "XZ", "YZ"):

            def world(x: float, y: float, plane: str = plane) -> list:
                delta = {"XY": [x, y, 0], "XZ": [x, 0, y], "YZ": [0, x, y]}[plane]
                return [a + b for a, b in zip(ORIGIN, delta)]

            state = op("inspect", "Curves" + plane, require_closed=False)
            arc, ellipse, curve = state["geometry"]
            assert len({g["geometry_id"] for g in state["geometry"]}) == 3
            assert state["solver_state"] == "under_constrained" and state["dof"] > 0
            assert not state["closed_profile"] and not state["solid_ready"]
            close(state["origin_mm"], ORIGIN)
            for key, point in [("center", [3, 2]), ("start", [8, 2]), ("end", [3, 7])]:
                close(arc[key], [*point, 0])
                close(arc["world"][key], world(*point))
            assert abs(arc["radius"] - 5) < 1e-8 and abs(arc["sweep_deg"] - 90) < 1e-8
            close(ellipse["center"], [25, 10, 0])
            close(ellipse["world"]["center"], world(25, 10))
            close([ellipse["major"], ellipse["minor"]], [8, 3])
            close(ellipse["major_direction"], [math.sqrt(3) / 2, 0.5, 0])
            assert curve["degree"] == 3 and len(curve["samples"]) == 5
            for i in range(5):
                t = i / 4
                # Four clamped cubic poles reduce to the Bernstein polynomial.
                x = 12 * t * (1 - t) ** 2 + 36 * t * t * (1 - t) + 16 * t**3
                y = 36 * t * (1 - t) ** 2 + 24 * t * t * (1 - t)
                close(curve["samples"][i], [x, y, 0])
                close(curve["world"]["samples"][i], world(x, y))
        slot = op("inspect", "Slot")
        assert slot["contour_count"] == 1 and abs(slot["area_mm2"] - 300 - 25 * math.pi) < 1e-4
        assert slot["geometry"][2]["construction"] and slot["solid_ready"]
        assert slot["dof"] > 0 and not slot["fully_constrained"]
        linked = op("inspect", "Linked")
        assert linked["solver_state"] == "fully_constrained" and linked["dof"] == 0
        assert abs(linked["area_mm2"] - math.pi * 49) < 1e-5
        assert linked["expressions"]["Constraints[1]"] == "McpParameters.Mcp_Bore"

    try:
        if phase == "write":
            for plane in ("XY", "XZ", "YZ"):
                op(
                    "create",
                    "Curves" + plane,
                    plane=plane,
                    offset_mm=ORIGIN,
                    arcs=[[3, 2, 5, 0, 90]],
                    ellipses=[[25, 10, 8, 3, 30]],
                    bsplines=[POLES],
                )
            op(
                "create",
                "Slot",
                lines=[[0, -5, 30, -5], [30, 5, 0, 5], [0, 0, 30, 0]],
                construction=[2],
                arcs=[[30, 0, 5, -90, 180], [0, 0, 5, 90, 180]],
                require_closed=True,
            )
            for opts in ({"arcs": [[1, 2, 0, 0, 90]]}, {"bsplines": [POLES[:3]]}):
                assert op("create", "Bad", False, **opts)["mutation_outcome"] == "not_started"
            for lines, code in [
                ([[0, 0, 2, 0], [2, 0, 2, 2]], "OPEN_CONTOUR"),
                ([[0, 0, 4, 4], [4, 4, 0, 4], [0, 4, 4, 0], [4, 0, 0, 0]], "SELF_INTERSECTION"),
            ]:
                bad = op("create", "Bad", False, lines=lines, require_closed=True)
                assert bad["mutation_outcome"] == "rolled_back" and doc.getObject("Bad") is None
                assert code in [e["code"] for e in bad["diagnostics"]["profile_errors"]]
            try:
                sketches.require_profile(doc.CurvesXY)
            except ValueError:
                pass
            else:
                raise AssertionError("Open profile passed the solid guard")
            created = named_parameters.named_parameters(
                doc,
                "create",
                {
                    "bind_plate": False,
                    "definitions": {"Bore": {"dimension": "length", "value": 5, "positive": True}},
                },
            )
            assert created["success"], created
            op("create", "Linked", circles=[[0, 0, 5]])
            op(
                "constrain",
                "Linked",
                kind="Coincident",
                first=0,
                first_pos=3,
                second=-1,
                second_pos=1,
            )
            op("constrain", "Linked", kind="Radius", first=0, parameter="Bore")
            updated = named_parameters.named_parameters(
                doc, "update", {"values": {"Bore": 7}, "add": {}, "remove": []}
            )
            assert updated["success"], updated
            before = op("inspect", "Linked")
            conflict = op("constrain", "Linked", False, kind="Radius", first=0, value_mm=8)
            assert conflict["mutation_outcome"] == "rolled_back", conflict
            assert conflict["diagnostics"]["solver_state"] == "conflict"
            assert conflict["constraint_index"] + 1 in conflict["diagnostics"]["conflicts"]
            assert sketches.restored(before, op("inspect", "Linked"))
            op("create", "Free", lines=[[0, 0, 10, 0]])
            assert op("inspect", "Free", require_closed=False)["dof"] == 4
            op("constrain", "Free", kind="Horizontal", first=0)
            duplicate = op("constrain", "Free", False, kind="Horizontal", first=0)
            assert duplicate["diagnostics"]["solver_state"] == "redundant"
            assert duplicate["constraint_index"] + 1 in duplicate["diagnostics"]["redundant"]
            verify()
            doc.saveAs(str(file))
            # Independently prepared invalid sketches, outside the saved model.
            for kind in ("redundant", "conflict"):
                broken = doc.addObject("Sketcher::SketchObject", "Fixture" + kind)
                broken.addGeometry(Part.LineSegment(App.Vector(), App.Vector(10, 0, 0)))
                for size in (10, 11):
                    rule = (
                        Sketcher.Constraint("Horizontal", 0)
                        if kind == "redundant"
                        else Sketcher.Constraint("DistanceX", 0, float(size))
                    )
                    broken.addConstraint(rule)
                assert broken.solve() != 0
                state = op("inspect", broken.Name, False, require_closed=False)
                assert state["solver_state"] == kind, state
                numbers = state["redundant" if kind == "redundant" else "conflicts"]
                assert 2 in numbers and set(numbers) <= {c["number"] for c in state["constraints"]}
                doc.saveAs(str(root / (kind + ".FCStd")))
                doc.removeObject(broken.Name)
        else:
            doc.recompute()
            names = list(App.listDocuments())
            verify()
            assert op("inspect", "Free", require_closed=False)["dof"] == 3
            assert list(App.listDocuments()) == names and App.ActiveDocument == doc
        print("CURVES_OK", phase)
    finally:
        (root / (phase + ".json")).write_text(json.dumps(log, indent=2))
        App.closeDocument(doc.Name)


if "ADDON_PATH" in globals():
    sys.path.insert(0, globals()["ADDON_PATH"])
    run(Path(globals()["OUTPUT_DIR"]), globals()["PHASE"])
