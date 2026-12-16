"""Run with /usr/bin/python3 and the desktop reader's numpy and XML dependencies."""
import csv
import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
from mesh_fixture import bookshelf,offset,box
from mesh_scene import Index,file_index,text_field,dimensions
from sw_mesh import NS,Scene,placements,restore
from sw_sources import sources,signature,stamp
from three_mf import convert,STL


class Files(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.src=self.root/"书架.SLDASM"
        self.src.touch()
        self.info=bookshelf(self.root,self.src)
        self.glb=self.root/"view.glb"
        self.scene=Index(self.glb)

    def test_visibility_search_duplicates(self):
        s=self.scene
        self.assertEqual((len(s.drawable),len(s.stored),len(s.unavailable)),(8,7,1))
        self.assertEqual(s.find("层板",s.stored),set())
        self.assertEqual(len(s.find("柜体 横板")),3)
        self.assertEqual(len(s.find("隔架",s.drawable)),2)
        side=s.find("侧板 通用")
        self.assertEqual(len(side),2)
        a,b=sorted(side)
        self.assertEqual(s.nodes[a].mesh,s.nodes[b].mesh)
        self.assertAlmostEqual(s.nodes[b].bounds[0]-s.nodes[a].bounds[0],.6)
        self.assertAlmostEqual(dimensions(s.bounds)[0],620,places=3)

    def test_subset_remaps_and_omits_metadata(self):
        path=self.root/"one.glb"
        ids=self.scene.find("侧板")
        self.scene.subset(ids,path)
        data=path.read_bytes()
        magic,version,size,n,block=struct.unpack_from("<4sIII4s",data)
        self.assertEqual((magic,version,size,block),(b"glTF",2,len(data),b"JSON"))
        g=json.loads(data[20:20+n])
        self.assertEqual([len(g[k]) for k in ("meshes","materials","nodes","bufferViews")],[1,1,2,3])
        self.assertTrue(all(set(m)=={"matrix","mesh"} for m in g["nodes"]))
        self.assertNotIn("SLD",str(g))
        total=sum(v["byteLength"] for v in g["bufferViews"])
        self.assertEqual(total,g["buffers"][0]["byteLength"])
        self.assertEqual(size,n+28+total)
        self.assertEqual(data[n+24:n+28],b"BIN\0")
        self.assertEqual(total,24*3*4*2+12*3*4)
        prim=self.scene.primitives[self.scene.nodes[min(ids)].mesh]
        original=b""
        for index in prim[:3]:
            start,length=self.scene.span(index)
            original+=self.glb.read_bytes()[start:start+length]
        self.assertEqual(data[n+28:],original)
        with self.assertRaises(FileExistsError):
            self.scene.subset(ids,path)
        for bad in [set(),{-2},self.scene.unavailable]:
            with self.assertRaises(ValueError):
                self.scene.subset(bad,self.root/"bad.glb")

    def test_duplicates_paths_and_changed_part(self):
        before=stamp(self.src)
        self.assertEqual(before,signature(self.src,sources(self.src)))
        self.assertNotEqual(before,signature(self.src,sources(self.src),False))
        a=min(self.scene.find("侧板"))
        original=self.root/"侧板.SLDPRT"
        self.assertEqual(self.scene.original(a,file_index(self.src),self.root),original)
        original.write_bytes(b"change")
        self.assertNotEqual(stamp(self.src),before)
        extra=self.root/"extra"
        extra.mkdir()
        secondary=extra/"侧板.sldprt"
        secondary.touch()
        self.assertIsNone(self.scene.original(a,file_index(self.src),self.root))
        self.assertIsNone(sources(self.src)[secondary.name])
        secondary.unlink()
        linked=extra/"copy.SLDPRT"
        linked.symlink_to(original)
        self.assertNotIn("copy.sldprt",file_index(self.src))
        self.assertIsNone(self.scene.original(a,{"侧板.sldprt":linked},self.root))
        self.assertIsNone(self.scene.original(a,{"侧板.sldprt":original},extra))
        (extra/"~$侧板.SLDPRT").touch()
        self.assertNotIn("~$侧板.sldprt",sources(self.src))

    def test_bom(self):
        target=self.root/"清单.csv"
        n=self.scene.write_bom(target,self.scene.stored)
        with target.open(encoding="utf-8-sig") as f:
            rows=list(csv.reader(f))[1:]
        self.assertEqual(n,len(rows))
        self.assertEqual([sum(int(row[i]) for row in rows) for i in (3,4,5)],[9,7,1])
        for formula in ("=A2","\t+2","  -3","\r\n@sum"):
            self.assertTrue(text_field(formula).startswith("'"))

    def test_broken_mesh_is_rejected(self):
        path=self.root/"bad.glb"
        data=self.glb.read_bytes()
        for broken in (b"x",data[:45],data[:-1],data.replace(b"Forma + F3D",b"Forma - F3D"),
                       data.replace(b'"byteOffset":0',b'"byteOffset":7',1)):
            path.write_bytes(broken)
            with self.assertRaises(ValueError):
                Index(path)
        vertices,normals,triangles=box(1,2,3)
        triangles[0,0]=len(vertices)
        with self.assertRaises(ValueError):
            Scene().add((vertices,normals,triangles),[offset(1,2,3)])

    def test_cache_checks_header_hash_and_trailing_content(self):
        from compression import zstd
        data=self.glb.read_bytes()
        info={**self.info,"gaps":0,"missing":1,"triangles":96}
        meta=dict(key="v",size=len(data),sha256=hashlib.sha256(data).hexdigest(),info=info)
        cache=self.root/"store.zst"
        out=self.root/"out.glb"
        for payload in (b"",data[:34],data+b"extra",data[::-1],data):
            cache.write_bytes(zstd.compress(json.dumps(meta).encode()+b"\n"+payload))
            self.assertIsNone(restore(cache,out,"wrong"))
            result=restore(cache,out,"v")
            if payload==data:
                self.assertTrue(result["cached"])
                self.assertEqual(out.read_bytes(),data)
            else:
                self.assertIsNone(result)
                self.assertFalse(out.exists())
        self.assertIsNone(restore(cache,out,"v"))


class Placements(unittest.TestCase):
    def example(self):
        root=ET.Element("config")
        def node(p,tag,**attr):
            return ET.SubElement(p,NS+tag,attr)
        node(root,"swConfiguration",swModelRef="bad")
        node(root,"swConfiguration",swModelRef="main",swMostRecentConfiguration="YES")
        node(root,"swFile",id="a",swPath=r"C:\x\Panel.SLDASM",swDocType="ASSEMBLY")
        node(root,"swFile",id="b",swPath=r"C:\x\Wall.SLDPRT",swDocType="PART")
        m=node(root,"swModel",id="main")
        sub=node(root,"swModel",id="left",swFileRef="a")
        node(root,"swModel",id="wall",swFileRef="b")
        node(m,"swReference",swModelRef="left",swName="Panel",swReferenceNumber="1",
             swTransform="1 0 0 0 0 1 0 0 0 0 1 0 0.3 0 0 1",swHidden="YES")
        node(m,"swReference",swSuppressed="YES")
        ref=node(sub,"swReference",swModelRef="wall",swName="Wall",swReferenceNumber="2",
                 swTransform="1 0 0 0 0 1 0 0 0 0 1 0 0.2 0 0 1")
        return root,sub,ref

    def test_assembly_placements(self):
        root,sub,ref=self.example()
        found,hidden,skipped=placements(root)
        key=("panel-1","wall-2")
        self.assertEqual(hidden,{key})
        self.assertEqual(skipped,1)
        mat,name,parents,_=found[key]
        self.assertEqual((mat[3,0],name,parents),(.5,"wall.sldprt",("panel.sldasm",)))

    def test_rejects_duplicate_cycle_missing_and_bad_matrix(self):
        for case in ("duplicate","cycle","missing","bad"):
            root,sub,ref=self.example()
            if case=="duplicate":
                sub.append(ref)
            if case=="cycle":
                ref.set("swModelRef","left")
            if case=="missing":
                ref.set("swModelRef","bad")
            if case=="bad":
                ref.set("swTransform","0 "*16)
            with self.assertRaises(ValueError):
                placements(root)


class Manufacturing(unittest.TestCase):
    doc="""<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="inch">
        <resources><object id="1"><mesh><vertices>
        <vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="2" z="0"/>
        </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
        <object id="2"><components><component objectid="1"/></components></object></resources>
        <build><item objectid="2" transform="-1 0 0 0 1 0 0 0 1 2 0 1"/></build></model>"""

    def run_model(self,doc):
        with tempfile.TemporaryDirectory() as d:
            src,target=Path(d)/"test.3mf",Path(d)/"preview.stl"
            with ZipFile(src,"w") as z:
                z.writestr("3D/3dmodel.model",doc)
            result=convert(src,target)
            return result,target.read_bytes()

    def test_units_and_mirrored_winding(self):
        meta,raw=self.run_model(self.doc)
        self.assertEqual(meta,{"size":[25.4,50.8,0.],"count":1,"parts":1})
        self.assertEqual(len(raw),134)
        points=np.frombuffer(raw[84:],dtype=STL)[0]["points"]
        np.testing.assert_allclose(points.min(axis=0),[25.4,0,25.4])
        self.assertGreater(np.cross(points[1]-points[0],points[2]-points[0])[2],0)

    def test_broken_reference_and_xml(self):
        for data in (self.doc.replace('objectid="1"','objectid="2"'),self.doc.replace('v3="2"','v3="3"'),
                     self.doc.replace('x="1"','x="NaN"'),self.doc.replace('objectid="1"','objectid="4"'),
                     self.doc.replace('objectid="1"','objectid="1" path="elsewhere.model"'),
                     '<!DOCTYPE model [<!ENTITY z "x">]>'+self.doc):
            with self.assertRaises(ValueError):
                self.run_model(data)


if __name__=="__main__":
    unittest.main()

