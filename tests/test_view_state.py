"""视图记录只随保存操作落盘，且与几何及源文件版本绑定。"""
import copy
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import view_state as vs


class ViewStateTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.src=self.root/"样例.STEP"
        self.src.write_bytes(b"test")
        env=patch.dict(os.environ,{"XDG_STATE_HOME":str(self.root/"private")})
        env.start()
        self.addCleanup(env.stop)
        self.store=vs.ViewStore(self.src,"step",["shapes",3],{1,2,3})
        self.state=dict(visible=[1,2],selected=[2],camera=dict(eye=[1,1,2],target=[0,0,0],up=[0,1,0],
                    parallel=True,scale=6,angle=30),amount=0,axis="X",ratio=.35,reverse=False,edge=True,ghost=True)

    def test_writes_are_private_and_explicit(self):
        a=self.store
        self.assertEqual(a.read(),{})
        self.assertFalse(vs.directory().exists())
        row=a.save("  顶视   ",self.state)["顶视"]
        self.assertNotIn(str(self.src),a.file.read_text())
        self.assertNotIn(self.src.name,a.file.read_text())
        self.assertEqual(a.file.stat().st_mode & 0o777,0o600)
        self.assertEqual(vs.directory().stat().st_mode & 0o777,0o700)
        a2=vs.ViewStore(self.src,"step",["shapes",3],{1,2,3})
        self.assertEqual(a2.get("顶视",row["time"]),self.state)
        self.assertEqual(a2.delete("顶视",row["time"]),{})
        self.assertFalse(a.file.exists())

    def test_geometry_mode_path_and_file_revision(self):
        a=self.store
        rec=a.save("剖切",self.state)["剖切"]
        other=vs.ViewStore(self.src,"step",["different"],{1,2,3})
        self.assertIn("剖切",other.read())
        with self.assertRaisesRegex(ValueError,"变化"):
            other.get("剖切",rec["time"])
        another=vs.ViewStore(self.src,"mesh",["shapes",3],{1,2,3})
        self.assertEqual(another.read(),{})
        second=self.root/"copy.STEP"
        second.write_bytes(self.src.read_bytes())
        self.assertEqual(vs.ViewStore(second,"step",["shapes",3],{1,2,3}).read(),{})
        self.src.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"变化"):
            a.save("新视图",self.state)
        with self.assertRaisesRegex(ValueError,"变化"):
            a.get("剖切",rec["time"])
        self.assertEqual(other.delete("剖切",rec["time"]),{})

    def test_assembly_files_and_unavailable_ids(self):
        main=self.root/"书柜.SLDASM"
        sub=self.root/"子目录"/"板.SLDPRT"
        sub.parent.mkdir()
        main.touch()
        sub.touch()
        store=vs.ViewStore(main,"mesh",["shape",2],{1,2},{1,2,3})
        state=dict(self.state,selected=[3])
        rec=store.save("隐藏件",state)["隐藏件"]
        self.assertEqual(store.get("隐藏件",rec["time"])["selected"],[3])
        with self.assertRaises(ValueError):
            store.save("不可用",dict(state,visible=[3]))
        sub.write_bytes(b"change ref")
        with self.assertRaisesRegex(ValueError,"变化"):
            store.get("隐藏件",rec["time"])

    def test_simultaneous_clients_and_full_limit(self):
        a=self.store
        t=a.save("a",self.state)["a"]["time"]
        b=vs.ViewStore(self.src,"step",["shapes",3],{1,2,3})
        b.save("a",dict(self.state,ratio=.53),t)
        b.save("b",self.state)
        with self.assertRaises(ValueError):
            a.delete("a",t)
        with self.assertRaises(ValueError):
            a.save("a",self.state,t)
        with self.assertRaises(ValueError):
            a.save("b",self.state)
        self.assertEqual(a.read()["a"]["state"]["ratio"],.53)
        for i in range(vs.MAX_VIEWS-2):
            a.save(str(i),self.state)
        with self.assertRaisesRegex(ValueError,"最多"):
            a.save("new",self.state)
        self.assertEqual(len(b.read()),vs.MAX_VIEWS)

    def test_bad_state_never_written(self):
        for name in (" ","","a\n","x"*41,12):
            with self.assertRaises(ValueError):
                self.store.save(name,self.state)
        for key,value in [("amount",.3),("visible",[]),("visible",[1,1]),("visible",[4]),
                          ("selected",[True]),("selected",[1.5]),("axis","Q"),("ratio",float("nan")),
                          ("ratio",-1.),("reverse",0),("edge","true"),("other",True)]:
            with self.subTest(key=key,val=value),self.assertRaises(ValueError):
                self.store.save("test",dict(self.state,**{key:value}))
        for key,value in [("eye",[0,0,0]),("up",[0,0,0]),("up",[1,0]),("scale",0),("angle",180),
                          ("eye",[0,4,0]),("parallel",1),("target",[1,2,1e100]),("scale",float("inf"))]:
            test=copy.deepcopy(self.state)
            test["camera"][key]=value
            with self.subTest(key=key,val=value),self.assertRaises(ValueError):
                self.store.save("test",test)
        self.assertFalse(self.store.file.exists())

    def test_rejects_insecure_or_damaged_store(self):
        a=self.store
        a.save("旧",self.state)
        rec=json.loads(a.file.read_text())
        rec["rows"]["旧"]["state"]["camera"]["scale"]=0
        a.file.write_text(json.dumps(rec))
        old=a.file.read_bytes()
        with self.assertRaises(ValueError):
            a.save("新",self.state)
        self.assertEqual(a.file.read_bytes(),old)
        a.file.write_bytes(b"not json")
        with self.assertRaises(ValueError):
            a.read()
        a.file.unlink()
        other=self.root/"sensitive"
        other.write_bytes(b"do not modify")
        a.file.symlink_to(other)
        with self.assertRaises(ValueError):
            a.save("新",self.state)
        self.assertEqual(other.read_bytes(),b"do not modify")
        a.file.unlink()
        path=a.file.parent
        path.rmdir()
        path.symlink_to(self.root)
        with self.assertRaises(ValueError):
            a.save("新",self.state)

    def test_private_redirected_state_directory(self):
        root=vs.directory().parent
        root.parent.mkdir()
        redirected=self.root/"other"/"state"
        redirected.mkdir(parents=True,mode=0o700)
        root.symlink_to(redirected)
        rec=self.store.save("前视",self.state)["前视"]
        self.assertEqual(self.store.get("前视",rec["time"]),self.state)
        self.assertTrue((redirected/"views"/self.store.file.name).is_file())
        redirected.chmod(0o777)
        with self.assertRaisesRegex(ValueError,"权限"):
            self.store.read()

    def test_rename_preserves_geometry_and_rejects_duplicates(self):
        a=self.store
        row=a.save("原图",self.state)["原图"]
        a.save("另一视图",dict(self.state,ratio=.41))
        with self.assertRaisesRegex(ValueError,"同名"):
            a.rename("原图","另一视图",row["time"])
        self.assertEqual(a.read()["原图"],row)
        self.assertEqual(a.rename("原图","底部",row["time"])["底部"]["state"],self.state)
        self.assertNotIn("原图",a.read())
        with self.assertRaisesRegex(ValueError,"刷新"):
            a.rename("原图","底部",row["time"])

    def test_io_failure_preserves_old_record(self):
        a=self.store
        a.save("old",self.state)
        previous=a.file.read_bytes()
        with patch("view_state.os.fsync",side_effect=OSError("磁盘空间不足")),self.assertRaises(OSError):
            a.save("new",self.state)
        self.assertEqual(previous,a.file.read_bytes())
        self.assertEqual(list(a.file.parent.iterdir()),[a.file])


if __name__=="__main__":
    unittest.main()
