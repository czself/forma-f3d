"""自建流、示例图形与伪造异常数据。全程无需联网、私有图纸或商用软件。"""
from io import BytesIO
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"bin"))
from sw_drawing import candidates, CLEAN, MODEL, PAPER
import sw_drawing_data as data
from sw_import import read_sw


def image(size, color, fmt="PNG"):
    picture = Image.new("RGB", size, "white")
    pen = ImageDraw.Draw(picture)
    w, h = size
    pen.rectangle((2, 2, w-3, h-3), outline="#34475a", width=2)
    pen.rounded_rectangle((w*.24, h*.25, w*.76, h*.63), radius=max(2, w*.05), outline=color, width=3)
    for x in (.30, .70):
        for y in (.34, .54):
            r = h*.035
            pen.ellipse((w*x-r, h*y-r, w*x+r, h*y+r), outline=color, width=3)
    pen.line((w*.3, h*.65, w*.3, h*.77, w*.7, h*.77, w*.7, h*.65), fill=color, width=2)
    pen.text((w*.5-16, h*.78), "84.00", fill=color)
    out = BytesIO()
    picture.save(out, format=fmt)
    return out.getvalue()


def dib(size):
    raw = image(size, "#265584", "BMP")[14:]
    return struct.pack("<I", len(raw)) + raw


def entry(name, raw, crc=None, size=None):
    encoded = name.encode("ascii").translate(data.NIBBLES)
    packer = zlib.compressobj(7, wbits=-15)
    packed = packer.compress(raw) + packer.flush()
    return (struct.pack("<IHH5I", 0x140000, 6, 8, 0, zlib.crc32(raw) if crc is None else crc,
                        len(packed), len(raw) if size is None else size, len(encoded))
            + encoded + packed)


def utf(text):
    return b"\xff\xfe\xff" + bytes([len(text)]) + text.encode("utf-16-le")


def display(text, x=.1, y=.05, code=18):
    raw = bytearray(146 + 10*len(text))
    struct.pack_into("<II3d", raw, 0, len(raw), code, x, y, 0)
    raw[48:48+len(utf(text))] = utf(text)
    return bytes(raw)


def drawing(path, count=2, missing=None, empty=False):
    # 仅模拟经过验证的白名单流布局，不声称生成可编辑的 SolidWorks 工程图。
    names = ["底板" if i == 0 else f"接线位置 {i+1}" for i in range(count)]
    images = [image((480+i*40, 310+i*20), ["#225588","#ba431a","#016e52"][i%3]) for i in range(count)]
    blocks = []
    if not empty:
        blocks.extend([entry("PreviewPNG", images[0]), entry("Preview", dib((1100, 760)))])
        blocks.extend(entry(f"Images/Sheet_{i}", im) for i,im in enumerate(images) if i != missing)
    blocks.extend([
        entry("SheetPreviews/SheetNames", struct.pack("<H", count)+b"".join(utf(s)+b"\0"*4 for s in names)),
        entry("swXmlContents/KeyWords", b"\x86" + ('<?xml version="1.0" encoding="UTF-8"?><Keywords>'
                    '<Sheet Name="底板"><View>C:\\private\\支架.SLDPRT</View><View>支架.SLDPRT</View>'
                    '<ScaleNumerator>2.0</ScaleNumerator><ScaleDenominator>1.0</ScaleDenominator></Sheet>'
                    '<Sheet Name="图框模板"><View>不能当作图页.sldprt</View></Sheet></Keywords>').encode()),
        entry("swXmlContents/Tables", ('<Tables><Table Table_Type="BOM" Display_Name="电控清单" '
                    'SheetName="底板" Num_Rows="3" Num_Cols="2" ReferencedDocument="C:\\private\\abc">'
                    '<Row RowNum="1"><Column ColNum="1"><Text_Element Text="4"/></Column>'
                    '<Column ColNum="0"><Text_Element Text="铜柱"/></Column></Row>'
                    '<Row RowNum="0"><Column ColNum="0"><Text_Element Text="名称"/></Column>'
                    '<Column ColNum="1"><Text_Element Text="数量"/></Column></Row>'
                    '<Row RowNum="2"><Column ColNum="0"><Text_Element Text="=BAD()"/></Column>'
                    '<Column ColNum="1"><Text_Element Text="1"/></Column></Row></Table></Tables>').encode()),
        entry("Contents/DisplayLists", display("84.00")+display("接线口")+display("C:\\private\\目录"))])
    path.write_bytes(b"TEST\0\0\0\x04" + b"".join(blocks))
    return path


class DrawingTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.file = self.root/"支架.SLDDRW"
        self.output = self.root/"out"
        stubs = patch.object(data, "SAVED_MESH", self.root/"no-optional-reader")
        stubs.start()
        self.addCleanup(stubs.stop)

    def test_pages_and_pair(self):
        drawing(self.file, count=3, missing=1)
        original = self.file.read_bytes()
        info = read_sw(self.file, self.output)
        self.assertEqual(self.file.read_bytes(), original)
        self.assertNotIn("private", json.dumps(info))
        self.assertEqual(info["type"], "picture")
        self.assertFalse(info["complete"])
        self.assertEqual(len(info["sheets"]), 3)
        self.assertEqual(info["sheets"][0]["pixels"], [1100, 760])
        self.assertEqual(info["sheets"][0]["scale"], "2 ∶ 1")
        self.assertEqual(info["sheets"][0]["refs"], ["支架.SLDPRT"])
        self.assertNotIn("pixels", info["sheets"][1])
        self.assertEqual(info["sheets"][2]["name"], "接线位置 3")
        self.assertEqual(info["sheets"][2]["pixels"], [560, 350])
        self.assertEqual(info["texts"], [{"text":"84.00"},{"text":"接线口"}])
        self.assertEqual(info["tables"][0]["rows"], [["名称","数量"],["铜柱","4"],["=BAD()","1"]])
        self.assertFalse((self.output/"sheet-2.png").exists())
        pair = self.root/"test.png"
        for bad in (0, 2, 4, -3, True, 3.5, "3"):
            with self.assertRaises(ValueError):
                data.prepare_pair_sheet(self.file, bad, pair)
        self.assertEqual(data.prepare_pair_sheet(self.file, 3, pair)["pages"], 3)
        self.assertEqual(pair.read_bytes(), (self.output/"sheet-3.png").read_bytes())
        with self.assertRaises(FileExistsError):
            data.prepare_pair_sheet(self.file, 1, pair)
        with self.assertRaises(ValueError):
            read_sw(self.file, self.output)

    def test_non_drawing_preview_highest_resolution(self):
        path = drawing(self.file.with_suffix(".SLDPRT"), 1)
        self.assertFalse(read_sw(path, self.output, "preview")["complete"])
        with Image.open(self.output/"preview.png") as im:
            self.assertEqual(im.size, (1100, 760))

    def test_bad_bitmaps_are_skipped(self):
        good = image((160, 100), "black")
        blank = BytesIO()
        Image.new("RGB", (900, 500), "white").save(blank, format="PNG")
        streams = {"Preview":b"bad", "PreviewPNG":good, "Images/Sheet_0":blank.getvalue()}
        self.assertEqual(data.page_image(streams, [{}], 0).size, (160,100))
        self.assertIsNone(data.decode_image(good[:32]))

    def test_unassigned_document_preview_not_copied_to_every_page(self):
        streams = {"PreviewPNG":image((80, 90), "green"),
                   "SheetPreviews/SheetNames":b"\x02\0"+utf("一")+utf("二")}
        self.assertTrue(data.sheets(streams)[0]["unassigned"])
        old = image((120, 60), "black")
        streams.update({"Images/Sheet_0":old, "Images/Sheet_1":old, "Preview":dib((900,500))})
        records = data.sheets(streams)
        self.assertEqual(len(records),2)
        self.assertEqual(data.page_image(streams, records, 0).size,(120,60))

    def test_empty_and_guards(self):
        drawing(self.file, count=2, empty=True)
        with patch("sw_import.reader_preview", return_value=None), self.assertRaises(ValueError):
            read_sw(self.file, self.output)
        self.assertFalse((self.output/"preview.png").exists())
        good = entry("PreviewPNG", b"example")
        for raw in [entry("PreviewPNG", b"abc", crc=0), entry("PreviewPNG", b"a"*10000, size=10),
                    entry("PreviewPNG", b"abc", size=100*data.MB), entry("Images/Sheet_128", b"content"),
                    entry("Secret", b"private"), good[:-1], good+entry("PreviewPNG", b"other")]:
            self.assertEqual(data.modern(raw, True), {})
        self.assertEqual(data.modern(good,True), {"PreviewPNG":b"example"})

    def test_xml_and_text_guards(self):
        self.assertEqual(data.saved_tables(b'<!DOCTYPE x [<!ENTITY ext SYSTEM "file:///invalid">]><Tables>&ext;</Tables>'),[])
        self.assertEqual(data.saved_tables(b'<Tables><Table Num_Rows="20000" Num_Cols="2" /></Tables>'),[])
        self.assertEqual(data.saved_tables(b'<Tables><Table Num_Rows="1" Num_Cols="1"><Row RowNum="-1">'
            b'<Column ColNum="0"><Text_Element Text="abc"/></Column></Row></Table></Tables>'),[])
        invalid = display("80", float("nan")) + display("23", code=2) + display("9")[:-12]
        self.assertEqual(data.display_text(invalid), [])
        page = {"mm":[200, 100]}
        self.assertEqual(data.display_text(display("100"),page,(10,5,1010,505)),
                         [{"text":"100", "at":[510,255]}])
        self.assertIsNone(data.page_box(Image.new("RGB", (100,100), "gray"), page))
        self.assertEqual(data.model_name("../abc/接头.SLDASM"), "接头.SLDASM")
        self.assertFalse(data.model_name("x.step.sh"))
        self.assertFalse(data.safe_text("C:\\private\\text"))
        self.assertFalse(data.safe_text("/home/private"))

    def test_matches_only_nearby_regular_files(self):
        drawing(self.file)
        for name in ("支架.pDf", "支架.dxf", "支架.SLDPRT", "支架旧版.pdf", "支架-1.pdf", "~$支架.pdf",
                     "机架.SLDASM", "机架.SLDPRT", "支架_3D.step"):
            (self.root/name).write_bytes(b"text")
        (self.root/"支架.stp").touch()
        (self.root/"支架.svg").symlink_to(self.file)
        (self.root/"支架.step").mkdir()
        papers = candidates(self.file, CLEAN)
        self.assertEqual([c.path.name for c in papers], ["支架.pDf", "支架.dxf"])
        self.assertEqual([c.path.name for c in candidates(self.root/"支架.SLDPRT", PAPER)],
                         ["支架.pDf", "支架.dxf","支架.SLDDRW"])
        models = candidates(self.file, MODEL, ["机架.sldasm", "../机架.SLDPRT"])
        self.assertEqual([c.path.name for c in models], ["机架.SLDASM", "支架.SLDPRT"])
        self.assertEqual(models[0].checked(), self.root/"机架.SLDASM")
        models[0].path.unlink()
        models[0].path.symlink_to(self.file)
        with self.assertRaises(ValueError):
            models[0].checked()
        with patch("sw_drawing.LIMIT", 1), self.assertRaises(ValueError):
            candidates(self.file, CLEAN)


if __name__ == "__main__":
    unittest.main()
