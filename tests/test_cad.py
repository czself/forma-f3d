"""真实 STEP、DXF、PDF、SVG 与场景核对，不需要模型密钥。"""

import csv
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT/"bin"
sys.path.insert(0, str(BIN))
from assembly import ColoredScene, displacement, write_list
from part import Part, Hole, demo
from step_design import native


def call(args, data=None, fail=False, env=None):
    proc = subprocess.run(args, input=json.dumps(data) if data is not None else "", text=True, cwd=ROOT,
                          capture_output=True, timeout=80,env=env)
    if (proc.returncode!=0) != fail:
        raise AssertionError([args[0], proc.returncode, proc.stderr[:300]])
    if fail:
        return proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else None


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)

    def test_compare_differences_in_original_coordinates(self):
        from comparison import compare, rows
        original, shifted = self.d/"旧.step", self.d/"新.step"
        native("part", original, Part(holes=[Hole(-12,0,6)]).dumps())
        native("part", shifted, Part(holes=[Hole(12,0,6)]).dumps())
        folder=self.d/"对比"
        same=call([BIN/"step-tool","compare",original,original])
        self.assertTrue(same["unchanged"])
        result=compare(original,shifted,folder)
        self.assertEqual(result["net"],0)
        self.assertFalse(result["unchanged"])
        self.assertEqual(result["added"]["regions"][0]["min"],[-15,-3,0])
        self.assertEqual(result["removed"]["regions"][0]["min"],[9,-3,0])
        self.assertAlmostEqual(result["removed"]["volume"],108*math.pi,places=5)
        self.assertIn(["净变化","",0], list(rows(result)))
        for target,count in (("compare.glb",3),("changes.glb",2)):
            data=(folder/target).read_bytes()
            magic,version,length,offset=struct.unpack_from("<4sIII",data)
            scene=json.loads(data[20:20+offset])
            self.assertEqual((magic,version,length),(b"glTF",2,len(data)))
            self.assertEqual(len(scene["meshes"]),count)
            self.assertEqual(scene["meshes"][0]["primitives"][0]["material"],0)
            self.assertEqual(scene["nodes"][1]["name"],"removed")
        large=self.d/"bigger.step"
        native("part",large,Part(holes=[Hole(-12,0,6,0,12,3)]).dumps())
        recess=call([BIN/"step-tool","compare",original,large])
        self.assertAlmostEqual(recess["net"],-81*math.pi,places=5)
        self.assertEqual(recess["removed"]["regions"][0]["size"],[12,12,3])

    def test_six_directions_and_counterbore(self):
        original = self.d/"original.step"
        block = Part(width=100,height=70,depth=30,corner=0,edge=0)
        m=native("part",original,block.dumps())["metrics"]
        self.assertEqual(m["center"],[0,0,15])
        self.assertEqual({p["face"] for p in m["planes"]},{s+c for s in "+-" for c in "XYZ"})
        digest=hashlib.sha256(original.read_bytes()).digest()
        for axis,letter in enumerate("XYZ"):
            for sign in [1,-1]:
                face=("+" if sign==1 else "-")+letter
                with self.subTest(face=face):
                    coords={"x":17,"y":12,"z":18}
                    coords.pop(letter.lower())
                    op={"face":face,"type":"hole","depth":9,"diameter":6,"counterbore":10,
                        "counter_depth":3,**coords}
                    out=self.d/"work.step"
                    call([BIN/"step-tool","edit",original,out,self.d/"work.stl"],[op])
                    result=native("inspect",out)["metrics"]
                    self.assertTrue(result["valid"])
                    self.assertAlmostEqual(result["volume"],m["volume"]-math.pi*(25*3+9*6),places=4)
                    bores=sorted(result["cylinders"],key=lambda c:c["diameter"],reverse=True)
                    self.assertEqual(len(bores),2)
                    for bore,within in zip(bores,[1.5,6]):
                        self.assertEqual(bore["axis"],letter)
                        self.assertEqual(bore["kind"],"bore")
                        self.assertAlmostEqual(bore["center"][axis],
                            m["center"][axis]+sign*(m["size"][axis]/2-within),places=5)
                        for k,c in coords.items():
                            self.assertAlmostEqual(bore["center"]["xyz".index(k)],c,places=5)
        self.assertEqual(hashlib.sha256(original.read_bytes()).digest(),digest)

    def test_multiple_operations_reference_plane(self):
        step=self.d/"pad.step"
        original=self.d/"base.step"
        block=Part(width=100,height=70,depth=30,corner=0,edge=0)
        m=native("part",original,block.dumps())["metrics"]
        op=[{"type":"boss","x":-32,"y":0,"diameter":14,"depth":10},
            {"type":"hole","x":-32,"y":0,"diameter":5,"depth":0},
            {"type":"hole","x":27,"y":0,"diameter":6,"depth":8,"plane":30}]
        r=call([BIN/"step-tool","edit",original,step,self.d/"work.stl"],op)["metrics"]
        self.assertTrue(r["valid"])
        self.assertAlmostEqual(r["volume"],m["volume"]+math.pi*(49*10-6.25*40-9*8),places=4)
        op=[{"type":"slot","face":"-Y","x":0,"z":15,"diameter":4,"length":19,"depth":5,"angle":30},
            {"type":"boss","face":"-X","y":0,"z":13,"diameter":12,"depth":10},
            {"type":"pocket","face":"+X","y":3,"z":17,"width":12,"height":9,"corner":1,"depth":5}]
        r=call([BIN/"step-tool","edit",step,self.d/"next.step",self.d/"work.stl"],op)["metrics"]
        self.assertEqual(r["size"],[110,70,40])
        self.assertTrue(r["valid"])
        for bad in [{"face":"X","x":2,"y":3},{"face":"-X","x":2,"y":3},{"face":"-Z","z":8,"x":2,"y":3}]:
            self.assertTrue(call([BIN/"step-tool","edit",step,self.d/"fail.step",self.d/"fail.stl"],
                            [{"type":"hole","diameter":6,"depth":4,**bad}],fail=True))

    def test_scene_alignment_measure_export(self):
        code=self.d/"parts.forma"
        code.write_text('units("mm")\na=box(10,10,10)\nb=box(10,10,10)|move(8,0,0)\n'
                        'c=box(10,10,10)|move(0,10,0)\nd=box(10,10,10)|move(0,0,25)\n'
                        'e=box(2,2,2)|move(1,0,0)\n')
        dest=self.d/"scene"
        call(["node",BIN/"forma-f3d.mjs","generate","--script",code,"--out-dir",dest])
        s=dest/"model.step"
        r=native("inspect",s)
        self.assertEqual(r["metrics"]["bodies"],5)
        bodies={i:r["parts"][f"实体 {i}"] for i in range(1,6)}
        model=ColoredScene(dest/"model.glb",bodies)
        ids={name:i for i,name in model.names.items()}
        for pair,distance,overlap in [("ab",0,200),("ac",0,0),("ad",15,0),("ae",0,8)]:
            result=call([BIN/"step-tool","distance",s],[ids[k] for k in pair])
            self.assertAlmostEqual(result["distance"],distance,places=5)
            self.assertAlmostEqual(result["overlap"],overlap,places=5)
        for selection in [[1,1],[0,3],[1,500],[],[1,2,3],[2.9,1]]:
            self.assertTrue(call([BIN/"step-tool","distance",s],selection,fail=True))
        for selection in [[],[0],[6],[1,1],[1.5]]:
            self.assertTrue(call([BIN/"step-tool","select",s,self.d/"bad.step"],{"ids":selection},fail=True))
        selected=[ids["a"],ids["c"]]
        subset=self.d/"two.step"
        call([BIN/"step-tool","select",s,subset],{"ids":selected,"explode":1})
        exploded=native("inspect",subset)["metrics"]
        self.assertEqual(exploded["bodies"],2)
        self.assertEqual(exploded["size"],[10,30,10])
        offsets={i:displacement(r["metrics"],bodies[i],i,5,1) for i in selected}
        glb=self.d/"two.glb"
        model.render(glb,offsets)
        raw=glb.read_bytes()
        self.assertEqual(struct.unpack_from("<I",raw,8)[0],len(raw))
        doc=json.loads(raw[20:20+struct.unpack_from("<I",raw,12)[0]])
        self.assertEqual([node["name"] for node in doc["nodes"]],["a","c"])
        self.assertEqual(doc["scenes"],[{"nodes":[0,1]}])
        self.assertAlmostEqual(doc["nodes"][0]["translation"][2]-doc["nodes"][1]["translation"][2],.02)
        write_list(self.d/"表.csv",bodies,model.names)
        with (self.d/"表.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(len(list(csv.reader(f))),6)
        self.assertIsNone(ColoredScene.match(glb,bodies))

    def test_orthographic_projection_and_hidden_lines(self):
        stock=self.d/"stock.step"
        solid=self.d/"base.step"
        part=(ROOT/"examples/stock.fpart").read_text()
        native("part",stock,part)
        ops=json.loads((ROOT/"examples/side-hole.json").read_text())["operations"]
        call([BIN/"step-tool","edit",stock,solid,self.d/"preview.stl"],ops)
        from projection import project_step
        data=project_step(solid)
        self.assertEqual(data["metrics"]["size"],[100,70,24])
        for name,dimensions in (("front",(100,24)),("top",(100,70)),("right",(70,24))):
            view=data["views"][name]
            self.assertTrue(view["hidden"])
            axes=zip(*(xy for path in view["visible"] for xy in path))
            self.assertEqual(tuple(max(a)-min(a) for a in axes),dimensions)
        paths=data["views"]["right"]["visible"]
        points=[(y,z) for path in paths for y,z in path if abs(math.hypot(y-20,z-6)-3)<1e-5]
        self.assertGreater(len(points),20)
        self.assertTrue(any(sorted(line)==[[35,17],[50,17]] for line in data["views"]["top"]["hidden"]))
        dest=self.d/"图纸.pdf"
        info=call(["/usr/bin/python3",BIN/"drawing.py","sheet",solid,dest,self.d/"图.png"])
        self.assertEqual(info["pages"],1)
        words=subprocess.check_output(["pdftotext",dest,"-"],text=True,timeout=10)
        self.assertIn("零件三视图",words)
        self.assertIn("Ø30",words)
        self.assertIn("Y20 Z6",words)
        self.assertIn("100 × 70 × 24",words)

    def test_drawings_and_pages(self):
        p=demo()
        p.holes.append(Hole(0,0,8,depth=6,length=35,angle=22))
        p.holes[0].counterbore=15
        p.holes[0].counter_depth=4
        file=self.d/"p.fpart"
        file.write_text(p.dumps())
        tool=["/usr/bin/python3",BIN/"drawing.py"]
        for suffix in ["pdf","dxf","svg"]:
            dest=self.d/f"制图.{suffix}"
            if suffix=="svg":
                dest.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 40"><circle cx="45" cy="20" r="14"/></svg>')
            else:
                call([*tool,"part",file,dest])
            image=self.d/"view.png"
            info=call([*tool,"preview",dest,image,"1"])
            self.assertEqual(info["page"],1)
            self.assertTrue(image.read_bytes().startswith(b"\x89PNG"))
            if suffix=="dxf":
                self.assertEqual((info["units"],info["entities"]),("mm",8))
                self.assertTrue(any(abs(math.dist(a,b)*info["mmPerPixel"]-80)<1e-6
                                    for a in info["snap"] for b in info["snap"]))
            if suffix=="pdf":
                words=subprocess.check_output(["pdftotext",dest,"-"],text=True,timeout=10)
                self.assertIn("孔位表",words)
                self.assertIn("沉",words)
        p=Part(width=190,height=80,holes=[Hole(x,0,3) for x in range(-80,81,10)])
        file.write_text(p.dumps())
        dest=self.d/"pages.pdf"
        call([*tool,"part",file,dest])
        info=call([*tool,"preview",dest,self.d/"page2.png","2"])
        self.assertEqual((info["page"],info["pages"]),(2,2))
        self.assertIn("页码",call([*tool,"preview",dest,self.d/"page3.png","3"],fail=True))


if __name__=="__main__":
    unittest.main()
