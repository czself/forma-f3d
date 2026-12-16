"""Offline CSV parsing, sampling, timestamps and safe publication on synthetic logs."""
import csv
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from threading import Event
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"bin"))
import signal_log_data as data
from signal_log_chart import export_png, render, samples, series_points, summarize


def table(body):
    return data.read_table(io.StringIO(body), "合成", "示例")


class LogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.input = self.root/"采样.CSV"

    def test_signed_difference_nan_and_exact_integers(self):
        log=table("time_ns,a,b\n1700000000000000000,99000000000000001,8\n"
                  "1700000000000000001,99000000000000007,\n1700000000000000002,99000000000000005,15.2\n")
        axis=data.axis_for(log,0)
        self.assertEqual(data.difference(log,1,0,1),"6")
        self.assertEqual(data.difference(log,1,2,1),"2")
        self.assertEqual(data.difference(log,2,1,2),"缺测")
        self.assertEqual(data.difference(log,2,2,0),"-7.2")
        self.assertIn("-1 ns",data.span_label(log,axis,2,1))
        self.assertIn("-2 行",data.span_label(log,data.axis_for(log,None),2,0))
        demo=data.example()
        x=data.axis_for(demo,0)
        self.assertIn("跨过 1 处断档",data.span_label(demo,x,1359,1360))
        self.assertNotIn("跨过",data.span_label(demo,x,1360,1362))
        self.assertNotIn("跨过",data.span_label(demo,x,1358,1359))

    def test_encodings_and_delimiters(self):
        for codec, sep, display in (
                ("utf-8", ",", "UTF-8"), ("utf-8-sig", ",", "UTF-8"),
                ("gb18030", ";", "GB18030"), ("utf-16", "\t", "UTF-16")):
            with self.subTest(codec=codec):
                body = "# 说明\r\n时间 (ms)|湿度|备注\r\n10|1.5|普通\r\n20|2|中文\r\n"
                if sep == ";":
                    body = body.replace("1.5", "1,5")
                self.input.write_bytes(body.replace("|", sep).encode(codec))
                log = data.load(self.input)
                self.assertEqual((log.encoding,log.names,log.numeric),
                                 (display,["时间 (ms)","湿度","备注"],[0,1]))
                self.assertEqual(log.size, 2)
                self.assertEqual(log.delimiter, sep)
                np.testing.assert_equal(log.values[1], [1.5, 2])
                a = data.axis_for(log, log.suggested_axis)
                self.assertEqual((a.unit, a.typical), ("ms", 10))

    def test_quoted_and_duplicate_headers(self):
        log = table('时间,"温度,甲",信号,信号,,按行号\n0,1,2,3,4,5\n1,2,3,4,5,6\n')
        self.assertEqual(log.names, ["时间","温度,甲","信号","信号 (2)","列 5","按行号 (2)"])
        self.assertEqual(log.values[1].tolist(), [1.,2.])
        self.assertEqual(data.axis_for(log, None).name, "按行号")
        log = table("1,2,3\n2,3,4\n3,4,5\n")
        self.assertEqual(log.names, ["列 1","列 2","列 3"])
        self.assertEqual(log.size, 3)
        self.assertIsNone(log.suggested_axis)
        self.assertEqual(table("25\n26\n27\n").size, 3)

    def test_irregular_sampling_and_markers(self):
        log = table("Time_us,v\n0,2\n2,3\n2,3\n4,bad\n6,4\n8,5\n32,10\n34,8\n")
        a = data.axis_for(log, log.suggested_axis)
        self.assertEqual((a.index,a.unit,a.typical), (0,"µs",2))
        self.assertEqual(a.repeats.tolist(), [2])
        self.assertEqual(a.gaps.tolist(), [6])
        self.assertEqual(a.limits(2,6), (1,5))
        self.assertEqual(a.nearest(2), 1)
        ids, breaks = series_points(a,log.values[1],0,8,0,34,1200)
        np.testing.assert_equal(ids, [0,1,2,4,5,6,7])
        np.testing.assert_equal(breaks, [3,5])

    def test_bad_time_is_never_sorted_or_imputed(self):
        for values, reason in [(["0","", "2"],"缺测"),(["0","4","2"],"倒序"),(["0","0","0"],"相同")]:
            with self.subTest(reason=reason):
                log = table("时间,值\n"+"".join(f"{x},{i}\n" for i,x in enumerate(values)))
                a = data.axis_for(log, log.suggested_axis)
                self.assertIsNone(a.index)
                self.assertIn(reason,a.reason)
                np.testing.assert_equal(a.x, [1.,2.,3.])
                np.testing.assert_equal(log.values[1], [0.,1.,2.])

    def test_wall_time_and_timezone(self):
        log = table("date,v\n2025-04-01T08:00:00+08:00,1\n2025-04-01T00:00:00.250Z,3\n")
        a = data.axis_for(log, log.suggested_axis)
        self.assertAlmostEqual(a.typical, .25, places=5)
        self.assertEqual(a.label(log,1), "2025-04-01 00:00:00.25Z")
        np.testing.assert_equal(a.x, [0.,.25])
        stamp = self.root/"时刻.csv"
        data.export_table(stamp,log,a,[1],0,.25)
        b = data.load(stamp)
        self.assertEqual(b.kinds[0], "utc")
        np.testing.assert_equal(b.values[0], log.values[0])
        log = table("x,y\n09:30:01.080,6\n09:30:01.180,7\n")
        a = data.axis_for(log,log.suggested_axis)
        self.assertEqual(a.label(log,0),"09:30:01.08")
        self.assertAlmostEqual(a.typical, .1, places=6)

    def test_large_integer_nanosecond_ticks_roundtrip(self):
        start = 1779123456789012321
        log = table("time_ns,data\n" + "".join(f"{start+k},{k+5}\n" for k in (0,12,29)))
        a = data.axis_for(log,log.suggested_axis)
        self.assertEqual((a.unit,a.index),("ns",0))
        self.assertEqual(a.x.tolist(),[0.,12.,29.])
        self.assertEqual(a.label(log,1),f"{start+12} ns")
        self.assertEqual(log.readout(0,2),str(start+29))
        target = self.root/"nanos.csv"
        data.export_table(target,log,a,[1],0,29)
        self.assertIn(str(start+12)+",",target.read_text())
        b = data.load(target)
        self.assertEqual(b.value_at(0,1),start+12)
        self.assertEqual(data.axis_for(b,0).x.tolist(),a.x.tolist())

    def test_broken_row_keeps_its_position(self):
        log = table("time,item,volts\n0,1,2\n1,2\n2,inf,nan\n3,wrong,3.4\n")
        self.assertEqual(log.malformed,1)
        self.assertEqual(log.size,4)
        self.assertEqual(log.numeric,[0,1,2])
        stats = summarize(log.values[2])
        self.assertEqual((stats.missing,stats.low,stats.high,stats.mean),(2,2.,3.4,2.7))
        a = data.axis_for(log,log.suggested_axis)
        self.assertIn("缺测",a.reason)
        self.assertEqual(a.index,None)
        self.assertEqual(summarize(log.values[1]).missing,3)

    def test_limits_and_unsupported_files(self):
        for body in ("","空行\n","数值\n1\n","名称,颜色\n甲,白\n乙,黑\n",
                     'x,y\n0,1\n1,"no end\n', "a,b\n1,0\n2,\x00\n",
                     "a\n1\n" + "x"*131073+"\n", ",".join(["x"]*129)):
            with self.subTest(first=body[:8]), self.assertRaises(ValueError):
                table(body)
        for key,value in (("MAX_ROWS",2),("MAX_CELLS",4),("MAX_COLS",1)):
            with patch.object(data,key,value), self.assertRaises(ValueError):
                table("t,w\n1,2\n3,4\n5,6\n")
        self.input.write_bytes(b"x,y\n1,2\n3,4\n")
        with patch.object(data,"MAX_BYTES",6), self.assertRaises(ValueError):
            data.load(self.input)
        link = self.root/"link.csv"
        link.symlink_to(self.input)
        fifo = self.root/"f.csv"
        os.mkfifo(fifo)
        for file in (link,fifo,self.root/"~$a.csv",self.root/"a.json"):
            with self.subTest(name=file.name), self.assertRaises(ValueError):
                data.load(file)
        self.input.write_bytes(b"\xff\xff\xff")
        with self.assertRaises(ValueError):
            data.load(self.input)

    def test_downsample_keeps_peak_and_breaks(self):
        x = np.arange(200_000, dtype=float)
        y = np.ones_like(x)
        y[401],y[404],y[405] = 150.,-119.,np.nan
        idx = samples(x,y,0,199999,55)
        self.assertIn(401,idx)
        self.assertIn(404,idx)
        self.assertNotIn(405,idx)
        self.assertLessEqual(len(idx),4*56)
        self.assertTrue(np.all(np.diff(idx)>0))
        log = data.Log("峰值","示例",",",["t","v"],[x,y],["number","number"],0)
        a = data.axis_for(log,0)
        idx,b = series_points(a,y,0,len(y),0,x[-1],55)
        self.assertEqual(len(b),1)
        self.assertLess(idx[b[0]-1],405)
        self.assertGreater(idx[b[0]],405)
        image,chart = render(log,a,[1],0,x[-1],900,420)
        self.assertEqual(image.size,(900,420))
        self.assertEqual(chart.tracks[0].stats.high,150.)
        self.assertEqual(chart.tracks[0].stats.low,-119.)
        self.assertAlmostEqual(chart.x_at(chart.pos(1344.52)),1344.52,places=7)

    def test_no_data_and_extremes_render(self):
        log = table("time,absent,flat,v\n0,7,1,1e115\n1,,1,-1e115\n2,,1,5\n")
        a = data.axis_for(log,0)
        image, geometry = render(log,a,[1,2,3],1,2,645,312)
        self.assertEqual(geometry.tracks[0].stats.missing, 2)
        self.assertGreater(geometry.tracks[1].high,geometry.tracks[1].low)
        self.assertEqual(image.size,(645,312))

    def test_export_normalized_selection_no_formula_and_no_overwrite(self):
        self.input.write_text('time,=A2*10,"@v",hidden\n0,-1,8,4\n1,1,,8\n2,3,3,2\n',encoding="utf-8")
        original = self.input.read_bytes()
        log = data.load(self.input)
        a = data.axis_for(log,0)
        target = self.root/"result.csv"
        data.export_table(target, log, a,[1,2],0,1)
        with target.open(encoding="utf-8-sig",newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows,[["time","'=A2*10","'@v"],["0.0","-1.0","8.0"],["1.0","1.0",""]])
        self.assertEqual(target.stat().st_mode & 0o777,0o600)
        old = target.read_bytes()
        for p in (self.input,target):
            with self.assertRaises(FileExistsError):
                data.export_table(p,log,a,[1],1,2)
        self.assertEqual(target.read_bytes(),old)
        self.assertEqual(self.input.read_bytes(),original)
        png = self.root/"image.png"
        export_png(png,log,a,[1],0,2)
        with Image.open(png) as image:
            self.assertEqual(image.width,2400)
            self.assertEqual(image.format,"PNG")
            image.verify()
        with self.assertRaises(FileExistsError):
            export_png(png,log,a,[1],0,2)
        self.input.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "移动或变化"):
            data.export_table(self.root/"other.csv",log,a,[1],0,2)
        self.assertFalse((self.root/"other.csv").exists())

    def test_cancel_no_partial_publication(self):
        stop = Event()
        stop.set()
        log = data.example()
        a = data.axis_for(log,0)
        with self.assertRaises(data.Cancelled):
            data.load(self.input,stop)
        with self.assertRaises(data.Cancelled):
            data.export_table(self.root/"out.csv",log,a,[1],10,30,stop)
        with self.assertRaises(data.Cancelled):
            export_png(self.root/"out.png",log,a,[1],10,30,stop)
        self.assertFalse(list(self.root.iterdir()))

