"""Synthetic plate section dimensions, holes, and rejection of invalid locations."""
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
from part import Hole, Part
from step_design import native


class SectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        space=tempfile.TemporaryDirectory()
        cls.addClassCleanup(space.cleanup)
        cls.path=Path(space.name)/"板.step"
        plate=Part(width=40,height=30,depth=8,edge=0,corner=0,holes=[Hole(0,0,8)])
        native("part",cls.path,plate.dumps())
        cls.original=cls.path.read_bytes()

    def cut(self,axis="Z",value=4,ids=(1,)):
        return native("section",self.path,json.dumps(dict(axis=axis,value=value,ids=ids)))

    def tearDown(self):
        self.assertEqual(self.original,self.path.read_bytes())

    def test_through_hole(self):
        result=self.cut()
        self.assertAlmostEqual(result["area"],1200-16*math.pi,places=5)
        self.assertAlmostEqual(result["length"],140+8*math.pi,places=5)
        self.assertEqual(result["center"],[0,0,4])
        self.assertEqual(len(result["regions"]),1)
        self.assertEqual(len(result["regions"][0]["loops"]),2)
        self.assertLessEqual(result["tolerance"],.01)

    def test_disconnected_regions(self):
        for axis,span in [("X",30),("Y",40)]:
            with self.subTest(axis=axis):
                result=self.cut(axis,0)
                self.assertEqual(len(result["regions"]),2)
                self.assertAlmostEqual(result["area"],(span-8)*8,places=5)
                self.assertEqual(result["center"],[0,0,4])

    def test_reject_invalid_locations_and_indices(self):
        for args in (("Z",-1),("Z",9),("U",4),("X",1,[]),("Y",0,[2]),("Z",4,[1,1])):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.cut(*args)
