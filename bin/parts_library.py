"""元件清单和本地资料版本。只保存用户录入的字段及链接，不移动或改写原文件。"""
from __future__ import annotations

import csv
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import time
import uuid

from references import DRAWINGS, PICTURES

FILES=PICTURES | DRAWINGS | {".csv",".tsv",".step",".stp",".igs",".iges",".brep",".stl",".3mf",".glb",
                            ".obj",".ply",".sldprt",".sldasm",".slddrw",".ffmark",".ff3d",".ffsheet",".ffasm",".fpart"}
KINDS=("数据手册","原理图","接线图","尺寸图","记录","其他")
COLUMNS=("项目","名称","型号","数量","备注")
TEMPLATE=(COLUMNS,("温室示例","温度记录器","TEMP-DEMO",1,"练习数据，导入前可删除本行"),
          ("温室示例","环境显示屏","LCD-DEMO",2,"显示温度与湿度"))
FIELDS=("group","name","model","qty","note")
LIMITS=dict(group=60,name=100,model=120,note=600)
CAPACITY=2000
MAX_DOCS=24
MAX_BYTES=16*1024*1024
MAX_HASH=260*1024*1024
BAD="本机清单格式或权限有误，已保留原记录。请检查本机数据目录。"
STALE="这条记录已在其他窗口修改，请先刷新清单。"


def private_dir():
    base=Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")
    if not base.is_absolute():
        base=Path.home()/".local/state"
    return base/"forma-f3d"/"library"


def ensure_folder(folder):
    # The parent may be a user-owned link to the writable data volume.
    if folder.parent.is_symlink():
        p=folder.parent.stat()
        if not stat.S_ISDIR(p.st_mode) or p.st_uid!=os.getuid() or p.st_mode&0o022:
            raise ValueError(BAD)
    if folder.is_symlink():
        raise ValueError(BAD)
    if folder.exists():
        st=folder.stat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
            raise ValueError(BAD)


def read_private(name,default):
    folder=private_dir()
    ensure_folder(folder)
    try:
        fd=os.open(folder/name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
    except FileNotFoundError:
        return default
    with os.fdopen(fd,"rb") as src:
        st=os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077
                or st.st_nlink!=1 or st.st_size>MAX_BYTES):
            raise ValueError(BAD)
        raw=src.read(MAX_BYTES+1)
    try:
        if len(raw)<=MAX_BYTES:
            return json.loads(raw.decode("utf-8"))
    except (ValueError,RecursionError):
        pass
    raise ValueError(BAD)


def update_private(name,edit):
    folder=private_dir()
    ensure_folder(folder)
    folder.mkdir(parents=True,mode=0o700,exist_ok=True)
    ensure_folder(folder)
    fd=os.open(folder,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("另一个窗口正在保存，请稍后再试。") from None
        updated=edit()
        raw=json.dumps(updated,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
        if len(raw)>MAX_BYTES:
            raise ValueError("清单过大，请减少记录或资料链接。")
        with tempfile.TemporaryDirectory(prefix=".save-",dir=folder) as tmp:
            path=Path(tmp)/"record"
            with path.open("xb") as out:
                os.fchmod(out.fileno(),0o600)
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            path.replace(folder/name)
        return updated
    finally:
        os.close(fd)


def simple_mode():
    try:
        value=read_private("display.json",{})
        return value.get("simple") is not False
    except (ValueError,OSError,AttributeError):
        return True


def save_mode(simple):
    def edit():
        prior=read_private("display.json",{})
        if not isinstance(prior,dict):
            raise ValueError(BAD)
        return {**prior,"simple":bool(simple)}
    update_private("display.json",edit)


def file_path(value,*,attachment=False):
    if isinstance(value,Path):
        value=str(value)
    if (not isinstance(value,str) or len(value)>4096 or not value.isprintable()
            or not Path(value).is_absolute() or ".." in Path(value).parts
            or Path(value).name.startswith("~$") or not Path(value).suffix):
        raise ValueError("请选择本机的普通文件。")
    path=Path(value)
    if attachment and path.suffix.lower() not in FILES:
        raise ValueError("仅能关联 PDF、图片、受支持的图纸、模型、工程或 CSV / TSV 记录。")
    return path


def file_info(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size<1:
        raise ValueError("文件为空、不是普通文件或是链接，请重新选择。")
    return st


def fingerprint(path,stop=None):
    """Explicit checks hash bytes from one stable file, never parse its contents."""
    path=file_path(path,attachment=True)
    st=file_info(path)
    if st.st_size>MAX_HASH:
        raise ValueError("单份资料最多 260 MiB。")
    h=hashlib.sha256()
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),"rb") as src:
        before=os.fstat(src.fileno())
        if (not stat.S_ISREG(before.st_mode) or not os.path.samestat(before,st)
                or (before.st_size,before.st_ctime_ns)!=(st.st_size,st.st_ctime_ns)):
            raise ValueError("读取期间文件被替换。")
        size=0
        while True:
            if stop is not None and stop.is_set():
                raise InterruptedError("已取消读取。")
            chunk=src.read(1024*1024)
            if not chunk:
                break
            size+=len(chunk)
            if size>MAX_HASH:
                raise ValueError("资料过大。")
            h.update(chunk)
        after=path.lstat()
        if (not os.path.samestat(before,after) or size!=before.st_size or before.st_size!=after.st_size
                or before.st_mtime_ns!=after.st_mtime_ns or before.st_ctime_ns!=after.st_ctime_ns):
            raise ValueError("读取期间资料发生了变化，请重试。")
    return dict(size=size,mtime=before.st_mtime_ns,digest=h.hexdigest())


def link(path,kind="数据手册",page=1,stop=None):
    path=file_path(path,attachment=True)
    return check_link(dict(path=str(path),kind=kind,page=page,**fingerprint(path,stop)))


def check_link(item):
    if (not isinstance(item,dict) or set(item)!={"path","kind","page","size","mtime","digest"}
            or not isinstance(item["path"],str) or item["kind"] not in KINDS
            or type(item["page"]) is not int or not 1<=item["page"]<=999999
            or type(item["size"]) is not int or not 0<item["size"]<=MAX_HASH
            or type(item["mtime"]) is not int or not isinstance(item["digest"],str)
            or len(item["digest"])!=64 or any(c not in "0123456789abcdef" for c in item["digest"])):
        raise ValueError("请确认资料类型和页码。")
    path=file_path(item["path"],attachment=True)
    if path.suffix.lower()!=".pdf" and item["page"]!=1:
        raise ValueError("只有 PDF 可以指定页码。")
    return item


def status(item,deep=False,stop=None):
    path=Path(item["path"])
    try:
        st=file_info(path)
        if deep:
            facts=fingerprint(path,stop)
            return "内容一致" if facts["digest"]==item["digest"] else "已变化"
        if st.st_size!=item["size"]:
            return "已变化"
        return "待核对" if st.st_mtime_ns!=item["mtime"] else "未见变化"
    except FileNotFoundError:
        return "找不到"
    except InterruptedError:
        raise
    except (ValueError,OSError):
        return "不可读"


def source_for(path,key="",label=""):
    if not path:
        return None
    path=file_path(path)
    st=file_info(path)
    return dict(path=str(path),key=key,label=label,size=st.st_size,mtime=st.st_mtime_ns,
                stamp=[st.st_dev,st.st_ino,st.st_ctime_ns])


def same_source(a,b):
    return bool(a and b and a["path"]==b["path"] and a["key"]==b["key"])


def fields(group,name,model,qty,note):
    if isinstance(qty,str):
        q=qty.strip()
        if not q.isdecimal() or len(q)>6:
            raise ValueError("数量请填写 1 到 999999 的整数。")
        qty=int(q)
    if type(qty) is not int or not 1<=qty<=999999:
        raise ValueError("数量请填写 1 到 999999 的整数。")
    value=dict(group=group,name=name,model=model,qty=qty,note=note)
    for key,limit in LIMITS.items():
        text=value[key]
        if not isinstance(text,str) or not all(c.isprintable() or (c=="\n" and key=="note") for c in text):
            raise ValueError("有无法显示的字符，请检查输入。")
        if len(text.strip())>limit:
            raise ValueError(f"{COLUMNS[FIELDS.index(key)]}最多 {limit} 字。")
        value[key]=text.strip()
    if not value["name"]:
        raise ValueError("请填写元件名称。")
    return value


def checked(row):
    if not isinstance(row,dict) or set(row)!=set(FIELDS)|{"id","rev","source","links"}:
        raise ValueError(BAD)
    ident=row["id"]
    if (type(ident) is not str or len(ident)!=32 or any(c not in "0123456789abcdef" for c in ident)
            or type(row["rev"]) is not int or row["rev"]<1):
        raise ValueError(BAD)
    normalized=fields(*(row[k] for k in FIELDS))
    if any(row[k]!=v for k,v in normalized.items()):
        raise ValueError(BAD)
    src=row["source"]
    if src is not None:
        if (not isinstance(src,dict) or set(src)-{"stamp"}!={"path","key","label","size","mtime"}
                or ("stamp" in src and (not isinstance(src["stamp"],list) or len(src["stamp"])!=3
                    or any(type(n) is not int for n in src["stamp"])))
                or type(src["size"]) is not int or src["size"]<1 or type(src["mtime"]) is not int
                or not isinstance(src["path"],str) or any(not isinstance(src[k],str) or len(src[k])>1000
                   or (src[k] and not src[k].isprintable()) for k in ("key","label"))):
            raise ValueError(BAD)
        file_path(src["path"])
    docs=row["links"]
    if not isinstance(docs,list) or len(docs)>MAX_DOCS:
        raise ValueError(f"每条记录最多关联 {MAX_DOCS} 份资料。")
    unique=set()
    for item in docs:
        check_link(item)
        key=item["path"],item["page"]
        if key in unique:
            raise ValueError("这份资料的同一页已经在清单里。")
        unique.add(key)
    return row


def records():
    data=read_private("items.json",dict(schema=1,items=[]))
    try:
        if (not isinstance(data,dict) or type(data.get("schema")) is not int or data["schema"]!=1
                or not isinstance(data["items"],list)
                or len(data["items"])>CAPACITY):
            raise ValueError(BAD)
        rows={checked(r)["id"]:r for r in data["items"]}
        if len(rows)==len(data["items"]):
            return rows
    except (KeyError,TypeError,ValueError,RecursionError,OverflowError):
        pass
    raise ValueError(BAD)


def commit(changes):
    """One optimistic transaction, preventing undo of another window's edits."""
    def edit():
        items=records()
        for ident,revision,values in changes:
            prior=items.get(ident)
            if (prior["rev"] if prior else None)!=revision:
                raise ValueError(STALE)
            if values is None:
                if ident not in items:
                    raise ValueError(STALE)
                del items[ident]
                continue
            row=dict(values,id=ident,rev=max(time.time_ns(),(revision or 0)+1))
            source=row.get("source")
            if source and source["key"] and any(k!=ident and same_source(source,v["source"]) for k,v in items.items()):
                raise ValueError("这件零件已有记录，请在原记录里补充资料。")
            items[ident]=checked(row)
        if len(items)>CAPACITY:
            raise ValueError(f"本机最多登记 {CAPACITY} 条记录。")
        return dict(schema=1,items=list(items.values()))
    return update_private("items.json",edit)["items"]


def new_id():
    return uuid.uuid4().hex


def filtered(rows,query="",group="",source=None):
    words=query.casefold().split()
    for r in rows:
        if group and r["group"]!=group:
            continue
        if source and (not r["source"] or r["source"]["path"]!=source["path"]):
            continue
        if words:
            src=r["source"] or {}
            text=" ".join([r["name"],r["model"],r["note"],r["group"],src.get("label",""),
                           Path(src.get("path","")).name,*[Path(x["path"]).name for x in r["links"]]]).casefold()
            if any(q not in text for q in words):
                continue
        yield r


def csv_rows(rows):
    yield [*COLUMNS,"来源文件","选中项","资料数","资料文件"]
    for r in rows:
        src=r["source"] or {}
        docs=" / ".join(Path(v["path"]).name+(f" 第{v['page']}页" if v["page"]>1 else "") for v in r["links"])
        yield [*[r[k] for k in FIELDS],Path(src.get("path","")).name,src.get("label",""),len(r["links"]),docs]


def import_csv(path):
    """Manual inventory import. Never open file paths embedded in a spreadsheet."""
    path=file_path(path)
    st=file_info(path)
    if path.suffix.lower()!=".csv" or st.st_size>2*1024*1024:
        raise ValueError("请选不超过 2 MiB 的 CSV 清单。")
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("请选择普通文件。")
        raw=stream.read(2*1024*1024+1)
    if len(raw)>2*1024*1024:
        raise ValueError("清单过大。")
    try:
        text=raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text=raw.decode("gb18030")
    rows=csv.reader(io.StringIO(text,newline=""),strict=True)
    header=[name.strip() for name in next(rows,[])]
    if len(set(header))!=len(header) or not {"名称","数量"}<=set(header):
        raise ValueError("表头至少需要“名称”和“数量”。可选“项目”“型号”“备注”，列名不能重复。")
    output=[]
    for i,cells in enumerate(rows,2):
        if not cells or not any(v.strip() for v in cells):
            continue
        if len(cells)!=len(header):
            raise ValueError(f"第 {i} 行的列数与表头不一致。")
        data=dict(zip(header,cells))
        try:
            val=fields(*(data.get(c,"").replace("\r\n","\n") for c in COLUMNS))
        except ValueError as e:
            raise ValueError(f"第 {i} 行，{e}") from e
        output.append(dict(val,source=None,links=[]))
        if len(output)>CAPACITY:
            raise ValueError(f"本次最多导入 {CAPACITY} 条。")
    if not output:
        raise ValueError("清单里没有元件。")
    return output
