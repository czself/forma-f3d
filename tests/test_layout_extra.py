"""装配原件、明细与位置复制的纯计算测试。无需显示服务。"""
import copy
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import layout_extra as extra
import layout_model as model


def apply(angles,point):
    # Independent point rotations in the same world-axis order as the native tool.
    x,y,z=point
    a,b,c=map(math.radians,angles)
    y,z=y*math.cos(a)-z*math.sin(a),y*math.sin(a)+z*math.cos(a)
    z,x=z*math.cos(b)-x*math.sin(b),z*math.sin(b)+x*math.cos(b)
    x,y=x*math.cos(c)-y*math.sin(c),x*math.sin(c)+y*math.cos(c)
    return [x,y,z]


class LayoutExtra(unittest.TestCase):
    def setUp(self):
        self.parts=[model.empty_pose(1,"底板"),model.empty_pose(2,"盒子")]
        self.parts[1]["align"][2]={"index":1,"own":"min","other":"max"}
        self.parts[1]["rotation"]=[20,40,80]
        self.parts[1]["offset"]=[50,0,0]
        self.report={"bodies":3,"components":[
            {"shift":[0,0,0],"min":[-80,-80,0],"max":[80,80,8],"bodies":1},
            {"shift":[50,0,8],"min":[45,-5,8],"max":[55,5,14],"bodies":2}]}

    def array(self,**options):
        return extra.pattern(self.parts,self.report,1,options.pop("count",4),**options)

    def near(self,a,b):
        self.assertEqual(len(a),len(b))
        for x,y in zip(a,b):
            self.assertAlmostEqual(x,y,places=7)

    def test_linear_bakes_alignment_without_detaching_original(self):
        before=copy.deepcopy(self.parts)
        p=self.array(step=[-2,1,10])
        self.assertEqual(p[:2],before)
        self.assertEqual([x["offset"] for x in p[2:]],[[48,1,18],[46,2,28],[44,3,38]])
        self.assertEqual(p[-1]["align"],[None]*3)
        self.assertEqual(p[-1]["rotation"],[20,40,80])
        self.assertEqual(p[-1]["asset"],2)
        p[0]["offset"][0]=99
        p[1]["rotation"][1]=99
        self.assertEqual(self.parts,before)

    def test_no_duplicate_at_full_turn_and_negative_half_turn(self):
        full=self.array(axis=2,origin=[0,0,11],arc=360)
        for p,t in zip(full[2:],[[0,50,8],[-50,0,8],[0,-50,8]]):
            self.near(p["offset"],t)
            self.assertEqual(p["rotation"],[20,40,80])
        half=self.array(count=3,axis=2,origin=[10,-10,0],arc=-180)
        self.near(half[2]["offset"],[20,-50,8])
        self.near(half[3]["offset"],[-30,-20,8])

    def test_follow_rotation_moves_a_point_rigidly_on_all_axes(self):
        # The source box centre differs from the placed box centre after rotation.
        pivot=[6,4,8]
        world=[1,2,3]
        local=[5,-9,2]
        shift=self.report["components"][1]["shift"]
        for rot in ([24,-17,51],[20,90,72],[-90,-90,270],[0,0,0]):
            self.parts[1]["rotation"]=rot
            original=[a+b+c-d for a,b,c,d in zip(pivot,shift,apply(rot,local),world)]
            for axis in range(3):
                copy=self.array(count=2,axis=axis,origin=world,arc=-90,follow=True,source_center=pivot)[2]
                spin=[0,0,0]
                spin[axis]=-90
                result=[a+b+c-d for a,b,c,d in zip(pivot,copy["offset"],apply(copy["rotation"],local),world)]
                self.near(result,apply(spin,original))

    def test_reject_invalid_or_collapsed_patterns(self):
        before=copy.deepcopy(self.parts)
        cases=({"count":1},{"count":True},{"count":128},{"count":2.5},
               {"arc":0},{"arc":361},{"axis":-1},{"axis":3},{"arc":math.nan},
               {"step":[0,0,0]},{"step":[3,6]},{"step":[1e6,1,0]},
               {"step":[math.inf,1,0]},{"origin":[50,0,0]},{"follow":True})
        for options in cases:
            with self.subTest(**options),self.assertRaises(ValueError):
                self.array(**options)
        self.report["bodies"]=1999
        with self.assertRaises(ValueError):
            self.array(step=[40,0,0])
        self.assertEqual(before,self.parts)

    def test_replace_one_or_many_does_not_alter_pose_or_history(self):
        p=self.array(step=[0,10,0])
        p[-1]["align"][1]={"index":2,"own":"min","other":"max"}
        before=copy.deepcopy(p)
        for all_same in (False,True):
            result=extra.replace_asset(p,1,3,all_same,label="小盒")
            for i,(old,new) in enumerate(zip(p,result)):
                target=i==1 or (i>1 and all_same)
                self.assertEqual(new,{**old,"name":"小盒","asset":3} if target else old)
            result[-1]["align"][1]["index"]=1
        for invalid in (-1,5,True):
            with self.assertRaises(ValueError):
                extra.replace_asset(p,invalid,3)
        with self.assertRaises(ValueError):
            extra.replace_asset(p,1,129)
        self.assertEqual(before,p)

    def test_bill_counts_source_ids_even_when_names_match(self):
        p=self.array(count=3,step=[0,10,0])
        p[1]["name"]="底板"
        p[2]["name"]="小盒"
        r=copy.deepcopy(self.report)
        r["components"]+=r["components"][1:]*2
        groups=extra.inventory(p,r)
        self.assertEqual([g["ids"] for g in groups],[[1],[2,3,4]])
        self.assertEqual(list(extra.bill_rows(groups))[-1],
                         [2,"底板",3,2,6,"2、3、4","底板、小盒、盒子 · 3"])
        with self.assertRaises(ValueError):
            extra.inventory(p,self.report)

    def test_next_asset_keeps_existing_sources(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(1,129):
                self.assertEqual(extra.next_asset(d),i)
                model.asset_path(d,i).touch()
            with self.assertRaises(ValueError):
                extra.next_asset(d)
            model.asset_path(d,108).unlink()
            self.assertEqual(extra.next_asset(d),108)


if __name__=="__main__":
    unittest.main()
