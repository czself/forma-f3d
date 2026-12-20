"""Pick local B-rep references, replay them on the original STEP and verify the exported geometry."""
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
from feature_elements import validate
from feature_tools import copies
from part import Part
from step_features import describe


def history(ops):
    script='''
    import {checkOperation,reviseOperations} from "./bin/step-history.mjs";
    import fs from "node:fs";
    const items=JSON.parse(fs.readFileSync(0,"utf8"));
    function possible(op,key,value) {
      try {return reviseOperations([op],{updates:[{index:1,set:{[key]:value}}]})[0];}
      catch {return false;}
    }
    const checks=items.map(op=>[checkOperation(op,true),checkOperation(op,false),
        possible(op,"suppressed",true),possible(op,"edges",[]),possible(op,"faces",[]),
        possible(op,"type","boss"),possible(op,"radius",3)]);
    console.log(JSON.stringify(checks));
    '''
    process=subprocess.run(["node","--input-type=module","-e",script],cwd=ROOT,text=True,
                           input=json.dumps(ops),capture_output=True,timeout=12,check=True)
    return json.loads(process.stdout)


class Elements(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.base=self.folder/"方板.step"
        self.target=self.folder/"结果.step"
        self.mesh=self.folder/"显示.stl"
        stock=Part(width=120,height=80,depth=12,corner=0,edge=0)
        self.volume=self.run_tool("part",self.base,data=json.loads(stock.dumps()))["metrics"]["volume"]
        self.source=self.base.read_bytes()
        self.model=self.collect()
        self.top=next(ref for ref in self.model["faces"] if ref[-1]==1)
        self.bottom=next(ref for ref in self.model["faces"] if ref[-1]==-1)
        self.walls=[ref for ref in self.model["faces"] if ref[-1]==0]
        self.corners=[ref for ref in self.model["edges"] if ref[1]==12]

    def run_tool(self,*args,data=None,failed=False):
        process=subprocess.run([BIN/"step-tool",*args],cwd=self.folder,text=True,capture_output=True,
                               input=json.dumps(data),timeout=25)
        if failed:
            self.assertEqual(process.returncode,1)
            self.assertTrue(process.stderr.strip())
            return process.stderr
        self.assertEqual(process.returncode,0,process.stderr)
        return json.loads(process.stdout)

    def collect(self,*previous):
        data=self.run_tool("feature-elements",self.base,data=list(previous))
        for face in data["faces"]:
            self.assertTrue(face["tri"])
            self.assertTrue(all(0<=i<len(face["points"]) for tri in face["tri"] for i in tri))
        for edge in data["edges"]:
            self.assertGreaterEqual(len(edge["points"]),2)
        return {group:[entry["ref"] for entry in data[group]] for group in ("faces","edges")}

    def check(self,expected,*ops):
        text=describe(ops[-1])
        self.assertEqual(len(text),5)
        edit=self.run_tool("edit",self.base,self.target,self.mesh,data=ops)["metrics"]
        read=self.run_tool("inspect",self.target)["metrics"]
        for m in (edit,read):
            self.assertEqual((m["valid"],m["bodies"]),(True,1))
            self.assertAlmostEqual(m["volume"],expected,delta=5e-4)
        self.assertEqual(self.source,self.base.read_bytes())
        return read

    def fail_op(self,*ops):
        reason=self.run_tool("edit",self.base,self.target,self.mesh,data=ops,failed=True)
        self.assertFalse(self.mesh.exists() or self.target.exists())
        self.assertEqual(self.source,self.base.read_bytes())
        return reason

    def test_single_and_multiple_edges_preserve_unselected_edges(self):
        self.assertEqual(len(self.model["faces"]),6)
        self.assertEqual(len(self.model["edges"]),12)
        self.assertEqual(len(self.corners),4)
        for count in (1,2,4):
            with self.subTest(count=count):
                edges=self.corners[:count]
                self.check(self.volume-24*count,dict(type="edge_chamfer",edges=edges,distance=2))
                self.check(self.volume-12*(4-math.pi)*count,dict(type="edge_fillet",edges=edges,radius=2))
        # A preceding operation may re-number the same edge.
        hole=dict(type="hole",x=0,y=0,diameter=4,depth=0)
        cut=dict(type="edge_chamfer",edges=self.corners[:1],distance=2)
        self.check(self.volume-48*math.pi-24,hole,cut)

    def test_single_and_multiple_open_faces(self):
        self.check(self.volume-116*76*10,dict(type="face_shell",thickness=2,faces=[self.top]))
        self.check(self.volume-116*76*12,dict(type="face_shell",thickness=2,faces=[self.top,self.bottom]))
        side=next(f for f in self.walls if f[-3]==1)
        self.check(self.volume-118*76*8,dict(type="face_shell",thickness=2,faces=[side]))

    def test_draft_direction_neutral_plane_and_angle(self):
        side=next(f for f in self.walls if f[-3]==1)
        offset=12*math.tan(math.radians(5))
        cut=12*80*offset/2
        draft=dict(type="draft",angle=5,faces=[side])
        self.check(self.volume-cut,draft)
        result=self.check(self.volume+cut,dict(draft,face="-Z",angle=-5))
        self.assertAlmostEqual(result["size"][0],120+offset,delta=1e-5)
        result=self.check(self.volume,dict(draft,plane=6))
        self.assertAlmostEqual(result["size"][0],120+offset/2,delta=1e-5)
        self.check(self.volume-12*((120+80)*offset-4*offset**2/3),dict(draft,faces=self.walls))
        self.check(self.volume-120**2*80*math.tan(math.radians(1))/2,
                   dict(draft,face="+X",angle=1,faces=[self.top]))

    def test_round_boss_edge_and_cylindrical_face(self):
        boss=dict(type="boss",x=0,y=0,diameter=12,depth=10)
        model=self.collect(boss)
        edge=next(f for f in model["edges"] if f[0]==1 and f[4]==22)
        wall=next(f for f in model["faces"] if f[0]==1)
        self.check(self.volume+math.pi*(36*8+2*(36+24+16)/3),boss,
                   dict(type="edge_chamfer",edges=[edge],distance=2))
        r=6-10*math.tan(math.radians(5))
        self.check(self.volume+10*math.pi*(36+6*r+r*r)/3,boss,
                   dict(type="draft",angle=5,plane=12,faces=[wall]))

    def test_stale_reference_rejected_instead_of_retargeted(self):
        boss=dict(type="boss",x=0,y=0,diameter=12,depth=10)
        model=self.collect(boss)
        rim=next(f for f in model["edges"] if f[0]==1 and f[4]==22)
        cut=dict(type="edge_fillet",edges=[rim],radius=2)
        self.assertIn("重新选边",self.fail_op(dict(boss,depth=11),cut))
        self.assertIn("重新选面",self.fail_op(boss,dict(type="face_shell",faces=[self.top],thickness=2)))
        self.assertIn("侧壁",self.fail_op(dict(type="draft",faces=[self.top],angle=2)))

    def test_input_validation_and_ai_updates(self):
        corner=dict(type="edge_fillet",edges=self.corners[:1],radius=2)
        draft=dict(type="draft",faces=self.walls,angle=3)
        valid=[corner,draft,dict(type="face_shell",faces=[self.top],thickness=2),
               dict(type="edge_chamfer",edges=self.corners[:2],distance=1)]
        malformed=[dict(corner,edges=[]),dict(corner,edges=[1]),dict(corner,edges=[self.corners[0][:-1]]),
                   dict(corner,edges=self.corners[:1]*2),dict(corner,edges=self.corners*7),
                   dict(corner,edges=[[True]+self.corners[0][1:]]),dict(corner,face="+Z"),
                   dict(corner,radius=0),dict(corner,radius="2"),dict(corner,command="unknown"),
                   dict(draft,angle=0),dict(draft,angle=-46),dict(draft,plane=False),dict(draft,face="+T"),
                   dict(draft,faces=[self.top,self.top]),dict(draft,faces="face")]
        tested=history(valid+malformed)
        for op,(local,ai,suppressed,edges,faces,kind,radius) in zip(valid+malformed,tested):
            with self.subTest(op=op):
                if op in valid:
                    validate(op)
                    self.assertTrue(local and suppressed["suppressed"])
                    if op==corner:
                        self.assertEqual(radius,dict(corner,radius=3))
                else:
                    self.assertFalse(local)
                    with self.assertRaises(ValueError):
                        validate(op)
                    self.fail_op(op)
                self.assertFalse(ai or edges or faces or kind)
        with self.assertRaises(ValueError):
            copies(corner,"linear",2,1,0)


if __name__=="__main__":
    unittest.main()
