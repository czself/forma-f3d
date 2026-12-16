"""PDF 文字定位及后台任务的边界检查。全部输入在测试时合成。"""
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import pdf_search as pdf


def record(level,number,text,x=0,y=0,w=100,h=80):
    return "\t".join(map(str,(level,number,0,0,0,0,x,y,w,h,100,text)))+"\n"


def sample(page=1):
    return (record(1,page,"###PAGE###")+record(4,page,"###LINE###")
            +record(5,page,"PT-4",4,6,6,8)+record(5,page," 顶 面",12,6,18,8)
            +record(4,page,"###LINE###")+record(5,page,"pT-4",15,18,12,8))


class Coordinates(unittest.TestCase):
    def test_navigate(self):
        data=sample()+record(1,2,"###PAGE###")+sample(3)
        pages=pdf.pages_in(data,"p t-4")
        self.assertEqual([p.number for p in pages],[1,2,3])
        self.assertEqual([p.text for p in pages],[True,False,True])
        self.assertEqual([len(p.hits) for p in pages],[2,0,2])
        self.assertEqual([p.hits[0][1] for p in (pages[0],pages[-1])],[(4,6,10,14)]*2)
        self.assertEqual(pdf.text_matches(data,(1000,800),"pt-4顶 面")[0][1],(40,60,300,140))
        self.assertFalse(pdf.text_matches(data,(1000,800),"顶面 pt-4"))
        self.assertFalse(pdf.text_matches(data,(1000,800),""))
        self.assertFalse(pdf.text_matches(data,(1000,800),"no-match"))

    def test_rotated_and_bad_boxes(self):
        data=record(1,1,"###PAGE###",w=600,h=420)+record(5,1,"图",110,480,10,20)
        self.assertEqual(pdf.text_matches(data,(840,1200),"图"),[("图",(220,960,240,1000))])
        with self.assertRaises(ValueError):
            pdf.text_matches(data,(170,150),"图")
        self.assertEqual(pdf.text_matches(data,(1200,840),"图"),[])
        page=pdf.pages_in(data+record(5,1,"图",30,20,50,45),"图")[0]
        self.assertEqual(page.marks((1200,840),1)[1],0)
        with self.assertRaises(ValueError):
            page.marks((1200,840),0)
        for x in ("inf","-inf","nan","x"):
            self.assertFalse(pdf.text_matches(record(1,1,"p")+record(5,1,"M",x,4,4,4),(100,80),"M"))

    def test_limit_and_stop(self):
        page=pdf.pages_in(sample(),"pt-4",limit=1)[0]
        self.assertEqual(len(page.hits),1)
        self.assertTrue(page.truncated)
        stop=Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            pdf.pages_in(sample(),"pT-4",stop)

    def test_out_of_order(self):
        with self.assertRaises(ValueError):
            pdf.pages_in(record(1,2,"p")+record(5,1,"Mismatch"),"Mismatch")


class Tasks(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder=Path(work.name)
        self.src=self.folder/"合成图.pdf"
        self.src.write_bytes(b"PDF")
        self.stamp=pdf.stamp(self.src)

    def run_task(self,first,last,extract=None):
        task=pdf.Search(self.src,self.stamp,"pt-4",first,last)
        def pages(path,first,last,stop):
            return "".join(sample(i) for i in range(first,last+1))
        with patch.object(pdf,"extract",side_effect=extract or pages):
            task.run()
        messages=[]
        while not task.output.empty():
            messages.append(task.output.get_nowait())
        return messages

    def test_chunking_and_limits(self):
        result=self.run_task(1,39)
        self.assertEqual([value.number for kind,value in result if kind=="page"],list(range(1,40)))
        self.assertEqual(result[-1][0],"done")
        with patch.object(pdf,"ALL_MATCHES",5):
            result=self.run_task(1,60)
        self.assertEqual(result[-1],("limit",False))
        self.assertEqual(sum(len(value.hits) for kind,value in result if kind=="page"),5)
        with patch.object(pdf,"SEARCH_SECONDS",-1):
            self.assertEqual(self.run_task(1,1),[("timeout",None)])

    def test_single_page_cache(self):
        result=self.run_task(4,4)
        self.assertEqual([k for k,v in result],["cache","page","done"])
        self.assertEqual(result[0][1],sample(4))
        self.assertEqual(result[1][1].number,4)

    def test_failure_recovery_and_modified_source(self):
        def broken(path,first,last,stop):
            if first<=4<=last:
                raise pdf.ReadFailure("缺少 4")
            return "".join(sample(n) for n in range(first,last+1))
        result=self.run_task(1,10,broken)
        self.assertEqual([v for k,v in result if k=="bad"],[(4,"缺少 4")])
        self.assertEqual([v.number for k,v in result if k=="page"],[1,2,3,5,6,7,8,9,10])
        self.assertEqual(result[-1][0],"done")
        self.src.write_bytes(b"changed")
        self.assertIn("更改",self.run_task(1,3)[0][1])

    def test_partial_with_valid_content(self):
        def extract(path,first,last,stop):
            raise pdf.ReadFailure("内容异常",sample(first))
        result=self.run_task(1,1,extract)
        self.assertEqual([k for k,v in result],["partial","page","done"])
        self.assertEqual(len(result[1][1].hits),2)
        def missing(path,first,last,stop):
            raise pdf.ReadFailure("内容异常",record(1,first,"###PAGE###"))
        result=self.run_task(1,1,missing)
        self.assertEqual([k for k,v in result],["bad","done"])

    def test_cancel_shutdown_and_byte_limit(self):
        tool=self.folder/"pdftotext"
        def install(body):
            tool.write_text("#!/usr/bin/python3\n"+body)
            tool.chmod(0o700)
        with patch.object(pdf,"env",return_value={"PATH":str(self.folder)}):
            install("import time\ntime.sleep(10)")
            stop=Event()
            stop.set()
            before=time.monotonic()
            with self.assertRaises(InterruptedError):
                pdf.extract(self.src,1,1,stop)
            self.assertLess(time.monotonic()-before,3)
            stop.clear()
            with self.assertRaisesRegex(pdf.ReadFailure,"超时"):
                pdf.extract(self.src,1,1,stop,timeout=.12)
            install("print('x'*10000)")
            with patch.object(pdf,"MAX_BYTES",512), self.assertRaisesRegex(pdf.ReadFailure,"过多"):
                pdf.extract(self.src,1,1,stop)
            install("raise SystemExit(2)")
            with self.assertRaisesRegex(pdf.ReadFailure,"失败"):
                pdf.extract(self.src,1,1,stop)


if __name__=="__main__":
    unittest.main()

