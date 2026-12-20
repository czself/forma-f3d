import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
from part import Hole, Part, demo


class PartTests(unittest.TestCase):
    def test_group_move_and_copy_are_atomic(self):
        plate = Part(holes=[Hole(-30, 5, 6, 9, 10, 3), Hole(0, 5, 4, length=16, angle=45)])
        before = plate.dumps()
        # 移动后首孔占据原槽的位置，两者要同时校验。
        moved = plate.translate([0, 1], 30, 0)
        self.assertEqual(moved.holes, [Hole(0, 5, 6, 9, 10, 3), Hole(30, 5, 4, length=16, angle=45)])
        copied = moved.translate([1, 0], -5, -20.25, copy=True)
        self.assertEqual(copied.holes[2:], [Hole(25, -15.25, 4, length=16, angle=45),
                                           Hole(-5, -15.25, 6, 9, 10, 3)])
        self.assertEqual(Part.loads(copied.dumps()), copied)
        for selection, dx in [([0], 30), ([0, 1], 59), ([0, 1], math.inf),
                              ([0, 0], 5), ([], 5), ([-1], 5), ([True], 5)]:
            with self.subTest(selection=selection, dx=dx), self.assertRaises(ValueError):
                plate.translate(selection, dx, 0)
        with self.assertRaisesRegex(ValueError, "重叠"):
            plate.translate([0, 1], 30, 0, copy=True)
        self.assertEqual(plate.dumps(), before)

    def test_relation_reference_and_distribution(self):
        plate = Part(holes=[Hole(30, 20, 6, 8, 12, 2), Hole(-30, -20, 8),
                            Hole(-5, 6, 4, length=14, angle=-20)])
        self.assertEqual([h.y for h in plate.relate([1, 0, 2], "horizontal").holes], [-20] * 3)
        self.assertEqual([h.x for h in plate.relate([2, 1, 0], "vertical").holes], [-5] * 3)
        equal = plate.relate([1, 2, 0], "diameter")
        self.assertEqual(equal.holes, [Hole(30, 20, 8, 8, 12, 2), Hole(-30, -20, 8),
                                       Hole(-5, 6, 8, length=14, angle=-20)])
        spaced = plate.relate([0, 1, 2], "distribute_x").relate([1, 2, 0], "distribute_y")
        self.assertEqual(spaced.holes[:2], plate.holes[:2])
        self.assertEqual(spaced.holes[2], Hole(0, 0, 4, length=14, angle=-20))
        self.assertEqual(plate.holes[2], Hole(-5, 6, 4, length=14, angle=-20))
        slots = Part(holes=[Hole(24, 0, 4, length=20, angle=30), Hole(-24, 0, 6, length=14)])
        self.assertEqual(slots.relate([0, 1], "parallel").holes[1].angle, 30)

    def test_constraints_follow_plate_and_hole_edits(self):
        from dataclasses import replace
        from sketch_relations import delete_holes
        plate=(demo().constrain([0],"left").constrain([0],"bottom")
               .constrain([0,1],"mirror_x").constrain([0,2],"mirror_y")
               .constrain([2,3],"mirror_x").constrain([0,1,2,3],"diameter"))
        shifted=Part.loads(plate.dumps()).changed(width=160,height=100)
        resized=shifted.changed(holes=[*shifted.holes[:-1],replace(shifted.holes[-1],diameter=8)])
        self.assertEqual(resized.holes,[Hole(x,y,8) for y in (-30,30) for x in (-60,60)])
        with self.assertRaisesRegex(ValueError,"冲突"):
            resized.translate(0,1,0)
        removed=delete_holes(resized,[0])
        self.assertEqual(removed.constraints[-1]["ids"],[0,1,2])
        self.assertEqual(removed,Part.loads(removed.dumps()))
        line=Part(holes=[Hole(x,0,5) for x in (-35,-5,35)]).constrain([0,1,2],"distribute_x")
        self.assertEqual([h.x for h in line.translate(0,6,0).holes],[-29,3,35])

    def test_invalid_relations_preserve_original(self):
        plate = Part(holes=[Hole(0, 0, 12), Hole(0, 20, 4, length=10), Hole(0, -20, 6)])
        before = plate.dumps()
        for selection, relation in [([0, 1], "diameter"), ([0, 2], "horizontal"),
                                    ([0, 1], "parallel"), ([0, 1, 2], "distribute_x"),
                                    ([0, 1], "distribute_y"), ([0], "vertical")]:
            with self.subTest(relation=relation), self.assertRaises(ValueError):
                plate.relate(selection, relation)
        self.assertEqual(plate.dumps(), before)

    def test_group_pattern_and_mirror(self):
        plate = Part(holes=[Hole(-26, 12, 4, length=10, angle=20), Hole(-12, 22, 6)])
        mirrored = plate.mirror([0, 1], "左右")
        self.assertEqual(mirrored.holes[2:], [Hole(26, 12, 4, length=10, angle=160), Hole(12, 22, 6)])
        self.assertEqual(plate.pattern([0, 1], 2, 30, 0), plate.translate([0, 1], 30, 0, copy=True))
        rotated = plate.pattern([0, 1], 4, circular=True)
        self.assertEqual(rotated.holes[2:4], [Hole(-12, -26, 4, length=10, angle=110), Hole(-22, -12, 6)])
        self.assertEqual(len(rotated.holes), 8)
        for count in (1, 65, 3.5):
            with self.assertRaises(ValueError):
                plate.pattern([0, 1], count, circular=True)
        with self.assertRaisesRegex(ValueError, "重叠"):
            plate.pattern([0, 1], 2, 14, 10)

    def test_mirror_preserves_bore_steps_and_slot_axes(self):
        plate=Part(holes=[Hole(30,18,8,10,14,4)])
        mirrored=plate.mirror(0,"四角")
        self.assertEqual(mirrored.holes, [Hole(x,y,8,10,14,4)
                         for x,y in [(30,18),(-30,18),(30,-18),(-30,-18)]])
        self.assertEqual(len(plate.holes),1)
        slot=Part(holes=[Hole(-30,20,6,4,length=22,angle=-35)])
        reflected=slot.mirror(0,"四角")
        self.assertEqual([h.angle for h in reflected.holes],[-35,35,35,-35])
        self.assertEqual(Part.loads(reflected.dumps()),reflected)
        for h,(sx,sy) in zip(reflected.holes,[(1,1),(-1,1),(1,-1),(-1,-1)]):
            for x,y in slot.holes[0].endpoints():
                self.assertLess(min(math.dist((sx*x,sy*y),p) for p in h.endpoints()),1e-8)

    def test_mirror_rejects_duplicate_and_colliding_features(self):
        with self.assertRaisesRegex(ValueError,"中心线"):
            Part(holes=[Hole(0,20,4)]).mirror(0,"左右")
        self.assertEqual(Part(holes=[Hole(0,20,4)]).mirror(0,"上下").holes[1],Hole(0,-20,4))
        with self.assertRaisesRegex(ValueError,"重叠"):
            demo().mirror(0,"四角")
        with self.assertRaisesRegex(ValueError,"相切"):
            Part(holes=[Hole(5,0,10)]).mirror(0,"左右")

    def test_old_project_and_new_features_round_trip(self):
        old = json.loads(demo().dumps())
        old["holes"] = [{"x": 0, "y": 0, "diameter": 10, "depth": 0}]
        part = Part.loads(json.dumps(old))
        self.assertEqual(part.holes, [Hole(0, 0, 10)])
        part.holes.extend([Hole(36, 0, 8, 9, 14, 3), Hole(-36, 0, 6, length=30, angle=-40)])
        self.assertEqual(Part.loads(part.dumps()), part)

    def test_invalid_sizes(self):
        for hole in [
            Hole(0, 0, 8, counterbore=14),
            Hole(0, 0, 8, counter_depth=3),
            Hole(0, 0, 8, 0, 8, 3),
            Hole(0, 0, 8, 0, 14, 12),
            Hole(0, 0, 8, 4, 14, 4),
            Hole(0, 0, 8, 4, 14, 2, 20),
            Hole(0, 0, 8, length=8),
            Hole(0, 0, 8, length=-1),
            Hole(0, 0, 8, length=24, angle=math.nan),
        ]:
            with self.subTest(hole=hole), self.assertRaises(ValueError):
                Part(holes=[hole]).validate()

    def test_profile_limits_use_outer_radius_and_slot_ends(self):
        for hole in [Hole(52, 0, 6, 0, 14, 3), Hole(0, 0, 8, length=78, angle=90),
                     Hole(48, 28, 8, length=26, angle=45)]:
            with self.subTest(hole=hole), self.assertRaises(ValueError):
                Part(holes=[hole]).validate()
        with self.assertRaises(ValueError):
            Part(profile="circle", holes=[Hole(50, 0, 8, length=60, angle=90)]).validate()

    def test_slots_cross_touch_and_pass_nearby(self):
        slot = Hole(0, 0, 8, length=60)
        for other in [Hole(0, 0, 8, length=60, angle=90), Hole(0, 8, 8, length=40),
                      Hole(0, 11, 6, 0, 14, 2), Hole(34, 0, 8)]:
            with self.subTest(hole=other), self.assertRaises(ValueError):
                Part(holes=[slot, other]).validate()
        Part(holes=[slot, Hole(0, 8.1, 8, length=40)]).validate()

    def test_rotated_tangency(self):
        angle = math.radians(64)
        first = Hole(0, 0, 8, length=36, angle=64)
        second = Hole(-8*math.sin(angle), 8*math.cos(angle), 8, length=16, angle=64)
        with self.assertRaises(ValueError):
            Part(holes=[first, second]).validate()

    def test_cut_volumes_and_step(self):
        forma = next(base / "node_modules/forma-3d/bin/forma.mjs" for base in [ROOT, ROOT.parent]
                     if (base / "node_modules/forma-3d/bin/forma.mjs").is_file())
        # 两个台阶孔的总深分别为 12 和 8。槽宽 10，总长 38。
        for slot_depth in (0, 4):
            part = Part(corner=0, edge=0, holes=[
                Hole(-36, 0, 8, 0, 14, 3),
                Hole(36, 0, 8, 8, 14, 3),
                Hole(0, 0, 10, slot_depth, length=38, angle=22),
            ])
            with self.subTest(slot_depth=slot_depth), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "result.step"
                result = subprocess.run(
                    ["node", forma, "eval", "--scene", "--strict", "--json", "--out", path],
                    input=part.script(), text=True, capture_output=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                stats = json.loads(result.stdout)["parts"]["part"]
                self.assertTrue(stats["watertight"])
                self.assertEqual(stats["components"], 1)
                self.assertEqual(stats["genus"], 1 if slot_depth else 2)
                expected = math.pi * (4**2 * (12 + 8) + (7**2 - 4**2) * 6)
                expected += (slot_depth or 12) * (math.pi * 5**2 + 28 * 10)
                removed = 120 * 80 * 12 - stats["volume"]
                self.assertAlmostEqual(removed, expected, delta=expected * 0.001)
                self.assertIn("MANIFOLD_SOLID_BREP", path.read_text())


if __name__ == "__main__":
    unittest.main()
