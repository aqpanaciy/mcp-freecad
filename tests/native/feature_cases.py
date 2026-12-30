"""Shared numeric acceptance cases for native and typed MCP runs."""

import math
from typing import Any


def polygon(points: list) -> list:
    return [[*a, *b] for a, b in zip(points, points[1:] + points[:1])]


def rect(x: int, y: int, w: int, h: int) -> list:
    return polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])


CASES = ["Plate", "Shaft", "Flange", "Bracket", "Shell", "Lofted", "Swept"]


def exercise(call: Any, case: str, read: bool) -> None:
    def feature(kind: str, name: str, **kw: Any) -> dict:
        data = call("set_part_design_feature", name=name, kind=kind, body="Body", **kw)
        if not kw.get("error"):
            assert data["feature"] == name and data["recomputed"] and data["parents"]
            if not kw.get("resize"):
                assert data["tip"] == name
        return data

    def sketch(name: str, **kw: Any) -> None:
        call("create_sketch", name=name, **kw)

    def verify(expected: float) -> dict:
        data = call("inspect_body", body="Body")
        assert abs(data["volume_mm3"] - expected) < 1e-4, (data, expected)
        return data

    def reject(kind: str, name: str, **kw: Any) -> None:
        before = call("inspect_body", body="Body")
        bad = feature(kind, name, error=True, **kw)
        assert bad["feature"] == name and bad["mutation_outcome"] in (
            "rolled_back",
            "not_started",
        ), bad
        assert before == call("inspect_body", body="Body")

    pi = math.pi
    if case == "Plate":
        if read:
            verify(11600)
            return
        sketch("Outline", lines=rect(0, 0, 40, 30))
        feature("Pad", "Block", profile="Outline", size_mm=10)
        verify(12000)
        sketch("Window", lines=rect(10, 10, 10, 10), offset_mm=[0, 0, 10])
        feature("Pocket", "Cut", profile="Window")
        verify(11000)
        feature("Pocket", "Cut", size_mm=4, resize=True)
        verify(11600)
        reject("Pad", "Block", profile="Outline", size_mm=10)
        reject("Pocket", "Missing", profile="Absent")
        reject("Fillet", "Oversize", index=1, size_mm=1000)
        sketch("Split", lines=rect(18, -1, 2, 32), offset_mm=[0, 0, 10])
        reject("Pocket", "SplitBody", profile="Split")
        reject("Groove", "WrongAxis", profile="Split", axis="Z")
    if case == "Shaft":
        if not read:
            call(
                "create_named_parameters",
                definitions={"Journal": {"dimension": "length", "value": 10, "positive": True}},
            )
            lines = polygon([(0, 0), (10, 0), (10, 30), (15, 30), (15, 50), (0, 50)])
            sketch("Turning", plane="XZ", lines=lines)
            for i in range(6):
                call(
                    "add_sketch_constraint",
                    name="Turning",
                    kind="Coincident",
                    first=i,
                    first_pos=2,
                    second=(i + 1) % 6,
                    second_pos=1,
                )
                call(
                    "add_sketch_constraint",
                    name="Turning",
                    kind="Vertical" if i % 2 else "Horizontal",
                    first=i,
                )
            call(
                "add_sketch_constraint",
                name="Turning",
                kind="Coincident",
                first=0,
                first_pos=1,
                second=-1,
                second_pos=1,
            )
            for i, k, v in [
                (0, "DistanceX", None),
                (1, "DistanceY", 30),
                (3, "DistanceY", 20),
                (4, "DistanceX", -15),
            ]:
                call(
                    "add_sketch_constraint",
                    name="Turning",
                    kind=k,
                    first=i,
                    **({"value_mm": v} if v else {"parameter": "Journal"}),
                )
            feature("Revolution", "Turn", profile="Turning", axis="Z")
            verify(7500 * pi)
            sketch("Recess", plane="XZ", lines=rect(13, 38, 4, 4))
            feature("Groove", "Ring", profile="Recess", axis="Z")
        verify(7276 * pi)
        if read:
            call("update_named_parameters", values={"Journal": 11})
            verify(7906 * pi)
    if case == "Flange":
        if not read:
            sketch("Rim", circles=[[0, 0, 50], [0, 0, 15]])
            feature("Pad", "Disk", profile="Rim", size_mm=10)
            sketch("Pilot", circles=[[35, 0, 4]], offset_mm=[0, 0, 15])
            feature("Hole", "Bolt", profile="Pilot", size_mm=8)
            verify((2275 - 16) * pi * 10)
            feature("PolarPattern", "Bolts", source="Bolt", axis="Z", count=6)
            reject("LinearPattern", "Clipped", source="Bolt", axis="X", count=4, pitch_mm=9)
        verify(2179 * pi * 10)
        if read:
            feature("Pad", "Disk", resize=True, size_mm=12)
            verify(2179 * pi * 12)
    if case == "Bracket":
        if not read:
            sketch(
                "AngleSection",
                lines=polygon([(-40, 0), (40, 0), (40, 10), (-34, 10), (-34, 40), (-40, 40)]),
            )
            feature("Pad", "AnglePad", profile="AngleSection", size_mm=20)
            feature("Chamfer", "Bevel", index=1, size_mm=1)
            feature("Fillet", "Round", index=3, size_mm=1)
            before = call("inspect_body", body="Body")
            after = feature("Fillet", "Round", resize=True, size_mm=1.5)
            assert (
                before["features"][-1]["size_mm"] == 1 and after["features"][-1]["size_mm"] == 1.5
            )
            assert len(before["features"]) == len(after["features"])
            reject("Fillet", "Round", resize=True, size_mm=1000)
            for i, (x, y) in enumerate([(10, 3), (-20, 7)]):
                sketch("Guide" + str(i), circles=[[x, y, 1.5]], offset_mm=[0, 0, 25])
                feature("Hole", "Pilot" + str(i), profile="Guide" + str(i), size_mm=3)
                if i == 0:
                    feature("Mirror", "Pair", plane="YZ", source="Pilot0")
                else:
                    feature("LinearPattern", "Row", axis="X", source="Pilot1", count=3, pitch_mm=20)
                verify((980 - 0.5 - (1 - pi / 4) * 2.25 - (2 if i == 0 else 5) * pi * 2.25) * 20)
        else:
            feature("Pad", "AnglePad", resize=True, size_mm=22)
    if case == "Shell":
        if not read:
            sketch("BaseRect", lines=rect(0, 0, 40, 30))
            feature("Pad", "Brick", profile="BaseRect", size_mm=10)
            feature("Thickness", "Walls", index=6, size_mm=2)
        verify(12000 - 36 * 26 * 8)
    if case == "Lofted":
        if not read:
            sketch("Lower", circles=[[0, 0, 5]])
            sketch("Upper", circles=[[0, 0, 10]], offset_mm=[0, 0, 20])
            feature("Loft", "Taper", profile="Lower", section="Upper")
        verify(20 * pi * 175 / 3)
    if case == "Swept":
        if not read:
            sketch("Section", circles=[[0, 0, 3]])
            sketch("Rail", plane="XZ", lines=[[0, 0, 0, 30]])
            feature("Sweep", "Pipe", profile="Section", path="Rail")
        verify(270 * pi)
