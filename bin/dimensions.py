"""Shared measurement history and private per-document snapshots."""

import csv
import io
import json
import math
import os
from pathlib import Path
import stat
import tempfile

from view_state import attributes, digest, directory, locked, numeric, safe_folder

LIMIT=32
MAX_BYTES=256*1024
BAD="标注记录无效，原记录未改动。"
STALE="原文件已变化。请重新打开后再测量。"
KINDS={"center":"圆心","vertex":"顶点","plane":"平面","cylinder":"圆柱面","surface":"曲面",
       "snap":"吸附点","pixel":"图上点"}


def approximate(n):
    return f"{n:.3g}" if 0<abs(n)<.005 else f"{n:.2f}"


def compare_points(first,second):
    a,b=first["point"],second["point"]
    delta=[y-x for x,y in zip(a,b)]
    result={"delta":delta,"distance":math.dist(a,b)}
    if first.get("kind")==second.get("kind")=="center":
        def direction(axis):
            if isinstance(axis,str):
                return [int(name==axis) for name in "XYZ"]
            return axis
        n,m=map(direction,(first["axis"],second["axis"]))
        if abs(math.fsum(x*y for x,y in zip(n,m)))>1-1e-7:
            axial=abs(math.fsum(x*y for x,y in zip(n,delta)))
            result.update(pitch=math.sqrt(max(0,result["distance"]**2-axial**2)),axial=axial)
    if "normal" in first and "normal" in second:
        normal=first["normal"]
        other=second["normal"]
        norm=math.hypot(*normal)
        cos=abs(math.fsum(x*y for x,y in zip(normal,other)))/(norm*math.hypot(*other))
        if cos>1-1e-10:
            result["separation"]=abs(math.fsum(x*y for x,y in zip(normal,delta)))/norm
        else:
            result["angle"]=math.degrees(math.acos(min(1,cos)))
    return result


def check_point(item,size=None):
    if not isinstance(item,dict) or not isinstance(item.get("point"),(list,tuple)):
        raise ValueError(BAD)
    point=item["point"]
    kind=item.get("kind")
    if size:
        if (set(item)!={"kind","point"} or kind not in ("snap","pixel") or len(point)!=2
                or any(not numeric(x,0,maximum) for x,maximum in zip(point,size))):
            raise ValueError(BAD)
        return
    if (kind not in ("center","vertex","plane","cylinder","surface") or len(point)!=3
            or any(not numeric(x,-1e12,1e12) for x in point)
            or set(item)-{"kind","point","face","axis","area","diameter","plane","normal"}):
        raise ValueError(BAD)
    for key in ("area","diameter","plane"):
        if key in item and not numeric(item[key],-1e12 if key=="plane" else 0,1e24):
            raise ValueError(BAD)
    if "normal" in item or kind=="plane":
        n=item.get("normal")
        if (kind!="plane" or not isinstance(n,list) or len(n)!=3
                or any(not numeric(x,-1,1) for x in n) or abs(math.hypot(*n)-1)>1e-4):
            raise ValueError(BAD)
    if "face" in item or "plane" in item:
        if (kind!="plane" or item.get("face") not in ("+X","-X","+Y","-Y","+Z","-Z")
                or "plane" not in item):
            raise ValueError(BAD)
        axis="XYZ".index(item["face"][1])
        if abs(point[axis]-item["plane"])>1e-5:
            raise ValueError(BAD)
    if "axis" in item or kind in ("center","cylinder"):
        axis=item.get("axis")
        if kind=="center" and item.get("diameter",0)>0:
            if axis in ("X","Y","Z") or (isinstance(axis,list) and len(axis)==3 and
                    all(numeric(x,-1,1) for x in axis) and abs(math.hypot(*axis)-1)<1e-6):
                return
        if (kind!="cylinder" or not isinstance(axis,list) or len(axis)!=3
                or any(not numeric(x,-1,1) for x in axis)):
            raise ValueError(BAD)


def check_pair(pair,size):
    if not isinstance(pair,(tuple,list)) or len(pair)!=2:
        raise ValueError(BAD)
    for item in pair:
        check_point(item,size)
    if math.dist(*(item["point"] for item in pair))<(.01 if size else 1e-8):
        raise ValueError("两点重合，请换一个 B 点。")


class History:
    """A pair is one undo step. An unpaired click is never saved or exported."""
    def __init__(self,size=None,default=None):
        self.size=size
        self.mesh=False
        self.default=default if numeric(default,1e-12,1e10) else None
        self.rows=[]
        self.calibration=None
        self.draft=None
        self.active=None
        self.past=[]
        self.future=[]

    @property
    def points(self):
        if self.draft:
            return [self.draft]
        return self.rows[self.active] if self.active is not None else []

    @property
    def scale(self):
        if self.calibration:
            pair,actual=self.calibration
            return actual/math.dist(*(p["point"] for p in pair))
        return self.default

    def snapshot(self):
        return self.rows[:],self.active,self.calibration

    def checkpoint(self):
        self.past.append(self.snapshot())
        self.past=self.past[-64:]
        self.future.clear()

    def pick(self,item):
        check_point(item,self.size)
        if len(self.rows)>=LIMIT:
            raise ValueError(f"最多保留 {LIMIT} 条，请先删除或清空。")
        if self.draft is None:
            self.draft=item
            self.active=None
            return
        pair=[self.draft,item]
        check_pair(pair,self.size)
        self.checkpoint()
        self.rows.append(pair)
        self.select(len(self.rows)-1)

    def select(self,index=None):
        if index is not None and not 0<=index<len(self.rows):
            raise ValueError("请先选中一条标注。")
        self.draft=None
        self.active=index

    def change(self,action):
        if action=="undo" and self.draft:
            self.select(len(self.rows)-1 if self.rows else None)
            return
        if action in ("undo","redo"):
            current,other=(self.past,self.future) if action=="undo" else (self.future,self.past)
            if not current:
                return
            other.append(self.snapshot())
            self.rows,self.active,self.calibration=current.pop()
            self.draft=None
            if self.active is None and self.rows:
                self.active=len(self.rows)-1
        elif action=="delete":
            if self.active is None:
                return
            self.checkpoint()
            self.rows.pop(self.active)
            self.select(min(self.active,len(self.rows)-1) if self.rows else None)
        elif action=="clear":
            if self.rows:
                self.checkpoint()
            self.rows.clear()
            self.select()
        elif action=="reset":
            if self.calibration:
                self.checkpoint()
                self.calibration=None

    def calibrate(self,actual):
        if (not self.size or self.active is None or not numeric(actual,1e-8,1e8)
                or math.dist(*(p["point"] for p in self.points))<2):
            raise ValueError("请填正数，并选择至少相隔两个像素的端点。")
        self.checkpoint()
        self.calibration=[self.rows.pop(self.active),actual]
        self.select()

    def data(self):
        return {"rows":self.rows,"calibration":self.calibration}

    def restore(self,data):
        if (not isinstance(data,dict) or set(data)!={"rows","calibration"}
                or not isinstance(data["rows"],list) or len(data["rows"])>LIMIT):
            raise ValueError(BAD)
        for pair in data["rows"]:
            check_pair(pair,self.size)
        cal=data["calibration"]
        if cal is not None:
            if not self.size or not isinstance(cal,list) or len(cal)!=2 or not numeric(cal[1],1e-8,1e8):
                raise ValueError(BAD)
            check_pair(cal[0],self.size)
            if math.dist(*(p["point"] for p in cal[0]))<2:
                raise ValueError(BAD)
        self.rows=data["rows"]
        self.calibration=cal
        self.past.clear()
        self.future.clear()
        self.select(len(self.rows)-1 if self.rows else None)

    def result(self,pair):
        values=compare_points(*pair)
        if self.size:
            k=self.scale or 1.
            x,y=values["delta"]
            values.update(distance=values["distance"]*k,delta=[x*k,-y*k],direction=math.degrees(math.atan2(-y,x)))
        return values

    def caption(self,pair):
        values=self.result(pair)
        if self.mesh:
            if "pitch" in values and values["axial"]>.001:
                return f"~ {approximate(values['distance'])} mm (3D)"
            return f"~ {approximate(values['distance'])} mm"
        if self.size:
            if not self.scale:
                return f"{values['distance']:.6g} px"
            if self.calibration or not all(p["kind"]=="snap" for p in pair):
                return f"≈ {approximate(values['distance'])} mm"
        return f"{values['distance']:.6g} mm"

    def csv(self):
        table=io.StringIO(newline="")
        writer=csv.writer(table)
        axes="XY" if self.size else "XYZ"
        header=["编号","A 类型","B 类型","两点距离","距离单位",*["Δ"+k for k in axes]]
        if self.size:
            header+=["方向角(°)","测量依据","毫米/像素","A X(px)","A Y(px)","B X(px)","B Y(px)"]
        else:
            header+=["平行面间距(mm)","平面夹角(°)","A 直径(mm)","B 直径(mm)"]+[
                label+" "+k+"(mm)" for label in "AB" for k in axes]
        if self.mesh:
            header.extend(["平行轴中心距(mm)","轴向高差(mm)","测量依据"])
            header=[name.replace("平行面间距","平行三角面间距").replace("平面夹角","三角面夹角") for name in header]
        writer.writerow(header)
        for n,pair in enumerate(self.rows,1):
            result=self.result(pair)
            def label(p):
                if self.mesh:
                    return {"plane":"三角面","surface":"网格点"}.get(p["kind"],KINDS[p["kind"]])
                return KINDS[p["kind"]]
            row=[n,*[label(p) for p in pair],result["distance"],
                 "px" if self.size and not self.scale else "mm",*result["delta"]]
            if self.size:
                basis=("校准估算" if self.calibration else "像素" if not self.scale else
                       "DXF 吸附" if all(p["kind"]=="snap" for p in pair) else "DXF 估算")
                row+=[result["direction"],basis,self.scale or ""]
            else:
                row+=[result.get("separation",""),result.get("angle",""),*[p.get("diameter","") for p in pair]]
            writer.writerow([*row,*[v for p in pair for v in p["point"]],*([result.get("pitch",""),result.get("axial",""),"三维显示网格近似值"] if self.mesh else [])])
        return table.getvalue()

class Store:
    """An explicit snapshot, keyed by file, page, and layer selection. Never stored next to CAD."""
    def __init__(self,source,context=None):
        self.source=Path(source).resolve(strict=True)
        self.stamp=attributes(self.source)
        self.version=digest(self.stamp)
        name=digest([str(self.source),context])
        self.file=directory().parent/"dimensions"/(name+".json")
        self.previous=None

    def current(self):
        try:
            if attributes(self.source)==self.stamp:
                return
        except OSError:
            pass
        raise ValueError(STALE)

    def read(self):
        safe_folder(self.file.parent)
        try:
            if self.file.is_symlink():
                raise ValueError(BAD)
            fd=os.open(self.file,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_size>MAX_BYTES or st.st_nlink!=1
                    or st.st_uid!=os.getuid() or st.st_mode&0o077):
                raise ValueError(BAD)
            try:
                raw=f.read(MAX_BYTES+1)
                if len(raw)>MAX_BYTES:
                    raise ValueError
                data=json.loads(raw)
                if (not isinstance(data,dict) or set(data)!={"schema","version","state"}
                        or data["schema"]!="dim-1" or not isinstance(data["version"],str)):
                    raise ValueError
                return data
            except (ValueError,RecursionError,OverflowError):
                raise ValueError(BAD) from None

    def load(self,history):
        self.current()
        data=self.read()
        if data is None:
            self.previous=None
            return False
        try:
            trial=History(history.size,history.default)
            trial.restore(data["state"])
            self.previous=digest(data)
        except (TypeError,ValueError,RecursionError,OverflowError):
            raise ValueError(BAD) from None
        if data["version"]!=self.version:
            raise ValueError("文件已更新，旧标注未加载。请重新测量后再记住。")
        history.restore(data["state"])
        return True

    def save(self,history):
        self.current()
        payload={"schema":"dim-1","version":self.version,"state":history.data()}
        History(history.size,history.default).restore(payload["state"])
        version=digest(payload)
        raw=json.dumps(payload,allow_nan=False).encode()
        if len(raw)>MAX_BYTES:
            raise ValueError("标注数量过多，请先删去部分记录。")
        with locked(self.file.parent):
            self.current()
            previous=self.read()
            if (digest(previous) if previous is not None else None)!=self.previous:
                raise ValueError("其他窗口已更新这份标注。请导出本次测量，再重新打开。")
            if not history.rows and not history.calibration:
                self.file.unlink(missing_ok=True)
                self.previous=None
                return
            with tempfile.TemporaryDirectory(dir=self.file.parent,prefix=".dim-") as d:
                path=Path(d)/"record.json"
                with path.open("xb") as f:
                    os.fchmod(f.fileno(),0o600)
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                self.current()
                path.replace(self.file)
                self.previous=version

