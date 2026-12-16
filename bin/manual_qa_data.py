"""只在本机读取 PDF 文字层。检索结果按页分开，摘录可逐条核对。"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import heapq
import os
from pathlib import Path
import re
import selectors
import subprocess
from threading import Event
import time
import unicodedata

from paper import stamp
from pdf_search import PAGES_PER_BATCH, ReadFailure, SEARCH_SECONDS, extract


MAX_FILES = 12
MAX_FILE_BYTES = 200*1024*1024
MAX_PAGES = 2500
MAX_RESULTS = 60
MAX_SNIPPET = 1100
MAX_QUESTION = 500
MAX_CHOICES = 6
MAX_PAGE_CHARS = 120_000
# 缩短文档空白、删除文字方向控制符。保留原文大小写、符号、标点及行边界。
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
WORDS = re.compile(r"[a-z0-9]+(?:[-_./][a-z0-9]+)*|[\u3400-\u9fff]+")
FILLER = re.compile(r"请问|请查|请帮我|查询|告诉我|多少|几点|几个|多长|多大|哪些|什么|怎么|如何|能否|是否|介绍一下|是什么|是多少|[的和是有了在吗呢为]")
HYPHENS = str.maketrans({"‐":"-","‑":"-","–":"-","−":"-"})
STOP = {"a","an","the","this","that","is","are","of","what","how","to","do","in","for","on"}


def plain(text):
    return " ".join(CONTROL.sub(" ",text).split())


def pdf_path(value):
    p=Path(value).expanduser().absolute()
    if (p.suffix.lower()!=".pdf" or p.name.startswith("~$") or p.is_symlink() or not p.is_file()
            or not p.name.isprintable()):
        raise ValueError("请选择本机可读取的 PDF 文件。")
    if not 0<p.stat().st_size<=MAX_FILE_BYTES:
        raise ValueError("不支持空文件或超过 200 MiB 的 PDF。")
    return p


@dataclass(frozen=True)
class Excerpt:
    path: Path
    signature: tuple
    page: int
    text: str
    cropped: bool = False

    def check(self):
        try:
            if stamp(pdf_path(self.path))==self.signature:
                return
        except (OSError,ValueError):
            pass
        raise ValueError("PDF 已移动或内容已更改，请重新查找。")


@dataclass
class Results:
    hits: list[Excerpt] = field(default_factory=list)
    count: int = 0
    pages: int = 0
    blanks: int = 0
    warnings: list[str] = field(default_factory=list)
    dropped: int = 0

    def warn(self,message):
        if len(self.warnings)<12:
            self.warnings.append(message)
        else:
            self.dropped+=1

    def details(self):
        lines=[]
        if self.blanks:
            lines.append(f"{self.blanks} 页没有可读文字层，可能是扫描件或空白页。")
        if self.count>len(self.hits):
            lines.append(f"仅列出最相关的 {MAX_RESULTS} 页。请缩小范围或换更具体的关键词。")
        if any(e.cropped for e in self.hits):
            lines.append("长页已截取匹配位置附近的文字。请打开原页查看完整内容。")
        lines.extend(self.warnings)
        if self.dropped:
            lines.append(f"还有 {self.dropped} 项读取提示，请缩小范围后再查。")
        return lines


def tokens(question):
    """中文短语和双字词，英文及型号保留整词。"""
    q=unicodedata.normalize("NFKC",question).casefold().translate(HYPHENS)
    keys={}
    for term in WORDS.findall(q):
        if term in STOP:
            continue
        if "\u3400"<=term[0]<="\u9fff":
            words=[w for w in FILLER.split(term) if w]
            if term not in words and len(term)<=18 and words:
                keys[term]=max(keys.get(term,0),4)
            for word in words:
                if len(word)==1 and len(q)>1:
                    continue
                keys[word]=max(keys.get(word,0),min(len(word)*3,20))
                if len(word)>2:
                    for i in range(len(word)-1):
                        keys.setdefault(word[i:i+2],2)
        else:
            keys[term]=18 if any(c.isdigit() for c in term) else 8
    if len(keys)>1:
        keys={key:v for key,v in keys.items() if len(key)>1 or any(c.isdigit() for c in key)}
    if not keys and plain(q):
        keys["".join(q.split())]=4
    return sorted(keys.items(),key=lambda x:-x[1])[:48]


def score_page(text,terms):
    """按最相关的行定位，避免文档中另一区域的内容被误当作依据。"""
    if not terms:
        return 1,0
    best=-1
    center=0
    total=0
    # 压紧空白便于匹配跨行文字。包含数字的型号按整词保留边界，防止 SZ-4 命中 SZ-48。
    raw=unicodedata.normalize("NFKC",text).casefold()
    raw=raw.translate(HYPHENS)
    compact="".join(raw.split())
    hits=[]
    anchors=[]
    exact={word for word,weight in terms if weight==18 and word.isascii() and any(i.isdigit() for i in word)}
    for word,weight in terms:
        if word in exact:
            pattern=r"(?<![a-z0-9])"+r"\s*".join(re.escape(c) for c in word)+r"(?![a-z0-9])"
            match=re.search(pattern,raw)
            if not match:
                continue
            pos=len("".join(raw[:match.start()].split()))
            anchors.append(pos)
        else:
            pos=compact.find(word)
        if pos>=0:
            hits.append((word,weight,pos))
            total+=weight
    if not hits or (exact and not anchors):
        return 0,0
    # 让具体型号优先留在截取范围内，长文中多次出现的关键词靠近彼此时更相关。
    for pos in anchors or [h[2] for h in hits]:
        nearby=0
        for word,weight,_ in hits:
            if compact.find(word,max(0,pos-220),pos+220+len(word))>=0:
                nearby+=weight
        if nearby>best:
            center=pos
            best=nearby
    # 从去空白后的索引映射回最初提取的 PDF 字符串。
    if len(text)>MAX_SNIPPET:
        index=0
        for pos,c in enumerate(text):
            if not c.isspace():
                if index>=center:
                    center=pos
                    break
                index+=len(unicodedata.normalize("NFKC",c).casefold())
    return best*3+total,center


def snippet(text,center):
    if len(text)<=MAX_SNIPPET:
        return text
    start=max(0,min(len(text)-MAX_SNIPPET, center-MAX_SNIPPET//3))
    end=start+MAX_SNIPPET
    if start:
        stop=text.find("\n",start,start+100)
        if stop>=0:
            start=stop+1
    if end<len(text):
        stop=text.rfind("\n",end-100,end)
        if stop>=0:
            end=stop
    return text[start:end].strip()


def page_text(tsv,first,last,stop):
    """按 Poppler 的物理页编号分组。遇到不一致时禁止猜页码。"""
    pages={}
    current=None
    line=[]
    for idx,row in enumerate(tsv.splitlines()):
        if idx%128==0 and stop.is_set():
            raise InterruptedError
        fields=row.split("\t",11)
        if len(fields)!=12 or fields[0] not in ("1","4","5"):
            continue
        try:
            number=int(fields[1])
        except ValueError:
            raise ReadFailure("页码异常") from None
        if fields[0]=="1":
            if number!=first+len(pages) or number>last:
                raise ReadFailure("页码不连续")
            current=number
            pages[number]=[]
            line=[]
        elif current is None or current!=number:
            raise ReadFailure("页码与文字不对应")
        elif fields[0]=="4":
            line=[]
        else:
            word=plain(fields[11])
            if word:
                if not line:
                    pages[number].append(line)
                line.append(word)
    if len(pages)!=last-first+1:
        raise ReadFailure("页面不完整")
    return {num:"\n".join(" ".join(row) for row in lines) for num,lines in pages.items()}


def page_count(path,stop):
    """仅提取 pdfinfo 的页数，限制输出量和执行时间。"""
    cmd=["pdfinfo",path]
    env={"PATH":os.environ.get("PATH",os.defpath),"LC_ALL":"C.UTF-8"}
    with subprocess.Popen(cmd,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        deadline=time.monotonic()+7
        try:
            data=bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout,selectors.EVENT_READ)
                while time.monotonic()<deadline:
                    if stop.is_set():
                        raise InterruptedError
                    if not selector.select(.08):
                        continue
                    block=os.read(child.stdout.fileno(),65536)
                    if not block:
                        break
                    data.extend(block)
                    if len(data)>1024*1024:
                        raise ReadFailure("PDF 元数据过大")
                else:
                    raise ReadFailure("页数读取超时")
            try:
                code=child.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                raise ReadFailure("页数读取超时") from None
            # pdfinfo 在标题等元数据之后才输出页数，防止多行标题伪造该字段。
            matches=re.findall(rb"^Pages:\s*(\d{1,9})\s*$",data,re.M)
            if code or len(matches)!=1 or int(matches[0])<1:
                raise ReadFailure("无法确定页数，请检查加密或损坏情况")
            return int(matches[0])
        finally:
            if child.poll() is None:
                child.kill()


def search(paths,question,*,stop=None,page=None,progress=None):
    """无需网络。只保留限定数量的文字摘录，无持久化索引。"""
    stop=stop or Event()
    if not 1<=len(paths)<=MAX_FILES:
        raise ValueError(f"请选择 1 至 {MAX_FILES} 份 PDF。")
    if page is not None and (len(paths)!=1 or type(page) is not int or page<1):
        raise ValueError("指定页码时请选择一份 PDF，并填写正整数。")
    question=question.strip()
    if (not question and page is None) or len(question)>MAX_QUESTION:
        raise ValueError(f"请输入 1 至 {MAX_QUESTION} 字的问题或关键词。")
    terms=tokens(question)
    results=Results()
    top=[]
    cutoff=time.monotonic()+SEARCH_SECONDS
    remaining=MAX_PAGES
    for order,path in enumerate(paths):
        if stop.is_set():
            raise InterruptedError
        if not remaining or time.monotonic()>=cutoff:
            results.warn("已到本次检索上限，部分页面未查。请减少文件数或指定页码。")
            break
        try:
            path=pdf_path(path)
            version=stamp(path)
            total=page_count(path,stop)
        except InterruptedError:
            raise
        except (OSError,ReadFailure,ValueError) as exc:
            results.warn(f"{Path(path).name}    "+(str(exc) if isinstance(exc,(ReadFailure,ValueError)) else "无法读取 PDF，请检查文件和 Poppler。"))
            continue
        if page and page>total:
            results.warn(f"{path.name} 只有 {total} 页。")
            continue
        start=page or 1
        end=page or min(total,remaining)
        if not page and total>remaining:
            results.warn(f"{path.name} 仅检索前 {end} 页，指定页码可单独查看其他页。")
        remaining-=end-start+1
        ranges=deque((i,min(i+PAGES_PER_BATCH-1,end)) for i in range(start,end+1,PAGES_PER_BATCH))
        while ranges:
            if stop.is_set():
                raise InterruptedError
            if stamp(path)!=version:
                raise ValueError("查找期间 PDF 发生变化，请重新查找。")
            if time.monotonic()>=cutoff:
                results.warn("已到时间上限，部分页面未查。请减少文件数或指定页码。")
                break
            lo,hi=ranges.popleft()
            if progress:
                progress(order+1,len(paths),lo,hi)
            try:
                raw=extract(path,lo,hi,stop)
                pages=page_text(raw,lo,hi,stop)
            except (ReadFailure,OSError) as exc:
                if isinstance(exc,InterruptedError):
                    raise
                if isinstance(exc,ReadFailure) and lo!=hi:
                    mid=(lo+hi)//2
                    ranges.appendleft((mid+1,hi))
                    ranges.appendleft((lo,mid))
                    continue
                if isinstance(exc,OSError):
                    raise ValueError("无法启动 pdftotext，请检查 Poppler 安装。") from None
                results.warn(f"{path.name} 第 {lo} 页读取异常，已跳过。")
                continue
            for number,body in pages.items():
                if stop.is_set():
                    raise InterruptedError
                results.pages+=1
                if not body:
                    results.blanks+=1
                    continue
                if len(body)>MAX_PAGE_CHARS:
                    body=body[:MAX_PAGE_CHARS]
                    results.warn(f"{path.name} 第 {number} 页文字过多，后半段未检索。")
                score,center=score_page(body,terms)
                if score==0 and page is None:
                    continue
                excerpt=Excerpt(path,version,number,snippet(body,center),len(body)>MAX_SNIPPET)
                results.count+=1
                item=(score,-order,-number,excerpt)
                if len(top)<MAX_RESULTS:
                    heapq.heappush(top,item)
                else:
                    heapq.heappushpop(top,item)
        if stamp(path)!=version:
            raise ValueError("查找期间 PDF 发生变化，请重新查找。")
    if stop.is_set():
        raise InterruptedError
    results.hits=[entry[-1] for entry in sorted(top,reverse=True)]
    if page is None and top and max(top)[0]>=24:
        # 忽略只匹配一个弱双字词且明显不相关的页面。
        results.hits=[row[-1] for row in sorted(top,reverse=True) if row[0]>8]
        if results.count<=MAX_RESULTS:
            results.count=len(results.hits)
    return results
