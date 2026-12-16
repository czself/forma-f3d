"""保存用户明确命名的三维视图。记录仅含显示参数和文件版本摘要。"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time

MAX_VIEWS=16
MAX_IDS=100_000
MAX_BYTES=20*1024*1024
BAD="命名视图数据无效，已保留原记录。"
STALE="文件或装配结构已变化。请重新打开原文件并另存视图。"


def digest(value):
    body=json.dumps(value,ensure_ascii=True,allow_nan=False,separators=(",",":"),sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def name_of(value):
    if not isinstance(value,str) or not value.strip() or len(value.strip())>40 or not value.isprintable():
        raise ValueError("请输入 1 至 40 个可显示字符作为视图名称。")
    return value.strip()


def numeric(x,minimum,maximum):
    return type(x) in (float,int) and minimum<=x<=maximum


def check_camera(cam):
    if (not isinstance(cam,dict) or set(cam)!={"eye","target","up","parallel","scale","angle"}
            or type(cam["parallel"]) is not bool or not numeric(cam["scale"],1e-14,1e15)
            or not numeric(cam["angle"],.01,179.99)):
        raise ValueError(BAD)
    for key in ("eye","target","up"):
        v=cam[key]
        if not isinstance(v,list) or len(v)!=3 or not all(numeric(n,-1e15,1e15) for n in v):
            raise ValueError(BAD)
    axis=[a-b for a,b in zip(cam["eye"],cam["target"])]
    up=cam["up"]
    if (math.hypot(*axis)<1e-14 or not .99<math.hypot(*up)<1.01 or
            abs(sum(a*b for a,b in zip(axis,up)))>=.99999999*math.hypot(*axis)*math.hypot(*up)):
        raise ValueError(BAD)


def check_state(state):
    keys={"camera","visible","selected","amount","edge","ghost","axis","ratio","reverse"}
    if (not isinstance(state,dict) or set(state)!=keys or not state["visible"]
            or not numeric(state["amount"],0,1) or not numeric(state["ratio"],0,1)
            or state["axis"] not in (None,"X","Y","Z") or state["axis"] and state["amount"]
            or any(type(state[k]) is not bool for k in ("reverse","edge","ghost"))):
        raise ValueError(BAD)
    for key in ("visible","selected"):
        ids=state[key]
        if (not isinstance(ids,list) or len(ids)>MAX_IDS or
                any(type(i) is not int or not 0<=i<=MAX_IDS for i in ids)
                or len(set(ids))!=len(ids)):
            raise ValueError(BAD)
    check_camera(state["camera"])


def attributes(path):
    value=path.stat()
    if not stat.S_ISREG(value.st_mode):
        raise ValueError("请先将模型保存为本机文件。")
    deps=""
    if path.suffix.lower()==".sldasm":
        from sw_sources import stamp
        deps=stamp(path)
        if not deps:
            raise ValueError("装配引用不可读，请重新打开原文件。")
    return value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns,deps


def directory():
    root=Path(os.getenv("XDG_STATE_HOME") or Path.home()/".local/state")
    if not root.is_absolute():
        root=Path.home()/".local/state"
    return root/"forma-f3d"/"views"


def safe_folder(folder):
    # The app state directory may be redirected to a larger user volume.
    if folder.parent.is_symlink():
        parent=folder.parent.stat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.getuid() or parent.st_mode & 0o022:
            raise ValueError("应用状态目录的权限不适合保存视图。")
    if folder.is_symlink():
        raise ValueError("视图目录不可用，请检查本机数据目录。")
    if folder.exists():
        st=folder.stat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077:
            raise ValueError("视图目录仅允许当前用户访问。")


@contextmanager
def locked(folder):
    safe_folder(folder)
    folder.mkdir(parents=True,mode=0o700,exist_ok=True)
    safe_folder(folder)
    fd=os.open(folder,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("其他窗口正在保存视图，请稍后再试。") from None
        yield
    finally:
        os.close(fd)


class ViewStore:
    def __init__(self,source,mode,geometry,visible_ids,selection_ids=None):
        self.source=Path(source).resolve(strict=True)
        self.ids=set(visible_ids)
        self.selection_ids=self.ids if selection_ids is None else set(selection_ids)
        key=digest([mode,str(self.source)])
        self.file=directory()/(key+".json")
        self.stamp=attributes(self.source)
        self.version=digest([mode,self.stamp,geometry])

    def current(self):
        if attributes(self.source)!=self.stamp:
            raise ValueError(STALE)

    def validate(self,state):
        check_state(state)
        if not self.ids.issuperset(state["visible"]) or not self.selection_ids.issuperset(state["selected"]):
            raise ValueError(BAD)

    def read(self):
        safe_folder(self.file.parent)
        try:
            if self.file.is_symlink():
                raise ValueError(BAD)
            fd=os.open(self.file,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        except FileNotFoundError:
            return {}
        try:
            with os.fdopen(fd,"rb") as stream:
                st=os.fstat(stream.fileno())
                if (not stat.S_ISREG(st.st_mode) or st.st_size>MAX_BYTES or st.st_uid!=os.getuid()
                        or st.st_nlink!=1 or st.st_mode & 0o077):
                    raise ValueError
                raw=stream.read(MAX_BYTES+1)
                if len(raw)>MAX_BYTES:
                    raise ValueError
                data=json.loads(raw.decode("utf-8"))
            if not isinstance(data,dict) or data.get("schema")!="views-1":
                raise ValueError
            rows=data["rows"]
            if not isinstance(rows,dict) or len(rows)>MAX_VIEWS:
                raise ValueError
            for name,row in rows.items():
                if (name_of(name)!=name or not isinstance(row,dict) or set(row)!={"version","time","state"}
                        or not isinstance(row["version"],str) or len(row["version"])!=64
                        or type(row["time"]) is not int or not 0<row["time"]<10**20):
                    raise ValueError
                if row["version"]==self.version:
                    self.validate(row["state"])
                else:
                    check_state(row["state"])
            return rows
        except (ValueError,KeyError,RecursionError,OverflowError,TypeError):
            raise ValueError(BAD) from None

    def get(self,name,previous):
        self.current()
        row=self.read().get(name)
        if not row or row["time"]!=previous:
            raise ValueError("视图已由其他窗口修改，请刷新。")
        if row["version"]!=self.version:
            raise ValueError(STALE)
        return row["state"]

    def save(self,name,state,previous=None):
        name=name_of(name)
        self.validate(state)
        self.current()
        with locked(self.file.parent):
            rows=self.read()
            if rows.get(name,{}).get("time")!=previous:
                raise ValueError("同名视图已变更，请刷新或换个名字。")
            if name not in rows and len(rows)>=MAX_VIEWS:
                raise ValueError(f"每个模型最多保存 {MAX_VIEWS} 个视图，请先删除一个。")
            rows[name]=dict(time=time.time_ns(),version=self.version,state=state)
            self.current()
            self._write(rows)
        return rows

    def rename(self,name,replacement,previous):
        replacement=name_of(replacement)
        with locked(self.file.parent):
            rows=self.read()
            if name not in rows or rows[name]["time"]!=previous:
                raise ValueError("视图已由其他窗口修改，请刷新。")
            if name==replacement:
                return rows
            if replacement in rows:
                raise ValueError("已有同名视图，请换个名字。")
            rows[replacement]=dict(rows.pop(name),time=time.time_ns())
            self._write(rows)
        return rows

    def delete(self,name,previous):
        with locked(self.file.parent):
            rows=self.read()
            if name not in rows or rows[name]["time"]!=previous:
                raise ValueError("视图已由其他窗口修改，请刷新。")
            del rows[name]
            if rows:
                self._write(rows)
            else:
                self.file.unlink()
        return rows

    def _write(self,rows):
        data=json.dumps({"schema":"views-1","rows":rows},ensure_ascii=False,
                        allow_nan=False,separators=(",",":")).encode()
        if len(data)>MAX_BYTES:
            raise ValueError("保存的视图数据过大，请先删除其他视图。")
        with tempfile.TemporaryDirectory(dir=self.file.parent,prefix=".view-") as d:
            temp=Path(d)/"data"
            with temp.open("xb") as stream:
                os.fchmod(stream.fileno(),0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(self.file)
