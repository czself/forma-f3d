"""模型编辑、零件定位、工程传输和摘要的本地回归。"""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
BIN=ROOT/"bin"
sys.path.insert(0,str(BIN))
import layout_model as l
from feature_tools import copies,seed_feature
from file_actions import save_data
from physical import mass_properties,density_value
from convert_model import convert,formats,verify
from review import parse_targets,check
from part import Part,Hole
from step_design import native


class Tools(unittest.TestCase):
    def test_side_face_seed_and_arrays(self):
        seed=seed_feature({"kind":"plane","plane":55,"point":[55,8,15],"face":"+X"})
        self.assertEqual((seed["face"],seed["plane"],seed["y"],seed["z"]),("+X",55,8,15))
        self.assertNotIn("x",seed)
        self.assertEqual([n["y"] for n in copies(seed,"linear",3,2,0)],[10,12])
        self.assertEqual(copies(seed,"mirror-v",2,0,10)[0]["z"],5)
        slot=dict(seed,type="slot",length=12,angle=10,y=1,z=0)
        group=copies(slot,"circular",4,0,0,90)
        self.assertEqual([n["angle"] for n in group],[100,10,100])
        self.assertEqual([n["z"] for n in group],[1,0,-1])
        self.assertEqual(copies(slot,"mirror-u",2,0,0)[0]["angle"],170)
        with self.assertRaises(ValueError):
            copies(slot,"circular",5,0,0,90)
        with self.assertRaises(ValueError):
            seed_feature({"kind":"cylinder","face":"+Z"})
        with self.assertRaises(ValueError):
            copies(slot,"linear",3,float("inf"),0)

    def test_requirements(self):
        got=parse_targets("长120、宽80、厚16毫米，四个直径10的通孔")
        self.assertEqual(got,{"板长":120,"板宽":80,"板厚":16,"通孔":4,"圆孔直径":10})
        self.assertEqual(parse_targets("外形尺寸12 × 8 × 2 cm"),{"外形 X":120,"外形 Y":80,"外形 Z":20})
        self.assertEqual(parse_targets("外形 X 2 inch"),{"外形 X":50.8})
        for query in ("从厚度18改成20，两个通孔","删除2个盲孔","凹槽长18宽3厚2",
                      "外形尺寸约 5×6×10","十二个通孔","四个圆孔，两个盲孔","直径40，长度50"):
            self.assertEqual(parse_targets(query),{},query)
        report=check(dict(size=[100,72,11],unit="mm",bodies=1,watertight=True),
                     Part(width=100,height=72,depth=11,holes=[Hole(x=0,y=0,diameter=8)]),
                     "长100宽72厚10毫米，一个直径8的通孔")
        findings={f.label:f.state for f in report}
        self.assertEqual(findings["板厚"],"有差异")
        self.assertEqual(findings["圆孔直径"],"相符")
        self.assertEqual(findings["通孔"],"相符")

    def test_mass(self):
        for value in (True,False,-1,0,"nan","inf",1001,None):
            with self.assertRaises(ValueError):
                density_value(value)
        body=dict(valid=True,surface_area=600,volume=1000,center=[0,0,0],inertiaMm5=[[0]*3 for _ in range(3)])
        result=mass_properties({1:body,2:dict(body,center=[4,0,0])},{1:1,2:3})
        self.assertAlmostEqual(result["massKg"],.004)
        self.assertEqual(result["centerMm"],[3,0,0])
        self.assertAlmostEqual(result["inertiaKgMm2"][1][1],.012)
        with self.assertRaises(ValueError):
            mass_properties({1:body},{})

    def test_targets_and_aliases(self):
        self.assertIn(".step",formats("drawing.IGS"))
        self.assertNotIn(".step",formats("drawing.3mf"))
        self.assertNotIn(".step",formats("drawing.STP"))
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            original=folder/"a.step"
            original.write_bytes(b"unchanged"*20)
            target=folder/"b.step"
            for method in (os.symlink,os.link):
                method(original,target)
                with self.assertRaises(ValueError):
                    save_data(target,(".step",),data="wrong")
                self.assertEqual(original.read_bytes(),b"unchanged"*20)
                target.unlink()
            with self.assertRaises(ValueError):
                save_data(folder/"new.exe",(".step",),data="no")
            with self.assertRaises(ValueError):
                save_data(original,(".step",),source=original)
            for ext in (".stl",".3mf",".glb",".obj",".png",".svg"):
                p=target.with_suffix(ext)
                p.write_bytes(b"not a mesh"*9)
                with self.assertRaises(ValueError):
                    verify(p)
            bad=original.with_suffix(".iges")
            bad.write_text("invalid IGES"*40)
            with self.assertRaises(ValueError):
                convert(bad,target)
            self.assertFalse(target.exists())


class Layout(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d=Path(self.tmp.name)
        self.parts=[l.empty_pose(1,"A"),l.empty_pose(1,"B"),l.empty_pose(1,"C")]
        self.source=self.d/"source-1.step"
        shutil.copyfile(ROOT/"docs/示例/02-沉孔槽板.step",self.source)
        self.project=self.d/"测试.ffasm"

    def test_archive_and_dedup(self):
        placed=l.attach(self.parts,2,0,1)
        l.pack(self.d,placed,self.project)
        archive=self.project.read_bytes()
        with zipfile.ZipFile(self.project) as z:
            self.assertEqual(set(z.namelist()),{"layout.json","source-1.step"})
            self.assertNotIn(str(self.d),z.read("layout.json").decode())
        new=self.d/"elsewhere"
        new.mkdir()
        self.assertEqual(l.unpack(self.project,new),placed)
        self.assertEqual((new/self.source.name).read_bytes(),self.source.read_bytes())
        with self.assertRaises(ValueError):
            l.pack(self.d,self.parts,self.project)
        self.assertEqual(self.project.read_bytes(),archive)
        with self.assertRaises(FileExistsError):
            l.unpack(self.project,new)
        self.assertEqual((new/self.source.name).read_bytes(),self.source.read_bytes())

    def test_readonly_selection_and_plan(self):
        metrics={"components":[dict(size=[2,3,4],min=[0,0,0],max=[2,3,4])]*3}
        context=l.ai_context(self.parts,metrics)
        self.assertEqual(set(context[0]),{"size","index","min","max","rotation","align","offset"})
        changed=l.apply_plan(self.parts,{"updates":[{"index":1,"offset":[10,20,5]}]})
        self.assertEqual(changed[0]["offset"],[10,20,5])
        self.assertEqual(self.parts[0]["offset"],[0]*3)
        for update in ({"index":True,"offset":[0]*3},{"index":1,"offset":[0,"2",1]},
                       {"index":1,"offset":[0,float("nan"),0]},{"index":1,"asset":2},{"index":2,"name":"new"},
                       {"index":1,"align":[{"index":1,"own":"max","other":"min"},None,None]},
                       {"index":3,"rotation":[2,3,4],"run":"hello"}):
            with self.assertRaises(ValueError):
                l.apply_plan(self.parts,{"updates":[update]})

    def test_delete_updates_datums(self):
        proposed=l.attach(self.parts,2,1,2)
        with self.assertRaises(ValueError):
            l.remove(proposed,1)
        reduced=l.remove(proposed,0)
        self.assertEqual([rule["index"] for rule in reduced[1]["align"]],[1,1,1])
        self.assertEqual(proposed[2]["align"][2]["index"],2)
        self.assertEqual(l.remove([self.parts[0]],0),[])

    def test_bad_archives(self):
        l.pack(self.d,self.parts,self.project)
        with zipfile.ZipFile(self.project) as z:
            manifest=json.loads(z.read("layout.json"))
        step=self.source.read_bytes()
        for case in ("unexpected","hash","type","missing","link","root"):
            path=self.d/(case+".ffasm")
            meta=json.loads(json.dumps(manifest))
            if case=="type":
                meta["parts"][0]["asset"]=True
            if case=="root":
                meta["parts"][0]["name"]="../outside"
            with zipfile.ZipFile(path,"w",zipfile.ZIP_DEFLATED) as z:
                z.writestr("layout.json",json.dumps(meta))
                if case=="unexpected":
                    z.writestr("../unlisted.txt","hi")
                if case=="link":
                    info=zipfile.ZipInfo(self.source.name)
                    info.external_attr=(stat.S_IFLNK|0o700)<<16
                    z.writestr(info,step)
                elif case!="missing":
                    z.writestr(self.source.name,step if case!="hash" else step+b"bad")
            dest=self.d/case
            dest.mkdir()
            with self.assertRaises(ValueError):
                l.unpack(path,dest)
            self.assertEqual(list(dest.iterdir()),[])
            self.assertFalse((self.d/"unlisted.txt").exists())

    def test_nested_alignment_and_roundtrip(self):
        layout=l.attach(l.attach(self.parts,1,0,2),2,1,2)
        layout[0]["offset"]=[28,42,9]
        layout[1]["rotation"]=[0,0,90]
        layout[1]["offset"]=[0,0,2]
        layout[2]["offset"]=[0,0,2]
        STEP=self.d/"test.step"
        completed=subprocess.run([l.TOOL,"assemble",STEP],input=json.dumps(layout),cwd=self.d,
                                 text=True,capture_output=True,timeout=30)
        self.assertEqual(completed.returncode,0,completed.stderr)
        stats=json.loads(completed.stdout)
        self.assertEqual(stats["size"],[120,120,52])
        for earlier,later in zip(stats["components"],stats["components"][1:]):
            self.assertAlmostEqual(later["min"][2],earlier["max"][2]+2)
        result=native("inspect",STEP)["metrics"]
        self.assertEqual(result["bodies"],3)
        self.assertEqual(result["size"],stats["size"])
        self.assertTrue(result["valid"])
        with self.assertRaises(ValueError):
            l.export(STEP,self.source)

    def test_native_picker_numbering_and_geometry(self):
        step=self.source
        scene=self.d/"pick.dat"
        subprocess.run([l.TOOL,"pick-mesh",step,scene],check=True,capture_output=True,timeout=30)
        self.assertEqual(scene.read_bytes()[:8],b"FFP1\x01\x00\x00\x00")
        self.assertGreater(scene.stat().st_size,1000)


if __name__=="__main__":
    unittest.main()
