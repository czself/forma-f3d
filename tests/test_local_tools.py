"""Use the real standard input/output protocol in a disposable workspace, offline."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
BIN=ROOT/"bin"
sys.path.insert(0,str(BIN))
from step_design import native
import mark_data
from PIL import Image


class LocalCalls(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.space=Path(self.tmp.name)/"workspace"
        self.space.mkdir()
        self.box=self.space/"收纳盒.ffasm"
        shutil.copyfile(ROOT/"docs/示例/08-收纳盒装配.ffasm",self.box)
        self.source=self.space/"板.step"
        shutil.copyfile(ROOT/"docs/示例/02-沉孔槽板.step",self.source)
        self.initial=self.source.read_bytes()

    def send(self,tool,expected=True,**args):
        packet={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":tool,"arguments":args}}
        env={k:os.environ[k] for k in ("PATH","LANG","HOME") if k in os.environ}
        env.update(FORMA_WORKSPACE=str(self.space),FORMA_AI_COMMAND="exit 99")
        result=subprocess.run([sys.executable,BIN/"forma-f3d-mcp.py"],input=json.dumps(packet)+"\n",
               text=True,capture_output=True,cwd=self.space,timeout=60,env=env)
        self.assertEqual(result.returncode,0,result.stderr)
        entry=json.loads(result.stdout)["result"]
        self.assertEqual(entry["isError"],not expected,entry["content"][0]["text"][:260])
        self.assertEqual(self.source.read_bytes(),self.initial)
        self.assertFalse(list(self.space.glob(".forma-mcp-*")))
        if expected:
            return json.loads(entry["content"][0]["text"])

    def test_plate_variant(self):
        from part import linked_demo
        source=self.space/"安装板.fpart"
        before=linked_demo().dumps()
        source.write_text(before)
        req={"path":source.name,"configuration":"短板"}
        checked=self.send("inspect_model",**req,mateFaces=True)
        self.assertEqual(checked["part"]["active"],"短板")
        self.assertEqual(checked["metrics"]["size"],[100,80,6])
        self.assertTrue(checked["mateFaces"])
        items=[req,dict(req,configuration="长板",offset=[0,0,8])]
        assembly=self.send("assemble_models",parts=items)
        self.assertEqual(assembly["placement"]["size"],[160,80,20])
        self.assertEqual([part["asset"] for part in assembly["instances"]],[1,2])
        self.send("inspect_model",expected=False,path=source.name,configuration="不存在")
        self.assertEqual(source.read_text(),before)

    def test_sheet_with_faces(self):
        import sheet_metal
        data=sheet_metal.default()
        result=self.send("build_sheet",**data)
        self.assertEqual(len(result["files"]),7)
        report=self.send("inspect_model",path=result["files"][-1],mateFaces=True)
        self.assertTrue(report["mateFaces"])
        self.assertEqual(report["sheet"],data)
        self.assertEqual(report["metrics"]["size"],[59,60,40])

    def test_build_move_measure_export(self):
        parts=[{"path":self.source.name},{"path":self.source.name,"align":[None,None,{"index":1,"own":"min","other":"max"}],
                                            "offset":[0,0,4]}]
        result=self.send("assemble_models",parts=parts)
        self.assertEqual(result["placement"]["size"],[120,80,36])
        step,project=map(Path,result["files"])
        self.assertTrue(project.is_file() and step.is_file())
        self.assertEqual(native("inspect",step)["metrics"]["bodies"],2)
        check=self.send("inspect_model",path=str(project),pair=[1,2])
        self.assertAlmostEqual(check["distance"],4)
        revised=self.send("assemble_models",project=str(project),updates=[{"index":2,"offset":[0,0,0]}])
        self.assertEqual(revised["placement"]["size"],[120,80,32])
        self.assertNotEqual(revised["files"],result["files"])
        self.assertEqual(native("inspect",step)["metrics"]["size"],[120,80,36])

    def test_motion_and_pose(self):
        p=dict(path=self.box.name,moving=[2,3],fixed=[1],gap=2.5,offset=[0,0,-10],samples=6)
        result=self.send("check_motion",**p,fraction=.8)
        self.assertAlmostEqual(result["frames"][3]["distance"],2)
        self.assertEqual(result["frames"][4]["overlap"],0)
        self.assertGreater(result["frames"][5]["overlap"],1)
        self.assertEqual(self.send("inspect_model",path=result["files"][1])["metrics"]["size"],[102,72,43])
        self.send("check_motion",False,**dict(p,fixed=[2]))

    def test_inspect_select_convert(self):
        info=self.send("inspect_model",path=self.box.name,densityGcm3=1.1)
        self.assertEqual(info["metrics"]["bodies"],3)
        self.assertEqual(info["instances"][1]["name"],"上盖")
        self.assertGreater(info["physical"]["massKg"],0)
        obj=self.send("extract_bodies",path=self.box.name,ids=[2])
        self.assertEqual(obj["metrics"]["size"],[102,72,4])
        out=self.send("convert_model",path=obj["files"][0],format="3mf")
        self.assertTrue(Path(out["files"][0]).read_bytes().startswith(b"PK"))
        second=self.send("convert_model",path=out["files"][0],format="stl")
        self.assertGreater(second["sizeBytes"],84)

    def test_edit_body_in_context(self):
        source=self.space/"原件.step"
        shutil.copyfile(ROOT/"docs/示例/08-收纳盒装配.step",source)
        original=source.read_bytes()
        op={"type":"boss","face":"+Z","diameter":5,"depth":4,"x":0,"y":0}
        result=self.send("modify_body",path=source.name,id=3,operations=[op])
        self.assertEqual(result["after"]["size"],[24,12,11])
        self.assertEqual(result["overlaps"],[])
        self.assertEqual(result["neighbors"],2)
        self.assertNotIn("manifest",result)
        output=Path(result["files"][0])
        before=native("inspect",source)
        after=native("inspect",output)
        for key in ("实体 1","实体 2"):
            self.assertEqual(before["parts"][key],after["parts"][key])
        shifted=self.send("modify_body",path=source.name,id=3,offset=[0,0,-3])
        self.assertEqual(shifted["overlaps"][0]["id"],2)
        self.assertGreater(shifted["overlaps"][0]["volume"],0)
        replaced=self.send("modify_body",path=source.name,id=3,replacement=self.source.name,
                           rotation=[0,0,90],align=["center","center","min"])
        self.assertEqual(replaced["after"]["size"],[80,120,16])
        self.assertEqual(replaced["after"]["min"][2],44)
        self.assertEqual(original,source.read_bytes())

    def test_section_crosses_negative_coordinates(self):
        r=self.send("section_model",path=self.source.name,axis="X",coordinateMm=-5)
        self.assertEqual(r["axes"],["Y","Z"])
        self.assertEqual(r["value"],-5)
        self.assertEqual(r["areaUnit"],"mm²")
        self.assertEqual(r["items"][0]["id"],1)
        self.assertTrue(all(Path(p).is_file() for p in r["files"]))
        self.assertEqual(len(r["files"]),3)
        self.send("section_model",False,path=self.box.name,axis="Z",coordinateMm=300)
        self.send("section_model",False,path=self.box.name,axis="Y",coordinateMm=0,ids=[1,1])
        self.send("section_model",False,path=self.box.name,axis="Q",coordinateMm=0)

    def test_edit_rejects_ambiguous_requests(self):
        for extra in ({"id":False,"operations":[]},{"id":3,"rotation":[1,0,0]},
                      {"id":1,"operations":[{"type":"run"}]},{"id":1,"replacement":self.box.name},
                      {"id":1,"replacement":"../out.step"},{"id":1,"align":["center"]},
                      {"id":1,"offset":[True,0,0]},{"id":1,"operations":[],"offset":[0,0,2]},
                      {"id":1,"rotation":[0,0,0]},{"id":1,"operations":[{}]}):
            self.send("modify_body",False,path=self.source.name,**extra)
        self.assertFalse(list(self.space.glob("操作-*")))

    def test_path_and_parameter_guards(self):
        outside=Path(self.tmp.name)/"out.step"
        shutil.copyfile(self.source,outside)
        (self.space/"bad.step").symlink_to(outside)
        for path in ("../out.step","bad.step","does-not-exist.step"):
            self.send("assemble_models",False,parts=[{"path":path}])
        self.send("assemble_models",False,parts=[{"path":self.source.name,"run":"bad"}])
        self.send("assemble_models",False,project=self.box.name,updates=[{"index":1,"asset":2}])
        self.send("assemble_models",False,parts=[],updates=[])
        self.send("extract_bodies",False,path=self.source.name,ids=[True])
        self.send("extract_bodies",False,path=self.source.name,ids=[2])
        self.send("convert_model",False,path=self.source.name,format="../changed.png")
        self.send("convert_model",False,path=self.source.name,format="step")
        self.assertFalse(list(self.space.glob("操作-*")))

    def test_markup_bad_fields(self):
        note={"kind":"箭头","xy":[0,.3,1,.8],"text":"","width":"中","color":"蓝"}
        self.assertEqual(mark_data.validate([note]),[note])
        for changed in ({"xy":[True,.2,.3,.4]},{"file":"extra"},{"kind":"bad"},{"xy":[.3]*5},
                        {"color":"#123"},{"text":"wrong"},{"xy":[0,0,.1,float("inf")]}):
            with self.assertRaises(ValueError):
                mark_data.validate([{**note,**changed}])
        bg=Image.new("RGBA",(180,120),(228,224,210,255))
        dest=self.space/"mark.ffmark"
        mark_data.save(dest,bg,[note])
        first=dest.read_bytes()
        with self.assertRaises(ValueError):
            mark_data.save(dest,bg,[])
        self.assertEqual(dest.read_bytes(),first)
        self.assertEqual(mark_data.load(dest)[1],[note])
        broken=self.space/"bad.ffmark"
        broken.write_bytes(first[:40])
        with self.assertRaises(ValueError):
            mark_data.load(broken)


if __name__=="__main__":
    unittest.main()
