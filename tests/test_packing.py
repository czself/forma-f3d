"""只用临时目录内的模拟文件测试本机归档。"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import assembly_pack as pack


class Bundle(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)/"练习"
        self.sub=self.base/"零件"
        self.sub.mkdir(parents=True)
        self.main=self.base/"盒.SLDASM"
        self.main.write_bytes(b"main")
        self.first=self.sub/"盖.sldprt"
        self.first.write_bytes(b"lid")
        self.second=self.sub/"底座.SLDPRT"
        self.second.write_bytes(b"bottom")
        (self.base/"~$副本.sldasm").write_bytes(b"lock")
        (self.base/"无关.SLDPRT").write_bytes(b"unrelated")
        self.target=self.base.parent/"归档.zip"
        self.names=["盖.SLDPRT","底座.SLDPRT"]

    def plan(self,omitted=0):
        with patch.object(pack,"read_names",return_value=(self.names,omitted)):
            return pack.plan(self.main)

    def test_xml_uses_names_only_and_skips_original_self_path(self):
        xml=ElementTree.fromstring(r"""<doc xmlns="urn:sw">
        <swConfiguration id="1" swModelRef="top"/><swModel id="top" swFileRef="self"/>
        <swFile id="self" swPath="C:\files\Renamed.SLDASM"/>
        <swFile id="a" swPath="../../first.SLDPRT"/><swFile id="b" swPath="\\server\folder\B.SLDASM"/>
        <swFile id="c" swPath="C:\private\readme.txt"/><swFile id="d" swPath="C:\a\FIRST.SLDPRT"/>
        <swReference swModelRef="none"/></doc>""")
        self.assertEqual(pack.references(xml),(["first.SLDPRT","B.SLDASM"],2))
        with self.assertRaises(ValueError):
            pack.references(ElementTree.fromstring("<doc/>"))

    def test_relative_layout_no_private_or_unrelated_files(self):
        data=self.plan()
        self.assertEqual(pack.totals(data),(3,0,13))
        report=pack.archive(data,self.target)
        self.assertEqual(self.target.stat().st_mode & 0o777,0o600)
        with ZipFile(self.target) as z:
            self.assertNotIn(str(self.base),z.read(pack.MANIFEST).decode())
            self.assertEqual(json.loads(z.read(pack.MANIFEST)),report)
            self.assertEqual(set(z.namelist()),{"盒.SLDASM","零件/盖.sldprt","零件/底座.SLDPRT",pack.MANIFEST})
            for entry in report["文件"]:
                self.assertEqual(hashlib.sha256(z.read(entry["相对路径"])).hexdigest(),entry["SHA256"])
        old=self.target.read_bytes()
        with self.assertRaises(ValueError):
            pack.archive(data,self.target)
        self.assertEqual(old,self.target.read_bytes())

    def test_missing_and_explicit_partial(self):
        self.second.unlink()
        data=self.plan(1)
        self.assertEqual(pack.totals(data)[:2],(2,2))
        with self.assertRaises(ValueError):
            pack.archive(data,self.target)
        report=pack.archive(data,self.target,partial=True)
        self.assertEqual(report["未收录"],2)

    def test_duplicates_and_user_decision(self):
        other=self.base/"盖.SLDPRT"
        other.write_bytes(b"new")
        data=self.plan()
        self.assertEqual(pack.totals(data)[:2],(2,1))
        ix=next(i for i,r in enumerate(data["rows"]) if not r["path"])
        with self.assertRaises(ValueError):
            pack.choose(data,ix,self.second)
        pack.choose(data,ix,self.first)
        self.assertEqual(pack.totals(data)[:2],(3,0))
        pack.archive(data,self.target)
        with ZipFile(self.target) as z:
            self.assertEqual(z.read("零件/盖.sldprt"),b"lid")
            self.assertNotIn("盖.SLDPRT",z.namelist())

    def test_cancel_and_changes_no_partial_file(self):
        data=self.plan()
        stop=Event()
        with self.assertRaises(InterruptedError):
            pack.archive(data,self.target,cancel=stop,progress=lambda *_:stop.set())
        self.assertFalse(self.target.exists())
        self.first.write_bytes(b"modified")
        with self.assertRaises(ValueError):
            pack.archive(data,self.target)
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.target.parent.glob(".forma-pack-*")),[])

    def test_reject_links_even_after_scan(self):
        data=self.plan()
        moved=self.base.parent/"外部"
        self.sub.rename(moved)
        self.sub.symlink_to(moved)
        with self.assertRaises(ValueError):
            pack.archive(data,self.target)
        self.assertFalse(self.target.exists())
        self.assertEqual(pack.totals(self.plan())[:2],(1,2))
        self.sub.unlink()
        self.sub.mkdir()
        self.first.symlink_to(moved/self.first.name)
        self.assertEqual(pack.totals(self.plan())[:2],(1,2))
        alias=self.base/"main.sldasm"
        alias.symlink_to(self.main)
        with self.assertRaises(ValueError):
            pack.plan(alias)


if __name__=="__main__":
    unittest.main()
