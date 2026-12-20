"""真 STEP 面、复合配合、装配历史、MCP 和旧版本往返。所有输入均为教学件。"""
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
SAMPLE = ROOT / "docs/示例"
sys.path.insert(0, str(BIN))
import layout_extra as extra
import layout_model as model
import mate_rules


def item(kind, own, other, gap=0, flip=False, ref=1):
    return {"index": ref, "own": own, "other": other, "type": kind, "distance": gap, "flip": flip}


def world(pose, point):
    delta = [p - c for p, c in zip(point, pose["origin"])]
    return [c + d + sum(a*b for a, b in zip(row, delta))
            for c, d, row in zip(pose["origin"], pose["shift"], pose["matrix"])]


class MateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.one = model.copy_source(self.folder, SAMPLE / "02-沉孔槽板.step", 1)
        self.two = model.copy_source(self.folder, SAMPLE / "06-侧孔底座.step", 2)
        self.free = [model.empty_pose(1, "孔板"), model.empty_pose(2, "底座")]
        self.serial = 0
        self.faces = [self.tool("mate-faces", path)["faces"] for path in (self.one, self.two)]
        self.top = max(self.faces[0], key=lambda f: f["center"][2])["id"]
        self.bottom = max(self.faces[1], key=lambda f: f["area"])["id"]
        self.bore = self.face(0, [-40, -20, 6])
        self.shaft = self.face(1, [0, 0, 12])
        self.plane = item("plane", self.bottom, self.top, 2)
        self.axis = item("axis", self.shaft, self.bore)

    def face(self, index, center):
        return next(f["id"] for f in self.faces[index] if f["center"] == center)

    def tool(self, *args, data=None, ok=True):
        result = subprocess.run([model.TOOL, *args], cwd=self.folder, input=json.dumps(data),
                                text=True, capture_output=True, timeout=35)
        if not ok:
            self.assertNotEqual(result.returncode, 0)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def solve(self, parts, ok=True):
        self.serial += 1
        step = self.folder / f"结果{self.serial}.step"
        result = self.tool("assemble", step, data=parts, ok=ok)
        if ok:
            mate_rules.check_report(parts, result)
            metrics = self.tool("inspect", step)["metrics"]
            self.assertTrue(metrics["valid"])
            self.assertEqual(metrics["bodies"], len(parts))
            self.assertEqual(metrics["size"], result["size"])
        else:
            self.assertFalse(step.exists())
        return result

    def setup(self, *rules, spin=0):
        return extra.with_mates(self.free, self.solve(self.free), 1, list(rules), spin)

    def close_point(self, a, b):
        self.assertLess(math.dist(a, b), 2.e-5, (a, b))

    def test_catalog_and_spans(self):
        mesh = self.folder / "faces.dat"
        info = self.tool("mate-faces", self.two, mesh)
        self.assertEqual(info["unit"], "mm")
        self.assertEqual(info["faces"], self.faces[1])
        self.assertEqual(len(info["spans"]), 1)
        self.assertEqual(mesh.read_bytes()[:4], b"FFP1")
        self.assertIn("占用", self.tool("mate-faces", self.two, mesh, ok=False))
        top = next(f for f in self.faces[0] if f["id"] == self.top)
        self.assertEqual(top["axis"], [0, 0, 1])
        self.assertEqual(top["center"], [0, 0, 16])
        self.assertEqual(len(self.faces[1]), 15)

    def test_compound_and_reference_motion(self):
        parts = self.setup(self.plane, self.axis, spin=30)
        second = self.solve(parts)["components"][1]
        self.close_point(second["shift"], [-40, -20, 18])
        self.assertEqual(second["constraints"], {"freeTranslation": 0, "freeSpin": True, "errors": [0., 0.]})
        self.assertAlmostEqual(second["matrix"][0][0], math.sqrt(3)/2)
        parts[0]["rotation"] = [83, -32, 138]
        parts[0]["offset"] = [17, -33, 42]
        result = self.solve(parts)
        first, shifted = result["components"]
        for pt in ([0, 0, 0], [1, 0, 0], [0, 1, 5]):
            self.close_point(world(shifted, pt), world(first, world(second, pt)))
        detached = extra.detached(parts, result, 1)
        self.assertNotIn("mates", detached[1])
        after = self.solve(detached)
        self.close_point(after["size"], result["size"])
        for pt in ([0, 0, 0], [0, 0, 2], [5, 0, -11]):
            self.close_point(world(after["components"][1], pt), world(shifted, pt))

    def test_retarget_and_remove_one_without_drift(self):
        self.free.insert(1, model.empty_pose(1,"另一个孔板"))
        self.free[1]["rotation"] = [0,0,75]
        self.free[1]["offset"] = [300, 0, 0]
        parts = extra.with_mates(self.free,self.solve(self.free),2,[self.plane,self.axis],25)
        result = self.solve(parts)
        previous = result["components"][2]
        for ref in (1,2):
            changed = extra.with_mates(parts,result,2,[dict(self.plane,index=ref)],25)
            current = self.solve(changed)["components"][2]
            for point in ([0, 0, 0], [0, 0, 2], [13, 0, 6]):
                self.close_point(world(previous,point),world(current,point))

    def test_multiple_nonparallel_planes_and_descendants(self):
        # Three orthogonal face contacts completely fix a rigid part.
        other_x = self.face(0, [60, 0, 7.5])
        own_x = self.face(1, [-50, 0, 7])
        other_y = self.face(0, [0, 40, 7.5])
        own_y = self.face(1, [0, -35, 7])
        parts = self.setup(self.plane, item("plane", own_x, other_x), item("plane", own_y, other_y, 2.5))
        result = self.solve(parts)
        self.close_point(result["components"][1]["shift"], [110, 77.5, 18])
        self.assertFalse(result["components"][1]["constraints"]["freeSpin"])
        parts.append(model.empty_pose(2, "第三件"))
        stacked = extra.with_mates(parts, self.solve(parts), 2,
                                  [item("center", self.bottom, self.face(1,[0,0,24]), ref=2)], 0)
        stacked[0]["rotation"] = [0, 0, 90]
        first, second, third = self.solve(stacked)["components"]
        self.close_point(world(second, [0, 0, 0]), world(first, [110, 77.5, 18]))
        self.close_point(world(second, [0, 0, 24]), world(third, [0, 0, 0]))

    def test_axis_rotates_and_center_distance(self):
        side = self.face(1, [42.5, 20, 6])
        for flip in (False, True):
            parts = self.setup(item("center", side, self.bore, -1.25, flip))
            second = self.solve(parts)["components"][1]
            self.close_point(world(second, [42.5, 20, 6]), [-40, -20, 4.75])
            self.close_point(world(second, [43.5, 20, 6]), [-40, -20, 4.75+(-1 if flip else 1)])
        parallel = self.setup(item("parallel", side, self.top))
        info = self.solve(parallel)["components"][1]
        self.assertEqual(info["constraints"]["freeTranslation"], 3)
        self.close_point(info["shift"], [0]*3)

    def test_conflicting_inconsistent_and_expired(self):
        parts = self.setup(self.plane, self.axis)
        parts[1]["mates"].append(item("plane", self.bottom, self.top, 3))
        self.assertIn("冲突", self.solve(parts, False))
        with self.assertRaises(ValueError):
            model.checked(parts)
        parts[1]["mates"].pop()
        for attr, value in (("own", self.shaft), ("own", 5000), ("index", 2)):
            bad = copy.deepcopy(parts)
            bad[1]["mates"][0][attr] = value
            self.assertIn("配合", self.solve(bad, False))
        for k in (0, 1):
            with self.assertRaisesRegex(ValueError, "解除"):
                extra.replace_asset(parts, k, 3)
        with self.assertRaisesRegex(ValueError, "参照"):
            model.remove(parts, 0)
        with self.assertRaisesRegex(ValueError, "配合"):
            model.attach(parts, 1, 0, 2)
        with self.assertRaisesRegex(ValueError, "未核验"):
            mate_rules.check_report(parts, self.solve(self.free))

    def test_pattern_existing_rotation_and_reindex(self):
        rotated = self.setup(item("center", self.face(1, [42.5, 20, 6]), self.bore, 2))
        solved = self.solve(rotated)
        proposed = extra.pattern(rotated, solved, 1, 3, step=(45, 0, 0))
        self.assertNotIn("mates", proposed[-1])
        p = self.solve(proposed)["components"]
        for i in (2, 3):
            self.close_point(p[i]["size"],p[1]["size"])
            self.close_point(p[i]["shift"],[p[1]["shift"][0]+45*(i-1), *p[1]["shift"][1:]])
        rotated[1]["mates"][0]["index"] = 2
        revised = model.remove([model.empty_pose(1,"空件"), *rotated], 0)
        self.assertEqual(revised[1]["mates"][0]["index"], 1)

    def test_two_bores_lock_orientation(self):
        self.free[1]["asset"] = 1
        # Match a second hole independently. Rotate 180° about the common bore direction.
        holes = [self.face(0, center) for center in ([-40,-20,6],[40,-20,6],[40,20,6],[-40,20,6])]
        parts = self.setup(item("axis", holes[0], holes[2]), item("axis", holes[1], holes[3]))
        report = self.solve(parts)
        self.assertFalse(report["components"][1]["constraints"]["freeSpin"])
        self.assertEqual(report["components"][1]["constraints"]["freeTranslation"],1)
        self.close_point(world(report["components"][1],[-40,-20,6]), [40,20,6])
        parts[1]["mates"][1]["other"] = holes[1]
        self.assertIn("冲突", self.solve(parts, False))

    def test_archive_and_anonymous_ai_edits(self):
        parts = self.setup(self.plane, self.axis)
        out = model.pack(self.folder, parts, self.folder / "新工程.ffasm")
        with zipfile.ZipFile(out) as archive:
            self.assertEqual(json.loads(archive.read("layout.json"))["version"], 2)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(model.unpack(out, Path(tmp)), parts)
        with tempfile.TemporaryDirectory() as tmp:
            old = model.unpack(SAMPLE / "08-收纳盒装配.ffasm", Path(tmp))
            self.assertTrue(all("mates" not in p for p in old))
        context = model.ai_context(parts, self.solve(parts))
        for field in ("name", "asset", "own", "other"):
            self.assertNotIn(field, json.dumps(context))
        edited = model.apply_plan(parts, {"updates": [{"index": 2, "mate": 1, "distance": 7.5}]})
        self.assertEqual(parts[1]["mates"][0]["distance"], 2)
        self.close_point(self.solve(edited)["components"][1]["shift"], [-40, -20, 23.5])
        spun = model.apply_plan(parts, {"updates": [{"index": 2, "spin": 90}]})
        self.close_point(self.solve(spun)["components"][1]["size"], [70, 100, 24])
        for change in ({"mate": 3, "distance": 1}, {"mate": True, "distance": 1}, {"mate": 2, "distance": 1},
                       {"offset": [3, 2, 1]}, {"spin": "12"}, {"index": 2, "mates": []}):
            with self.assertRaises(ValueError):
                model.apply_plan(parts, {"updates": [{"index": 2, **change}]})

    def test_schema(self):
        for extra_change in ({"index": True}, {"index": 2}, {"distance": float("nan")}, {"type": []},
                             {"type": "axis", "distance": 5}, {"own": 0}, {"other": 8001},
                             {"data": "bad"}, {"flip": 0}, {"distance": float("inf")}):
            with self.subTest(extra_change), self.assertRaises(ValueError):
                model.checked([self.free[0], dict(self.free[1],mates=[{**self.plane,**extra_change}],spin=0)])

    def test_direct_mcp_roundtrip(self):
        def send(**args):
            packet={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"assemble_models","arguments":args}}
            env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "HOME": str(self.folder),
                   "FORMA_WORKSPACE": str(self.folder), "FORMA_AI_COMMAND": "exit 99"}
            result=subprocess.run([sys.executable, BIN/"forma-f3d-mcp.py"],cwd=self.folder,env=env,
                                  input=json.dumps(packet)+"\n",capture_output=True,text=True,check=True,timeout=35)
            data=json.loads(result.stdout)["result"]
            self.assertFalse(data["isError"],data)
            return json.loads(data["content"][0]["text"])
        result = send(parts=[{"path":self.one.name},{"path":self.two.name,"mates":[
            {"type":"plane","index":1,"own":self.bottom,"other":self.top}, self.axis]}])
        self.assertEqual(result["placement"]["components"][1]["shift"], [-40, -20, 16])
        adjusted = send(project=result["files"][1], updates=[{"index":2, "mate":1, "distance":3}])
        self.assertEqual(adjusted["placement"]["components"][1]["shift"], [-40,-20,19])
        self.assertTrue(Path(adjusted["files"][1]).is_file())


if __name__ == "__main__":
    unittest.main()
