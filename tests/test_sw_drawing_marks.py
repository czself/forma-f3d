"""工程批注的数值、图元、保存和输出安全。"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageChops

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import mark_data
import sw_drawing_marks as drawing
import sw_drawing_print as plot


def mark(kind, text="", xy=(.12,.35,.68,.67)):
    return dict(kind=kind,text=text,xy=list(xy),width="中",color="红")


class MarkTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.image=Image.new("RGBA",(1100,760),"white")
        self.fields={k:"" for k in plot.FIELDS}
        self.fields.update({"图名":"传感器支架","纸张":"A4 横向","图号":"EC-001","版本":"B"})

    def test_calibration_estimates_only_with_known_baseline(self):
        line=mark("校准","42",(.1,.1,.5,.1))
        self.assertAlmostEqual(drawing.calibration([line],(1000,500)),.105)
        self.assertEqual(drawing.estimated("尺寸",(.1,.2,.3,.2),(1000,500),.105),"≈21.00 mm")
        self.assertEqual(drawing.estimated("直径",(.3,.25,.3,.45),(1000,500),.105),"≈10.50 mm")
        with self.assertRaises(ValueError):
            drawing.estimated("尺寸",(.1,.2,.3,.2),(1000,500),None)
        with self.assertRaises(ValueError):
            drawing.estimated("半径",(.1,.2,.1001,.2),(1000,500),1)
        self.assertIsNone(drawing.calibration([],self.image.size))
        self.assertIsNone(drawing.calibration([mark("校准","4",(.5,.5,.501,.5))],self.image.size))
        with self.assertRaises(ValueError):
            mark_data.validate([line,line])
        point=drawing.constrained((.5,.5),(.65,.85),(1000,500))
        self.assertAlmostEqual(point[0],.65)
        self.assertAlmostEqual(point[1],.8)

    def test_labels_reject_unreadable_values(self):
        bad={"形位公差":["位置度","位置度|Ø","平面度|4|AB|AB","位置度|0|A","未知|.2|A","位置度|NaN|A"],
             "基准":["12","abc","","A/B"],"校准":["NaN","1e1000","-3","0",""],
             "序号":["1 2","-1","000000"],"直径":["","* "*28],"中心线":["abc"]}
        for kind, texts in bad.items():
            for text in texts:
                with self.subTest(kind=kind,text=text),self.assertRaises(ValueError):
                    mark_data.validate([mark(kind,text)])
        with self.assertRaises(ValueError):
            mark_data.validate([mark("圆心","",(.5,.5,.5,.5))])
        self.assertEqual(drawing.label("直径","⌀5.5"),"5.5")
        self.assertEqual(drawing.label("基准","b"),"B")
        self.assertEqual(drawing.label("形位公差","垂直度 ｜ 0.2 ｜ A"),"垂直度|0.2|A")

    def test_all_symbols_raster_and_reopen(self):
        items=[mark("尺寸","50 ±0.1"), mark("校准","50"), mark("半径","12"),mark("直径","3.2"),
               mark("引线","线夹安装面"),mark("序号","2"),mark("基准","A"),mark("圆心"),mark("中心线")]
        items.extend(mark("形位公差",name+"|Ø0.01|A|B") for name in drawing.CHARACTERISTICS)
        for item in items:
            with self.subTest(item=item):
                final=mark_data.render(self.image,[item])
                self.assertTrue(ImageChops.difference(final,self.image.convert("RGB")).getbbox())
        out=self.root/"电控标注.ffmark"
        mark_data.save(out,self.image,items)
        reopened, restored=mark_data.load(out)
        self.assertEqual(restored,items)
        self.assertEqual(reopened.tobytes(),self.image.tobytes())

    def test_export_fails_closed(self):
        original=self.root/"a.pdf"
        original.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            plot.export_sheet(original,self.image,[],self.fields)
        self.assertEqual(original.read_bytes(),b"existing")
        for bad in ({"纸张":"A0"},{"图号":3},{"备注":"line\nbreak"},{"图名":"   "},{"未定义":"1"}):
            with self.assertRaises(ValueError):
                plot.checked(dict(self.fields,**bad))

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdfinfo") and
                         Path("/usr/bin/python3").exists() and
                         subprocess.run(["/usr/bin/python3","-IB","-c","import cairo"],
                                        capture_output=True).returncode==0,"未安装 PDF 工作组件")
    def test_title_block_vector_text(self):
        out=self.root/"标注.pdf"
        items=[mark("基准","B"),mark("引线","靠近支架") ,mark("形位公差","位置度|Ø0.2|B"),
               mark("文字","测试注释",(.7,.75)),mark("箭头"),mark("方框"),mark("椭圆"),mark("画笔")]
        plot.export_sheet(out,self.image,items,self.fields)
        text=subprocess.check_output(["pdftotext",out,"-"]).decode("utf-8")
        for expected in ["传感器支架","EC-001","靠近支架","测试注释","请勿按图量取"]:
            self.assertIn(expected,text)
        info=subprocess.check_output(["pdfinfo",out])
        self.assertIn(b"841.89 x 595.276",info)


if __name__ == "__main__":
    unittest.main()
