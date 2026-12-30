"""Cross-process reference replay on actual FC-17 parts and topology controls."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import FreeCAD as App
import Part


def run(root: Path, phase: str) -> None:
    from feature_scenario import run as build
    from rpc_server import design, named_parameters, sketches
    from rpc_server import references as refs

    if phase == "write":
        build(root, "write")
    events = []
    decisions = []
    path = root / (phase + "-references.json")

    def invoke(action: str, key: str, error: bool = False, **options: Any) -> dict:
        reply = design.design(doc, action, dict(obj_name=body.Name, reference=key, **options))
        assert reply["success"] != error and not doc.HasPendingTransaction, str(reply)[:360]
        events.append([case, action, key, reply])
        return reply

    def fail_write(action: str, key: str, **kwargs: Any) -> None:
        # Interrupt after storage has changed, inside the native undo transaction.
        class Interrupted:
            failed = False

            def __getattr__(self, name: str) -> Any:
                return getattr(doc, name)

            def recompute(self) -> None:
                if not self.failed:
                    self.failed = True
                    raise RuntimeError("interrupted reference write")
                doc.recompute()

        prior = getattr(body, refs.PROP, None)
        failure = refs.operate(
            Interrupted(), action, dict(obj_name=body.Name, reference=key, **kwargs)
        )
        events.append([case, action, key, failure])
        assert failure["mutation_outcome"] == "rolled_back" and not doc.HasPendingTransaction, (
            failure
        )
        assert getattr(body, refs.PROP, None) == prior

    def select(key: str, prefix: str, test: Any) -> None:
        hits = [
            i for i, e in enumerate(refs.elements(refs.local_shape(body), prefix), 1) if test(e)
        ]
        assert len(hits) == 1, (case, key, hits)
        reply = invoke("capture", key, subelement=prefix + str(hits[0]))
        assert reply["status"] == "found"

    def resolve(key: str, status: str = "found") -> dict:
        r = invoke("resolve", key)
        assert r["status"] == status, (case, key, status, r["status"])
        selected = r["selected"]
        old = r["record"]["current"]["subelement"]
        decisions.append([case, key, status, old, selected["subelement"] if selected else None])
        return r

    def center(e: Any, v: list) -> bool:
        return math.dist(list(e.CenterOfMass), v) < 1e-6

    def point(e: Any, v: list) -> bool:
        return math.dist(list(e.Point), v) < 1e-6

    def feature(kind: str, name: str, **opts: Any) -> None:
        result = design.design(doc, "feature", dict(body="Body", name=name, kind=kind, **opts))
        assert result["success"], result

    try:
        for case in ("Shaft", "Flange", "Bracket", "Controls"):
            initial = root / (case + ".FCStd")
            file = root / (case + "Refs.FCStd")
            if phase == "write" and case == "Controls":
                doc = App.newDocument(case)
                body = doc.addObject("Part::Feature", "Support")
                body.Shape = Part.makeBox(40, 30, 10)
            else:
                doc = App.openDocument(str(initial if phase == "write" else file))
                body = doc.Support if case == "Controls" else doc.Body
            doc.UndoMode = 1
            doc.recompute()
            if phase == "write":
                if case == "Shaft":
                    select(
                        "GrooveWall",
                        "Face",
                        lambda e: (
                            isinstance(e.Surface, Part.Cylinder)
                            and abs(e.Surface.Radius - 13) < 1e-6
                        ),
                    )
                    select("End", "Face", lambda e: center(e, [0, 0, 50]))
                elif case == "Flange":
                    select(
                        "Rim",
                        "Edge",
                        lambda e: isinstance(e.Curve, Part.Circle) and center(e, [35, 0, 0]),
                    )
                    select(
                        "Hub",
                        "Face",
                        lambda e: (
                            isinstance(e.Surface, Part.Cylinder)
                            and abs(e.Surface.Radius - 15) < 1e-6
                        ),
                    )
                elif case == "Bracket":
                    select("Corner", "Vertex", lambda e: point(e, [-39, 0, 0]))
                    select("Side", "Face", lambda e: center(e, [40, 5.75, 10]))
                else:
                    fail_write("capture", "Interrupted", subelement="Face1")
                    select("Top", "Face", lambda e: center(e, [20, 15, 10]))
                doc.saveAs(str(file))
            for key in refs.stored(body):
                resolve(key)
            if case == "Shaft":
                update = named_parameters.named_parameters(
                    doc, "update", dict(values={"Journal": 11}, add={}, remove=[])
                )
                assert update["success"], update
                assert abs(body.Shape.Volume - 7906 * math.pi) < 1e-4
                for key in ("GrooveWall", "End"):
                    resolve(key)
            elif case == "Flange":
                feature("Pad", "Disk", resize=True, size_mm=12)
                resolve("Rim")
                doc.Bolts.Occurrences = 8
                before = getattr(body, refs.PROP)
                assert invoke("resolve", "Rim", True)["status"] == "lost"
                assert (
                    invoke("capture", "Stale", True, subelement="Edge9")["mutation_outcome"]
                    == "not_started"
                )
                assert getattr(body, refs.PROP) == before
                doc.recompute()
                assert abs(body.Shape.Volume - (2275 - 128) * 12 * math.pi) < 1e-4
                resolve("Rim")
                doc.Bolts.Occurrences = 6
                doc.recompute()
                r = sketches.sketches(
                    doc,
                    "create",
                    dict(
                        name="Additional",
                        lines=[],
                        circles=[[24, 0, 2]],
                        construction=[],
                        offset_mm=[0, 0, 15],
                    ),
                )
                assert r["success"], r
                # Insert upstream of the original pilot, rather than appending to the Tip.
                body.insertObject(doc.Additional, doc.Bolt, False)
                prior = doc.addObject("PartDesign::Hole", "Prior")
                body.insertObject(prior, doc.Bolt, False)
                prior.Profile = doc.Additional
                prior.DepthType = "ThroughAll"
                prior.Diameter = 4
                body.Tip = doc.Bolts
                doc.recompute()
                assert doc.Bolt.BaseFeature == prior and prior.BaseFeature == doc.Disk
                assert abs(body.Shape.Volume - 2175 * 12 * math.pi) < 1e-4
                rim = resolve("Rim")["selected"]
                assert center(body.Shape.getElement(rim["subelement"]), [35, 0, 0])
                body.Placement = App.Placement(
                    App.Vector(7, -3, 11), App.Rotation(App.Vector(0, 0, 1), 90)
                )
                doc.recompute()
                rim = resolve("Rim")["selected"]
                assert math.dist(rim["world"]["center"], [7, 32, 11]) < 1e-6
                feature("Chamfer", "Guarded", reference="Rim", size_mm=0.25)
                assert doc.Guarded.Base[1] == [rim["subelement"]]
            elif case == "Bracket":
                feature("Pad", "AnglePad", resize=True, size_mm=22)
                resolve("Corner")
                doc.Row.Occurrences = 4
                doc.recompute()
                assert body.Shape.isValid() and len(body.Shape.Solids) == 1
                resolve("Corner")
            else:
                box = Part.makeBox(40, 30, 10)
                split = box.cut(Part.makeBox(10, 32, 2, App.Vector(15, -1, 9)))
                body.Shape = Part.makeBox(40, 30, 9)
                doc.recompute()
                resolve("Top", "lost")
                body.Shape = split
                doc.recompute()
                divided = resolve("Top", "lost")
                tops = [
                    c for c in divided["candidates"] if abs(c["local"]["center"][2] - 10) < 1e-6
                ]
                assert len(tops) == 2
                select("Half", "Face", lambda e: center(e, [7.5, 15, 10]))
                body.Shape = box
                doc.recompute()
                resolve("Half", "lost")
                resolve("Top")
                body.Shape = box.cut(Part.makeCylinder(3, 10, App.Vector(20, 15, 0)))
                doc.recompute()
                select("Center", "Face", lambda e: isinstance(e.Surface, Part.Cylinder))
                body.Shape = box.cut(Part.makeCylinder(3, 10, App.Vector(10, 15, 0))).cut(
                    Part.makeCylinder(3, 10, App.Vector(30, 15, 0))
                )
                doc.recompute()
                pair = resolve("Center", "ambiguous")["candidates"]
                assert len(pair) == 2 and all(c["match"] == "similar" for c in pair)
                assert sorted(round(c["local"]["center"][0]) for c in pair) == [10, 30]
                before = getattr(body, refs.PROP)
                chosen = min(pair, key=lambda c: c["local"]["center"][0])
                invoke("reassign", "Center", True, choice=chosen["choice"], confirm=False)
                invoke("reassign", "Center", True, choice=tops[0]["choice"], confirm=True)
                assert before == getattr(body, refs.PROP)
                fail_write("reassign", "Center", choice=chosen["choice"], confirm=True)
                changed = invoke("reassign", "Center", choice=chosen["choice"], confirm=True)
                assert len(changed["record"]["history"]) == 1
                invoke("reassign", "Center", True, choice=chosen["choice"], confirm=True)
                assert (
                    math.dist(resolve("Center")["selected"]["local"]["center"], [10, 15, 5]) < 1e-6
                )
            if phase == "write":
                doc.saveAs(str(root / (case + "Changed.FCStd")))
            App.closeDocument(doc.Name)
        assert any(row[2] == "found" and row[3] != row[4] for row in decisions), decisions
        if phase == "read":
            assert decisions == json.loads((root / "write-decisions.json").read_bytes())
        print("REFERENCES_OK", phase)
    finally:
        path.write_text(json.dumps(events, indent=2))
        (root / (phase + "-decisions.json")).write_text(json.dumps(decisions, indent=2))


if "ADDON_PATH" in globals():
    sys.path[:0] = [globals()["ADDON_PATH"], str(Path(__file__).parent)]
    run(Path(globals()["OUTPUT_DIR"]), globals()["PHASE"])
