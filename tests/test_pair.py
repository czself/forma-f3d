"""Document comparison should reject changed inputs and never invent exact mesh dimensions."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
from pair_data import brief, checked, delta, explain_prompt, pair_dimensions, source_record, valid_file


class PairTests(unittest.TestCase):
    def setUp(self):
        space=tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.path=Path(space.name)/"示例.PDF"
        self.path.write_bytes(b"pdf")
        self.a=dict(approx=False,size=[20,5,4],volume=400,bodies=1,path=str(self.path))
        self.b=dict(self.a,size=[20,4,5.125],volume=410)

    def test_record_invalidated_on_replacement(self):
        record=source_record(self.path,2)
        self.assertEqual(checked(record),self.path)
        replacement=self.path.with_name("new.PDF")
        replacement.write_bytes(b"new")
        replacement.replace(self.path)
        with self.assertRaises(ValueError):
            checked(record)

    def test_invalid_input(self):
        for page in [True,0,-1,1.3,"1",1000000]:
            with self.subTest(page=page),self.assertRaises(ValueError):
                source_record(self.path,page)
        for name in ("blank.step","~$a.step","link.pdf","data.txt"):
            p=self.path.with_name(name)
            if name=="link.pdf":
                p.symlink_to(self.path)
            else:
                p.write_bytes(b"" if name=="blank.step" else b"bytes")
            with self.subTest(name=name),self.assertRaises(ValueError):
                valid_file(p)

    def test_exact_only_and_no_path_in_payload(self):
        items=[self.a,self.b]
        self.assertIn("0 / -1 / +1.125 mm",delta(items))
        self.assertIn("-10 mm³",delta(items[::-1]))
        payload=pair_dimensions(items)
        self.assertNotIn(str(self.path),payload)
        self.assertEqual(json.loads(payload)["B"]["外包尺寸毫米"],self.b["size"])
        with self.assertRaises(ValueError):
            delta([self.a,dict(self.b,volume=float("inf"))])
        self.b["approx"]=True
        self.assertEqual(delta(items),"")
        self.assertIsNone(pair_dimensions(items))

    def test_explain_labels_and_uncertainty(self):
        flat=dict(type="PDF",flat=True,page=2,pages=3)
        self.assertIn("2 / 3",brief(flat))
        self.assertIn("左图为 B",explain_prompt([self.a,self.b],False,False,True,True))
        self.assertIn("不能据此判断实际比例",explain_prompt([flat,flat],True,True,False))
        self.assertIn("缺口",brief(dict(type="网格",internal=True,count=2,expected=3,gaps=1)))
