"""Exact volume, multi-axis orientation, history replay and input bounds for profile features."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
BIN=ROOT/"bin"
sys.path.insert(0,str(BIN))
from feature_profiles import (PROFILES, check_path, parse_points, path_bends, signed_area,
                              summary, template, template_names, transform_profile, validate)
from feature_tools import copies
from part import Part
from step_features import describe, parse_op

RECT=[[-6,-5],[6,-5],[6,5],[-6,5]]
TURN=[[0,0],[9,0],[9,3],[5,3],[5,8],[0,8]]
PATH=[[0,0],[0,9],[18,9],[18,0]]
HEAD=dict(type="countersink",x=0,y=0,diameter=4,sink_diameter=8,sink_angle=90,depth=0)
BAD=[
    dict(type="revolve", points=TURN, angle=361),
    dict(type="revolve", points=TURN, angle=0),
    dict(type="revolve", points=TURN, angle=90, depth=1),
    dict(type="revolve", points=[[-1,0],[2,0],[2,3]], angle=180),
    dict(type="revolve", points=[[1,1],[2,1],[2,2]], angle=180),
    dict(type="revolve", points=[[1,0],[2,1],[2,2]], angle=180),
    dict(type="revolve", points=TURN, angle=True),
    dict(type="loft", points=RECT, top_points=RECT[:3], depth=4),
    dict(type="loft", points=RECT, top_points=RECT[::-1], depth=4),
    dict(type="loft_cut", points=RECT, top_points=RECT[2:]+RECT[:2], depth=4),
    dict(type="extrude", points=RECT, depth=0),
    dict(type="extrude_cut", points=RECT, depth=-1),
    dict(type="extrude_cut", points=RECT, depth=1, top_points=RECT),
    dict(type="extrude", points=RECT, depth=2, script="noop"),
    dict(type="extrude", points=[[0,0],[2,2],[0,2],[2,0]], depth=1),
    dict(type="extrude", points=[[0,0],[2,0],[3,0]], depth=2),
    dict(type="extrude", points=RECT*13, depth=1),
    dict(type="extrude", points=RECT+[[0]], depth=1),
    dict(type="extrude", points=[[0,0],[1,True],[0,1]], depth=1),
    dict(type="extrude", points=[[0,0],[1,1],[1,"0"]], depth=1),
    dict(type="sweep", points=PATH, diameter=5, corner=2.5),
    dict(type="sweep", points=PATH, diameter=2, corner=10),
    dict(type="sweep", points=PATH, diameter=2, corner=1, depth=4),
    dict(type="sweep", points=[[1,0],[1,4]], diameter=2),
    dict(type="sweep", points=[[0,0],[4,4]], diameter=2),
    dict(type="sweep", points=[[0,0],[0,4],[4,-1]], diameter=2,corner=2),
    dict(HEAD,sink_diameter=3),
    dict(HEAD,sink_angle=180),
    dict(HEAD,depth=2),
    dict(HEAD,diameter="4"),
    dict(HEAD,counterbore=5),
]


def examples():
    for kind in PROFILES:
        mode=kind.split("_")[0]
        values={"sweep":dict(diameter=3,corner=3),"loft":dict(depth=5),
                "extrude":dict(depth=5),"revolve":dict(angle=360)}
        for preset in template_names(mode):
            yield dict(type=kind,x=0,y=0,**values[mode],**template(mode,preset))
    yield HEAD


def js(script,data):
    prelude=('import {checkOperation, reviseOperations, EXTRA_FEATURES} from "./bin/step-history.mjs";'
             'import fs from "node:fs"; const input=JSON.parse(fs.readFileSync(0,"utf8"));')
    result=subprocess.run(["node","--input-type=module","-e",prelude+script],cwd=ROOT,text=True,
                          capture_output=True,input=json.dumps(data,allow_nan=False),timeout=15,check=True)
    return json.loads(result.stdout)


class ProfileRules(unittest.TestCase):
    def test_templates_and_history_agree(self):
        data=list(examples())
        for op in data:
            with self.subTest(operation=op):
                validate(op)
                self.assertTrue(summary(op))
                self.assertEqual(len(describe(op)),5)
                self.assertTrue(describe(dict(op,suppressed=True)))
        result=js('console.log(JSON.stringify(input.map(op=>[checkOperation(op,false),'
                  'checkOperation({...op,suppressed:false},false),checkOperation({...op,suppressed:true},true),'
                  'EXTRA_FEATURES.includes(op.type)])))',data)
        self.assertEqual(result,[[True,False,True,True]]*len(data))

    def test_reject_bad_history(self):
        data=[dict(x=0,y=0,**op) if "x" not in op else op for op in BAD]
        for op in data:
            with self.subTest(operation=op), self.assertRaises(ValueError):
                validate(op)
        result=js('console.log(JSON.stringify(input.map(op=>checkOperation({...op,suppressed:true},true))))',data)
        self.assertEqual(result,[False]*len(data))

    def test_revision_and_angle(self):
        first=dict(type="revolve",x=0,y=10,points=TURN,angle=270)
        updated=js('const plan={updates:[{index:1,set:{points:input[1],angle:180}}]};'
                   'console.log(JSON.stringify(reviseOperations([input[0]],plan)));',
                   [first,[[0,0],[8,0],[6,8],[0,8]]])
        self.assertEqual(updated[0]["points"][1][0],8)
        self.assertEqual(updated[0]["angle"],180)
        self.assertEqual(first["points"][1][0],9)
        self.assertEqual(first["angle"],270)
        with self.assertRaises(ValueError):
            parse_op("countersink","+Z",dict(x="1",y="0",sink_diameter="8",diameter="4",
                                              depth="nan",sink_angle="90",plane=""))

    def test_pasted_coordinates_and_tangent_points(self):
        pasted=" -6,  -5\n6，-5； 6\t5\n-6  5;  -6 -5 "
        self.assertEqual(parse_points(pasted,"extrude"),RECT)
        self.assertEqual(abs(signed_area(RECT)),120)
        self.assertEqual(len(path_bends(PATH,3)),2)
        a,b,centre,turn=path_bends(PATH,3)[0]
        self.assertAlmostEqual(math.dist(centre,a),3)
        self.assertAlmostEqual(math.dist(centre,b),3)
        self.assertAlmostEqual(turn,-math.pi/2)
        for text in ("1", "x 1\n2 3","a"*5000,"1 2\n2 NaN\n3 4"):
            with self.assertRaises(ValueError):
                parse_points(text,"extrude")
        for invalid in ([[-1,0],[0,0],[3,0]],[[0,0],[0,1],[0,0]],[[0,0],[1,float("inf")],[0,2]]):
            with self.assertRaises(ValueError):
                check_path(invalid,"extrude")

    def test_matrix_and_mirrors(self):
        grid=copies(dict(HEAD,x=-15,y=8),"grid",4,10,-8,rows=3)
        self.assertEqual(len(grid),11)
        self.assertEqual((grid[-1]["x"],grid[-1]["y"]),(15,-8))
        for args in ((3,0,2,2),(6,2,2,12),(3,1,2,True),(3,1,2,1)):
            n,u,v,rows=args
            with self.assertRaises(ValueError):
                copies(HEAD,"grid",n,u,v,rows=rows)
        poly=dict(type="extrude",x=10,y=10,points=RECT,depth=3,angle=30)
        mirrored=copies(poly,"mirror-u",2,0,0)[0]
        self.assertEqual((mirrored["x"],mirrored["angle"]),(-10,150))
        self.assertEqual(mirrored["points"][0],[-6,5])
        self.assertEqual(poly["points"][0],[-6,-5])
        reflected=dict(type="revolve",x=-20,y=0,points=TURN,start=25,angle=85)
        transform_profile(reflected, mirror="mirror-v")
        self.assertEqual(reflected["start"],250)
        arr=copies(reflected,"circular",4,0,0,90)
        self.assertEqual([item["start"] for item in arr],[340,70,160])


class ProfileSolids(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.base=self.root/"原件.step"
        self.stock=Part(width=120,height=80,depth=12,corner=0,edge=0)
        self.volume=self.call(["part",self.base],json.loads(self.stock.dumps()))["volume"]
        self.source=self.base.read_bytes()

    def call(self,args,payload=None,ok=True):
        p=subprocess.run([BIN/"step-tool",*args],text=True,input=json.dumps(payload),capture_output=True,
                         timeout=40,cwd=self.root)
        if not ok:
            self.assertEqual(p.returncode,1,p.stderr)
            self.assertTrue(p.stderr)
            return
        self.assertEqual(p.returncode,0,p.stderr)
        m=json.loads(p.stdout)["metrics"]
        self.assertEqual((m["bodies"],m["valid"]),(1,True))
        return m

    def check(self,features,change):
        target=self.root/"导出.step"
        metrics=self.call(["edit",self.base,target,self.root/"验证.stl"],features)
        read=self.call(["inspect",target])
        self.assertAlmostEqual(metrics["volume"],self.volume+change,delta=2e-4)
        self.assertAlmostEqual(read["volume"],metrics["volume"],delta=2e-4)
        self.assertEqual(self.source,self.base.read_bytes())
        self.assertGreater((self.root/"验证.stl").stat().st_size,84)
        return read

    def test_polygon_through_and_loft(self):
        top=[[u/2,v/2] for u,v in RECT]
        ops=[dict(type="loft",x=0,y=0,points=RECT,top_points=top,depth=6)]
        self.assertEqual(self.check(ops,420)["size"],[120,80,18])
        self.check([dict(ops[0],type="loft_cut",face="-Z",angle=32)],-420)
        self.check([dict(type="extrude_cut",x=0,y=0,points=RECT,depth=0,angle=-35)],-120*12)
        self.check([dict(type="extrude",x=0,y=0,points=RECT,depth=5,angle=30)],600)
        self.check([dict(type="extrude_cut",x=0,y=0,points=template("extrude","L 形")["points"],depth=4)],
                   -4*(20*5+5*11))

    def test_revolve_partial_ring_and_flip(self):
        step=dict(type="revolve",x=0,y=0,points=TURN,angle=360)
        self.check([step],math.pi*368)
        self.check([dict(step,angle=90,start=-42)],math.pi*92)
        self.check([dict(step,type="revolve_cut",face="-Z",angle=180)],-math.pi*184)
        self.check([dict(step,points=[[3,0],[7,0],[7,6],[3,6]])],math.pi*240)
        self.check([step,dict(type="hole",x=0,y=0,diameter=4,depth=0)],math.pi*(368-4*20))

    def test_sweep_and_cut(self):
        sweep=dict(type="sweep",x=-11,y=0,points=PATH,diameter=2,corner=3)
        self.check([sweep],math.pi*(24+math.pi*3))
        self.check([dict(sweep,type="sweep_cut",angle=90)],-math.pi*(24+math.pi*3))
        self.check([dict(sweep,points=[[0,0],[0,7]],face="-Z")],7*math.pi)
        self.check([dict(sweep,points=[[0,0],[0,7],[12,7],[12,15]])],math.pi*(27-12+3*math.pi))

    def test_hole_wizard_and_all_six_directions(self):
        for side,coords,thickness in [("Z",dict(x=16,y=7),12),("Y",dict(x=11,z=6),80),
                                     ("X",dict(y=14,z=6),120)]:
            for sign in "+-":
                op={k:v for k,v in HEAD.items() if k not in ("x","y")}
                op.update(face=sign+side,**coords)
                expected=math.pi*(4*(thickness-2)+56/3)
                with self.subTest(face=op["face"]):
                    self.check([op],-expected)
        self.check([dict(HEAD,depth=6)],-math.pi*(4*4+56/3))
        self.check([dict(HEAD,sink_angle=60)],-math.pi*(4*(12-2*math.sqrt(3))+56/3*math.sqrt(3)))

    def test_countersink_in_stepped_solid_and_previous_hole(self):
        boss=dict(type="boss",x=0,y=0,diameter=20,depth=8)
        self.check([boss,dict(HEAD,x=30)],math.pi*(800-40-56/3))
        self.check([boss,HEAD],math.pi*(800-72-56/3))
        self.check([dict(type="hole",diameter=4,x=0,y=0,depth=0),HEAD],-math.pi*(40+56/3))
        for invalid in (dict(HEAD,x=10),dict(HEAD,x=30,plane=20),dict(HEAD,x=59)):
            with self.subTest(operation=invalid):
                self.call(["edit",self.base,self.root/"bad.step",self.root/"bad.stl"],[boss,invalid],ok=False)

    def test_invalid_operations_never_write(self):
        for i,op in enumerate(BAD+[dict(HEAD,depth=12),dict(HEAD,plane=100,depth=10),
                                   dict(type="extrude",x=1000,y=0,points=RECT,depth=3),
                                   dict(type="revolve",x=0,y=0,plane=100,angle=360,points=TURN)]):
            step=self.root/f"{i}.step"
            stl=step.with_suffix(".stl")
            with self.subTest(operation=op):
                self.call(["edit",self.base,step,stl],[dict({"x":0,"y":0},**op)],ok=False)
                self.assertFalse(step.exists() or stl.exists())
        self.assertEqual(self.source,self.base.read_bytes())


if __name__=="__main__":
    unittest.main()
