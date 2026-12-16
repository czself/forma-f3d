"""本地 PDF 文字查找。按批读取 Poppler 的坐标数据，保留有限数量的命中。"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import os
from queue import SimpleQueue
import selectors
import subprocess
from threading import Event
import time

from paper import env, stamp

PAGE_MATCHES = 500
ALL_MATCHES = 2000
PAGES_PER_BATCH = 16
MAX_BYTES = 12 * 1024 * 1024
MAX_SECONDS = 16
SEARCH_SECONDS = 90


@dataclass
class Page:
    number: int
    width: float
    height: float
    text: bool
    hits: list
    truncated: bool = False

    def marks(self, size, selected=None):
        """Poppler 给出媒体框大小和旋转后的文字坐标，缩放基准使用当前预览。"""
        iw, ih = size
        w, h = self.width, self.height
        if min(iw, ih, w, h) <= 0:
            raise ValueError("此页没有可用的文字位置。")
        actual=iw/ih
        if abs(w/h/actual-1)>abs(h/w/actual-1):
            w, h = h, w
        if abs(w/h/(iw/ih) - 1) > .02:
            raise ValueError("页面比例有变化，暂时无法定位。")
        results = []
        active=None
        for i,(label, (x, y, right, bottom)) in enumerate(self.hits):
            box = (max(0,x)*iw/w, max(0,y)*ih/h, min(w,right)*iw/w, min(h,bottom)*ih/h)
            if box[2] <= box[0] or box[3] <= box[1]:
                if selected==i:
                    raise ValueError("此处文字在预览范围之外，无法定位。")
                continue
            if i==selected:
                active=len(results)
            results.append((label, box))
        if selected is not None:
            if active is None:
                raise ValueError("未找到对应文字的位置。")
            return results,active
        return results


def normalize(text):
    return "".join(text.casefold().split())


def _match_line(page, words, needle, limit):
    if page is None or not words or page.truncated:
        return
    fragments = [normalize(t) for t, _ in words]
    combined = "".join(fragments)
    start = combined.find(needle)
    if start < 0:
        return
    label = " ".join(t for t, _ in words)[:250]
    # 按词定位，避免为长行的每个字符创建坐标副本。
    first = offset = 0
    while start >= 0:
        if len(page.hits) >= limit:
            page.truncated = True
            return
        while first < len(words) and offset + len(fragments[first]) <= start:
            offset += len(fragments[first])
            first += 1
        last, end = first, offset
        while last < len(words) and end < start + len(needle):
            end += len(fragments[last])
            last += 1
        group = words[first:last]
        if group:
            rect = tuple(f(box[i] for _, box in group) for i, f in enumerate((min,min,max,max)))
            page.hits.append((label,rect))
        start = combined.find(needle,start + len(needle))


def pages_in(data, query, stop=None, limit=PAGE_MATCHES):
    """同一行内忽略空白及大小写，可跨词命中，不跨页拼接内容。"""
    needle = normalize(query)
    if not needle:
        return []
    pages, words = [], []
    current = None
    for index, raw in enumerate(data.splitlines()):
        if stop and index % 128 == 0 and stop.is_set():
            raise InterruptedError
        fields = raw.split("\t", 11)
        if len(fields)!=12 or fields[0] not in ("1","4","5"):
            continue
        if fields[0] in ("1","4"):
            _match_line(current,words,needle,limit)
            words.clear()
            if fields[0]=="4":
                continue
        try:
            x,y,w,h = map(float,fields[6:10])
            number = int(fields[1])
        except ValueError:
            if fields[0]=="1":
                current=None
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h, x+w, y+h)) or min(w,h)<=0:
            if fields[0]=="1":
                current = None
            continue
        if fields[0]=="1":
            current = Page(number,w,h,False,[])
            pages.append(current)
        elif current and not current.truncated and fields[11].strip():
            if number!=current.number:
                raise ValueError("无法确定文字所在的页码。")
            words.append((fields[11], (x,y,x+w,y+h)))
            current.text = True
    _match_line(current,words,needle,limit)
    return pages


def text_matches(data, size, query):
    pages = pages_in(data,query)
    return pages[0].marks(size) if pages else []


class ReadFailure(Exception):
    def __init__(self,reason,partial=None):
        super().__init__(reason)
        self.partial=partial


def extract(source, first, last, stop, timeout=MAX_SECONDS):
    """限制总字节和读取时间。取消时终止子进程，不在主线程等待。"""
    cmd = ["pdftotext", "-f", str(first), "-l", str(last), "-tsv", source, "-"]
    settings = env()
    settings["LC_ALL"] = "C.UTF-8"
    deadline = time.monotonic()+timeout
    with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,env=settings) as process:
        try:
            data = bytearray()
            diagnostics=bytearray()
            with selectors.DefaultSelector() as poller:
                poller.register(process.stdout, selectors.EVENT_READ)
                poller.register(process.stderr, selectors.EVENT_READ)
                while poller.get_map() and not stop.is_set():
                    if time.monotonic()>=deadline:
                        raise ReadFailure("提取超时")
                    for key,_ in poller.select(.075):
                        block = os.read(key.fd,65536)
                        if not block:
                            poller.unregister(key.fileobj)
                        elif key.fileobj is process.stdout:
                            data.extend(block)
                            if len(data)>MAX_BYTES:
                                raise ReadFailure("文字过多")
                        elif len(diagnostics)<65536:
                            diagnostics.extend(block)
            while process.poll() is None and not stop.is_set():
                if time.monotonic()>=deadline:
                    raise ReadFailure("提取超时")
                stop.wait(.01)
            if stop.is_set():
                raise InterruptedError
            if process.returncode:
                raise ReadFailure("文字提取失败")
            text=data.decode("utf-8",errors="replace")
            # Poppler 遇到损坏的绘图指令仍可能返回 0。仅报告页码，不泄露内部路径。
            if b"Syntax Error" in diagnostics or b"Internal Error" in diagnostics:
                raise ReadFailure("页面内容异常",text)
            return text
        finally:
            if process.poll() is None:
                process.kill()


class Search:
    """后台任务通过结果队列通知 Tk，不持有窗口或画布。"""
    def __init__(self, source, signature, query, first, last):
        self.source = source
        self.signature = signature
        self.query = query
        self.first, self.last = first, last
        self.output = SimpleQueue()
        self.stop = Event()

    def start(self, pool: ThreadPoolExecutor):
        pool.submit(self.run)

    def check(self):
        if self.stop.is_set():
            raise InterruptedError
        if stamp(self.source)!=self.signature:
            raise ValueError("文件已更改，请重新打开。")

    def run(self):
        """单页失败时仍可搜索其他页。较大批次超出上限则二分重试。"""
        try:
            count = 0
            deadline = time.monotonic()+SEARCH_SECONDS
            retries = deque()
            first = self.first
            while retries or first<=self.last:
                self.check()
                if time.monotonic()>=deadline:
                    self.output.put(("timeout",None))
                    return
                if retries:
                    lo,hi = retries.popleft()
                else:
                    lo,hi = first,min(first+PAGES_PER_BATCH-1,self.last)
                    first = hi+1
                raw=None
                try:
                    raw = extract(self.source,lo,hi,self.stop)
                    try:
                        pages = pages_in(raw,self.query,self.stop)
                    except ValueError as err:
                        raise ReadFailure(str(err)) from err
                    if [p.number for p in pages] != list(range(lo,hi+1)):
                        raise ReadFailure("缺少页码或页面大小")
                except ReadFailure as exc:
                    if lo==hi:
                        if exc.partial:
                            try:
                                pages=pages_in(exc.partial,self.query,self.stop)
                            except ValueError:
                                pages=[]
                            if len(pages)==1 and pages[0].number==lo and pages[0].text:
                                self.output.put(("partial",lo))
                            else:
                                self.output.put(("bad",(lo,str(exc))))
                                continue
                        else:
                            self.output.put(("bad",(lo,str(exc))))
                            continue
                    else:
                        middle = (lo+hi)//2
                        retries.appendleft((middle+1,hi))
                        retries.appendleft((lo,middle))
                        continue
                self.check()
                if self.first==self.last and raw is not None:
                    self.output.put(("cache",raw))
                for page in pages:
                    if count+len(page.hits)>ALL_MATCHES:
                        page.hits=page.hits[:ALL_MATCHES-count]
                        page.truncated=True
                    count += len(page.hits)
                    self.output.put(("page",page))
                    if count>=ALL_MATCHES:
                        self.output.put(("limit",page.number==self.last and not page.truncated))
                        return
            self.check()
            self.output.put(("done",None))
        except InterruptedError:
            pass
        except FileNotFoundError:
            self.output.put(("error","请检查 PDF 是否存在及 pdftotext 是否已安装。"))
        except (OSError,ValueError) as err:
            self.output.put(("error",str(err)))
        except Exception:
            self.output.put(("error","无法读取 PDF 的文字层，请重新打开。"))

