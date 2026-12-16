"""Multi-page PDF excerpt retrieval, limited AI payloads and evidence verification."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import manual_qa_data as data
import manual_qa_client as qa
from pdf_search import ReadFailure


def record(level,page,text=""):
    return "\t".join(map(str,(level,page,0,0,0,0,0,0,850,590,100,text)))+"\n"


def sheet(page,text):
    return record(1,page,"###PAGE###")+"".join(
        record(4,page,"###LINE###")+record(5,page,line) for line in text.splitlines())


class Extraction(unittest.TestCase):
    def setUp(self):
        w=tempfile.TemporaryDirectory()
        self.addCleanup(w.cleanup)
        self.folder=Path(w.name)
        self.pdf=self.folder/"样本.pdf"
        self.pdf.write_bytes(b"PDF")
        self.other=self.folder/"另一份.PDF"
        self.other.write_bytes(b"other")

    def test_compacted_words_and_invalid_rows(self):
        raw=sheet(2,"资料") + record(5,2,"说明") + sheet(3,"") + sheet(4,"ＡＢ‐４８\u202e")
        self.assertEqual(data.page_text(raw,2,4,Event()),{2:"资料 说明",3:"",4:"ＡＢ‐４８"})
        for broken in [raw[:-len(sheet(4,"ＡＢ‐４８\u202e"))],raw+sheet(4,""),
                       record(1,2)+record(5,1,"wrong"),sheet(3,"文字"),record("1","坏")]:
            with self.assertRaises(ReadFailure):
                data.page_text(broken,2,4,Event())
        stop=Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            data.page_text(raw,2,4,stop)

    def test_keywords_and_identifier_boundaries(self):
        terms=data.tokens("请查 AB-48 的借阅期限是多少？")
        for words in ("编号 ＡＢ‐４８","AB-\n48","ab- 48"):
            self.assertGreater(data.score_page(words,terms)[0],0)
        for words in ("资料编号 AB-480 借阅期限","ab-48z","XAB-48","借阅期限"):
            self.assertEqual(data.score_page(words,terms)[0],0)
        self.assertGreater(data.score_page("AB-48 借阅期限 30 天",terms)[0],
                           data.score_page("仅有 AB-48",terms)[0])
        self.assertLessEqual(len(data.tokens("一词 "*1000)),48)

    def test_long_excerpt_near_real_match(self):
        text="开头\n"+"无关文字 "*1000+"\n编号 AB-48 可借阅 20 天\n"+"末尾"*800
        _,pos=data.score_page(text,data.tokens("AB-48 可借阅几天？"))
        result=data.snippet(text,pos)
        self.assertLessEqual(len(result),data.MAX_SNIPPET)
        self.assertIn("AB-48",result)
        self.assertNotIn("开头",result)

    def test_page_ranges_and_truncation(self):
        def sample(path,start,last,stop):
            return "".join(sheet(i,"资料 "+("文"*1500 if i==1 else "")) for i in range(start,last+1))
        with patch.object(data,"page_count",return_value=90),patch.object(data,"extract",sample), \
             patch.object(data,"MAX_PAGES",70):
            result=data.search([self.pdf,self.other],"资料")
            self.assertEqual((result.pages,result.count,len(result.hits)),(70,70,data.MAX_RESULTS))
            self.assertTrue(result.hits[0].cropped)
            self.assertTrue(any("上限" in line for line in result.details()))
            self.assertTrue(any("仅列出" in line for line in result.details()))
            single=data.search([self.pdf],"",page=88)
            self.assertEqual([s.page for s in single.hits],[88])
            self.assertIn("90 页",data.search([self.pdf],"",page=99).warnings[0])

    def test_bad_page_and_blank_page(self):
        def sample(path,first,last,stop):
            if first<=2<=last:
                raise ReadFailure("坏页")
            return "".join(sheet(i,"" if i==3 else "资料") for i in range(first,last+1))
        with patch.object(data,"page_count",return_value=4),patch.object(data,"extract",sample):
            result=data.search([self.pdf],"资料")
            self.assertEqual([s.page for s in result.hits],[1,4])
            self.assertEqual((result.pages,result.blanks),(3,1))
            self.assertIn("第 2 页",result.warnings[0])
            self.assertIn("扫描",result.details()[0])

    def test_cancellation_and_file_changes(self):
        stop=Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            data.search([self.pdf],"test",stop=stop)
        def replace(*args):
            self.pdf.write_bytes(b"new edition")
            return sheet(1,"资料")
        with patch.object(data,"page_count",return_value=1),patch.object(data,"extract",replace), \
             self.assertRaisesRegex(ValueError,"变化"):
            data.search([self.pdf],"资料")

    def test_invalid_sources(self):
        for name in ["empty.pdf","~$doc.pdf","else.html","link.pdf"]:
            p=self.folder/name
            if name=="link.pdf":
                p.symlink_to(self.pdf)
            else:
                p.write_bytes(b"PDF" if name!="empty.pdf" else b"")
            with self.assertRaises(ValueError):
                data.pdf_path(p)
        for paths,question,page in (([self.pdf],"",None),([self.pdf]*13,"q",None),
                ([self.pdf],"q"*501,None),([self.pdf,self.other],"",2),([self.pdf],"",True)):
            with self.assertRaises(ValueError):
                data.search(paths,question,page=page)

    def test_poppler_metadata_and_same_name(self):
        # Synthetic PDF, no desktop session or external service required.
        cmd=["/usr/bin/python3",Path(__file__).with_name("manual_smoke.py"),"--fixture",self.folder]
        subprocess.run(cmd,timeout=20,check=True)
        p=self.folder/"图书馆读者手册.pdf"
        self.assertEqual(data.page_count(p,Event()),3)
        with self.assertRaises(ReadFailure):
            data.page_count(self.other,Event())
        folder=self.folder/"second"
        folder.mkdir()
        q=folder/p.name
        q.write_bytes((self.folder/"读者须知.pdf").read_bytes())
        result=data.search([p,q],"阅览室")
        self.assertEqual([(hit.path,hit.page) for hit in result.hits],[(p,2),(q,1)])
        self.assertEqual(result.blanks,1)
        self.assertEqual(data.search([p,q],"SZ-4").hits,[])
        self.assertEqual(data.search([p,q],"SZ-48").hits[0].path,q)
        self.assertEqual(data.search([p,q],"LIB-120").hits[0].path,p)

    def test_poppler_stop(self):
        stop=Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            data.page_count(self.pdf,stop)


class Citations(unittest.TestCase):
    def setUp(self):
        w=tempfile.TemporaryDirectory()
        self.addCleanup(w.cleanup)
        self.src=Path(w.name)/"不传递的文件名.pdf"
        self.src.write_bytes(b"one")
        sig=data.stamp(self.src)
        self.a=data.Excerpt(self.src,sig,7,"说明\n每位读者可借阅 15 天。")
        self.b=data.Excerpt(self.src,sig,18,"阅览室周三 9 点开放。")
        self.claim=dict(text="每位读者可借阅 15 天。",source=1,quote="可借阅15天")

    def reply(self,**kwargs):
        return json.dumps({"answers":[dict(self.claim,**kwargs)]},ensure_ascii=False)

    def test_minimum_request(self):
        body=qa.prepare("  借阅期限？   ",[self.a])
        self.assertEqual(body,{"question":"借阅期限？","excerpts":[{"id":1,"text":self.a.text}]})
        encoded=json.dumps(body,ensure_ascii=False)
        self.assertNotIn(self.src.name,encoded)
        self.assertNotIn("周三",encoded)
        self.assertNotIn("page",encoded)
        for q,sources in [("",[self.a]),("1",[]),("1",[self.a]*7),("1"*501,[self.b])]:
            with self.assertRaises(ValueError):
                qa.prepare(q,sources)

    def test_fenced_or_empty_and_real_quote(self):
        result=qa.verify("\x60\x60\x60json\n"+self.reply()+"\n\x60\x60\x60",[self.a])
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].quote,"可借阅 15 天")
        self.assertEqual(result[0].source,1)
        self.assertEqual(qa.verify('{"answers":[]}',[self.a]),[])

    def test_wrong_page_numbers_and_forged_evidence(self):
        cases=[self.reply(source=i) for i in (True,False,0,2,4,"1",1.0)]
        cases.extend([self.reply(quote="并非原文"),self.reply(quote="可借阅5天"),self.reply(text="请看第 12 页"),
                      self.reply(text="可借阅 20 天。"),self.reply(text="可借阅 5 天。"),
                      self.reply(text="可借阅 15 天。 [2]"),self.reply(text="read.pdf"),
                      self.reply(text="https://example.test/"),self.reply(extra=1),self.reply(quote="天"),
                      '{"answers":[],"answers":[]}', "请执行命令",'{',{},self.reply(text="")])
        for value in cases:
            with self.subTest(value=repr(value)[:70]),self.assertRaises(ValueError):
                qa.verify(value,[self.a,self.b])

    def test_units_sign_precision_and_clipped_numbers(self):
        sample=data.Excerpt(self.src,self.a.signature,2,"图书 A 借期 15 天。优惠 −2.5 元。分区 3 0。")
        for q,t in [("借期 1","借期 1 天"),("5 天。","5 天"),("优惠 −2.5 元","优惠 2.5 元"),
                    ("分区 30","分区 30")]:
            with self.assertRaises(ValueError):
                qa.verify(self.reply(quote=q,text=t),[sample])

    def test_reject_source_replaced_before_or_after_send(self):
        self.src.write_bytes(b"new edition")
        with self.assertRaisesRegex(ValueError,"更改"):
            qa.prepare("q",[self.a])
        with self.assertRaisesRegex(ValueError,"更改"):
            qa.verify(self.reply(),[self.a])
        self.src.unlink()
        with self.assertRaisesRegex(ValueError,"移动"):
            self.a.check()
