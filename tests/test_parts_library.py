"""元件清单的数据校验、资料版本和多窗口编辑保护。"""
import copy
import csv
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import parts_library as data
from mesh_scene import text_field


class PartRecords(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        env=patch.dict(os.environ,{"XDG_STATE_HOME":str(self.root/"state")})
        env.start()
        self.addCleanup(env.stop)
        self.model=self.root/"演示.step"
        self.doc=self.root/"图纸.pdf"
        self.model.write_bytes(b"practice model")
        self.doc.write_bytes(b"practice file")
        self.record=dict(data.fields("演示","台灯","X2","4","仅供演示\n甲组"),links=[data.link(self.doc,page=2)],
                         source=data.source_for(self.model,"body-1","灯座"))
        self.key=data.new_id()
        self.db=data.private_dir()/"items.json"

    def create(self):
        return data.commit([(self.key,None,self.record)])[0]

    def test_local_state_and_removal(self):
        self.assertTrue(data.simple_mode())
        self.assertEqual(data.records(),{})
        self.assertFalse(data.private_dir().exists())
        data.save_mode(False)
        self.assertFalse(data.simple_mode())
        row=self.create()
        self.assertEqual(self.db.stat().st_mode&0o777,0o600)
        self.assertEqual(self.db.parent.stat().st_mode&0o777,0o700)
        self.assertEqual(data.records()[self.key],row)
        data.save_mode(True)
        self.assertEqual(data.records()[self.key],row)
        data.commit([(self.key,row["rev"],None)])
        self.assertEqual(data.records(),{})
        self.assertEqual(self.model.read_bytes(),b"practice model")
        self.assertEqual(self.doc.read_bytes(),b"practice file")

    def test_source_id_and_selection(self):
        row=self.create()
        with self.assertRaisesRegex(ValueError,"已有记录"):
            data.commit([(data.new_id(),None,self.record)])
        src=data.source_for(self.model,"body-2","灯座")
        other={**self.record,"source":src,"group":"其他"}
        all_rows=data.commit([(data.new_id(),None,other)])
        self.assertFalse(data.same_source(row["source"],src))
        self.assertTrue(data.same_source(src,other["source"]))
        self.assertEqual(len(list(data.filtered(all_rows,source=src))),2)
        self.assertEqual(list(data.filtered(all_rows,"x2 灯座 图纸 甲组","演示")),[row])
        self.assertFalse(list(data.filtered(all_rows,"没有此型号")))
        self.assertIsNone(data.source_for(None))

    def test_optimistic_transaction(self):
        row=self.create()
        edit={**row,"qty":7}
        changed=data.commit([(self.key,row["rev"],edit)])[0]
        self.assertNotEqual(changed["rev"],row["rev"])
        other={**self.record,"source":None}
        with self.assertRaisesRegex(ValueError,"刷新"):
            data.commit([(data.new_id(),None,other),(self.key,row["rev"],None)])
        self.assertEqual(list(data.records().values()),[changed])
        data.commit([(self.key,changed["rev"],None)])
        with self.assertRaisesRegex(ValueError,"刷新"):
            data.commit([(self.key,changed["rev"],row)])
        self.assertEqual(data.records(),{})

    def test_changed_bytes_and_cancel(self):
        doc=self.record["links"][0]
        st=self.doc.stat()
        self.assertEqual(data.status(doc),"未见变化")
        self.assertEqual(data.status(doc,True),"内容一致")
        self.doc.write_bytes(b"practice note")
        os.utime(self.doc,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.assertEqual(data.status(doc),"未见变化")
        self.assertEqual(data.status(doc,True),"已变化")
        stop=Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            data.status(doc,True,stop)
        self.doc.unlink()
        self.assertEqual(data.status(doc),"找不到")
        self.doc.symlink_to(self.model)
        self.assertEqual(data.status(doc,True),"不可读")

    def test_reject_nonregular_or_oversized(self):
        fifo=self.root/"管道.pdf"
        os.mkfifo(fifo)
        link=self.root/"链接.pdf"
        link.symlink_to(self.model)
        for value in (fifo,link,self.root/"~$锁.pdf","file:///tmp/图纸.pdf","相对.pdf",self.root/"bad\n.pdf",
                      self.root/"未知.xyz",self.root/"子目录/../演示.step"):
            with self.subTest(path=value),self.assertRaises(ValueError):
                data.link(value)
        with patch.object(data,"MAX_HASH",3),self.assertRaisesRegex(ValueError,"最多"):
            data.link(self.doc)
        with self.assertRaises(ValueError):
            data.link(self.model,page=2)

    def test_malformed_record_no_overwrite(self):
        self.create()
        for raw in (b"{",b"[]",b'{"schema":true,"items":[]}',b'{"schema":1,"items":[{}]}'):
            self.db.write_bytes(raw)
            with self.assertRaises(ValueError):
                data.commit([])
            self.assertEqual(self.db.read_bytes(),raw)
        raw=json.dumps({"items":[self.record],"schema":1}).encode()
        self.db.write_bytes(raw)
        with self.assertRaises(ValueError):
            data.records()
        self.db.unlink()
        self.db.symlink_to(self.model)
        with self.assertRaises((ValueError,OSError)):
            data.commit([])
        self.db.unlink()
        self.model.chmod(0o600)
        os.link(self.model,self.db)
        with self.assertRaises((ValueError,OSError)):
            data.records()
        self.assertEqual(self.model.read_bytes(),b"practice model")

    def test_reject_invalid_link_and_fields(self):
        row=self.create()
        for key,value in (("digest","g"*64),("page",0),("page",True),("size",0),("kind",{}),("path","x.jpg")):
            doc=copy.deepcopy(row)
            doc["links"][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                data.checked(doc)
        with self.assertRaisesRegex(ValueError,"同一页"):
            data.checked({**row,"links":row["links"]*2})
        for qty in ("-1","0","2.5",True,1000000,{"qty":2}):
            with self.assertRaises(ValueError):
                data.fields("","设备","",qty,"")
        with self.assertRaises(ValueError):
            data.fields("","  ","",1,"")
        with self.assertRaises(ValueError):
            data.fields("","灯\n管","",1,"")

    def test_import_encodings_names_only_and_table_protection(self):
        path=self.root/"清单.csv"
        for codec in ("gb18030","utf-8-sig"):
            path.write_text("名称,数量,项目,来源文件,备注\n演示灯,6,演示,/不存在/记录.csv,核对\n",encoding=codec)
            self.assertEqual(data.import_csv(path),[dict(name="演示灯",qty=6,model="",group="演示",
                                                       note="核对",links=[],source=None)])
        rows=list(data.csv_rows([{**self.record,"name":"=1+1","model":" +图纸"}]))
        self.assertNotIn(str(self.root),str(rows))
        self.assertIn("图纸.pdf 第2页",rows[1][-1])
        self.assertEqual(text_field(rows[1][1]),"'=1+1")
        self.assertEqual(text_field(rows[1][2]),"'+图纸")

    def test_reject_malformed_import(self):
        path=self.root/"清单.csv"
        for bad in ("", "名称,数量,数量\n灯,2,3", "名称,备注\n零件,6", "名称,数量\n灯,0",
                    '名称,数量\n"灯,1', "名称,数量\n灯,2,3", "名称,数量\n灯,"):
            path.write_text(bad)
            with self.subTest(cell=bad),self.assertRaises((ValueError,csv.Error)):
                data.import_csv(path)
        self.assertFalse(self.db.exists())


if __name__=="__main__":
    unittest.main()
