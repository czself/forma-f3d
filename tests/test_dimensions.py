"""Dimension history, private storage, drawing units, and export boundaries."""
import csv
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
from dim_draw import layout,save_csv,save_png,segments
from dimensions import History,LIMIT,Store,compare_points


def vertex(x=0,y=0,z=0):
    return dict(kind="vertex",point=[x,y,z])


def pixel(x,y):
    return dict(kind="pixel",point=[x,y])


def sample():
    h=History()
    for p in [vertex(),vertex(3,4),vertex(1,2),vertex(1,2,6)]:
        h.pick(p)
    return h


class DimensionTests(unittest.TestCase):
    def test_installation_coordinates(self):
        import numpy as np
        from reference_frame import instance_pose, three_points, pose_record
        base=three_points([10,20,0],[10,50,0],[0,30,0])
        target=instance_pose([0,0,-1,0, 0,1,0,0, 1,0,0,0, .02,.04,.05,1])
        pose=pose_record(base,target)
        np.testing.assert_allclose(pose["translation_mm"],[20,-10,50])
        np.testing.assert_allclose(base@pose["matrix_mm"],target,atol=1e-12)
        np.testing.assert_allclose(pose["rpy_rad"],[0,math.pi/2,-math.pi/2],atol=1e-12)
        np.testing.assert_allclose(pose["rotation_xyzw"],[.5,.5,-.5,.5])
        self.assertTrue(pose["rpy_singular"])
        with self.assertRaises(ValueError):
            three_points([0,0,0],[0,0,2],[0,0,5])
        with self.assertRaises(ValueError):
            instance_pose(np.diag([-1,1,1,1]))

    def test_history_and_pending(self):
        h=sample()
        self.assertEqual(len(h.rows),2)
        self.assertEqual(h.result(h.points)["distance"],6)
        h.select(0)
        self.assertEqual(h.result(h.points)["distance"],5)
        h.change("delete")
        self.assertEqual(len(h.rows),1)
        h.change("undo")
        self.assertEqual(h.active,0)
        h.change("redo")
        h.pick(vertex())
        self.assertEqual(len(h.points),1)
        self.assertEqual(len(h.data()["rows"]),1)
        h.change("undo")
        self.assertFalse(h.draft)
        self.assertEqual(len(h.rows),1)
        h.change("clear")
        self.assertFalse(h.rows)
        h.change("undo")
        self.assertEqual(h.result(h.points)["delta"],[0,0,6])

    def test_planes_and_csv(self):
        h=History()
        p=dict(kind="plane",normal=[0.,0.,1.],face="+Z",plane=0,point=[0.,0.,0.])
        q=dict(p,normal=[0.,0.,-1.],point=[3.,0.,4.],face="-Z",plane=4.)
        h.pick(p)
        h.pick(q)
        self.assertEqual(compare_points(p,q)["separation"],4.)
        self.assertEqual(compare_points(p,q)["distance"],5.)
        perpendicular=dict(p,normal=[1.,0.,0.],face="+X",point=[0.,5.,0.])
        self.assertAlmostEqual(compare_points(p,perpendicular)["angle"],90.)
        table=list(csv.reader(io.StringIO(h.csv())))
        self.assertEqual(len(table[0]),len(table[1]))
        self.assertEqual(float(table[1][table[0].index("平行面间距(mm)")]),4.)

    def test_invalid_points_and_limit(self):
        h=History()
        for invalid in [vertex(math.nan),vertex(math.inf),vertex(True),pixel(1,2),
                        dict(kind="plane",normal=[0,0,0],point=[1,2,3]),
                        dict(kind="center",point=[1,2,3],diameter=1,axis="unknown")]:
            with self.subTest(point=invalid),self.assertRaises(ValueError):
                h.pick(invalid)
        h.pick(vertex())
        with self.assertRaises(ValueError):
            h.pick(vertex())
        h.pick(vertex(0,1))
        for _ in range(LIMIT-1):
            h.pick(vertex())
            h.pick(vertex(0,1))
        with self.assertRaises(ValueError):
            h.pick(vertex())
        self.assertEqual(len(h.rows),LIMIT)

    def test_scale_and_angle(self):
        h=History((800,600))
        for p in [pixel(10,10),pixel(40,50),pixel(10,50),pixel(110,50)]:
            h.pick(p)
        self.assertIn("px",h.caption(h.rows[0]))
        for bad in (0,-1,math.inf,math.nan,True):
            with self.subTest(actual=bad), self.assertRaises(ValueError):
                h.calibrate(bad)
        h.calibrate(200)
        self.assertEqual(h.scale,2)
        self.assertEqual(len(h.rows),1)
        pair=h.rows[0]
        result=h.result(pair)
        self.assertEqual(result["distance"],100.)
        self.assertEqual(result["delta"],[60.,-80.])
        self.assertAlmostEqual(result["direction"],-53.130102,places=5)
        self.assertIn("≈",h.caption(pair))
        self.assertIn("校准估算",h.csv())
        h.change("undo")
        self.assertIsNone(h.scale)
        self.assertEqual(len(h.rows),2)
        h.change("redo")
        h.change("reset")
        self.assertIsNone(h.scale)
        with self.assertRaises(ValueError):
            h.pick(pixel(-1,5))

    def test_local_only_and_stale(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{"XDG_STATE_HOME":folder}):
            source=Path(folder)/"样件.step"
            source.write_bytes(b"STEP")
            store=Store(source)
            self.assertFalse(store.load(History()))
            self.assertFalse(store.file.parent.exists())
            h=sample()
            store.save(h)
            self.assertEqual(store.file.stat().st_mode&0o777,0o600)
            self.assertEqual(store.file.parent.stat().st_mode&0o777,0o700)
            self.assertNotIn(source.name,store.file.read_text())
            restored=History()
            other=Store(source)
            self.assertTrue(other.load(restored))
            self.assertEqual(restored.data(),h.data())
            h.change("delete")
            store.save(h)
            with self.assertRaisesRegex(ValueError,"其他窗口"):
                other.save(restored)
            source.write_bytes(b"STEP v2")
            with self.assertRaisesRegex(ValueError,"变化"):
                store.save(h)
            with self.assertRaisesRegex(ValueError,"未加载"):
                Store(source).load(History())

    def test_private_snapshot_page_scope_and_malformed_rows(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{"XDG_STATE_HOME":folder}):
            source=Path(folder)/"drawing.pdf"
            source.write_bytes(b"example")
            h=History((640,480))
            for p in [pixel(0,2),pixel(5,14),pixel(5,4),pixel(55,4)]:
                h.pick(p)
            h.calibrate(125)
            store=Store(source,["2D",1])
            store.save(h)
            self.assertFalse(Store(source,["2D",2]).load(History((640,480))))
            other=History((640,480))
            self.assertTrue(Store(source,["2D",1]).load(other))
            self.assertAlmostEqual(other.scale,2.5)
            data=json.loads(store.file.read_text())
            data["state"]["rows"][0][0]["point"]=[99999,0]
            store.file.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                Store(source,["2D",1]).load(other)
            self.assertEqual(other.data(),h.data())
            store.file.unlink()
            store.file.symlink_to(source)
            with self.assertRaises(ValueError):
                store.save(h)
            self.assertEqual(source.read_bytes(),b"example")

    def test_export_protection(self):
        h=History((200,150))
        for p in [pixel(5,5),pixel(150,40),pixel(190,145),pixel(145,45)]:
            h.pick(p)
        with tempfile.TemporaryDirectory() as folder:
            image=Image.new("RGB",(200,150),"white")
            target=Path(folder)/"dims.png"
            save_png(target,image,segments(h),1.)
            with Image.open(target) as png:
                self.assertEqual(png.size,image.size)
            before=target.read_bytes()
            with self.assertRaises(ValueError):
                save_png(target,image,segments(h),1.)
            self.assertEqual(target.read_bytes(),before)
            table=target.with_suffix(".csv")
            save_csv(table,h)
            self.assertEqual(table.read_bytes(),h.csv().encode("utf-8-sig"))
            with self.assertRaises(ValueError):
                save_csv(table,h)
            self.assertEqual(image.getpixel((5,5)),(255,255,255))
            link=target.with_name("other.csv")
            link.symlink_to(table)
            with self.assertRaises(ValueError):
                save_csv(link,h)

    def test_overlapping_labels_and_hidden_lines(self):
        lines=[([(10,180),(390,180)],"a","red"),([(10,180),(390,180)],"b","red"),
               ([(-80,-80),(-10,-10)],"c","red")]
        marks=list(layout(lines,(400,360),1.,lambda _: (110,20)))
        self.assertEqual(len(marks),2)
        self.assertNotEqual(marks[0][3],marks[1][3])

