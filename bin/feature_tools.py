"""Six-axis planar feature placement and local preview dialog."""

import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk
from feature_profiles import transform_profile
from feature_elements import ELEMENTS

AXES={"X":"yz","Y":"xz","Z":"xy"}


def seed_feature(hit):
    face=hit.get("face","")
    if hit.get("kind")!="plane" or face not in ("+X","-X","+Y","-Y","+Z","-Z"):
        raise ValueError("请在实体上选取平行于 XY、YZ 或 XZ 的平面。")
    point=hit["point"]
    if len(point)!=3 or not all(math.isfinite(p) for p in point):
        raise ValueError("位置超出范围。")
    values={key:round(point["xyz".index(key)],4) for key in AXES[face[1]]}
    values.update(face=face,plane=hit["plane"],type="hole",diameter=6,depth=0)
    return values


def copies(op,kind,count,u,v,angle=0,rows=1):
    """In-plane coordinates follow increasing world axes on either side of a solid."""
    if type(count) is not int or not 2<=count<=64 or not all(math.isfinite(t) and abs(t)<=1e6 for t in (u,v,angle)):
        raise ValueError("总数需为 2 到 64 的整数，参数须为有效数字。")
    if (type(rows) is not int or rows<1 or count*rows>64 or
            (kind!="grid" and rows!=1) or (kind=="grid" and (rows<2 or u==0 or v==0))):
        raise ValueError("矩形阵列要求行、列各不少于 2，间距非零，总数最多 64 个。")
    if op.get("type") in ELEMENTS:
        raise ValueError("点选特征可在同一项中选多处。")
    x,y=AXES[op.get("face","+Z")[1]]
    a,b=op[x],op[y]
    result=[]
    for i in range(1,count*rows):
        item=op.copy()
        if kind=="linear":
            m,n=a+i*u,b+i*v
        elif kind=="grid":
            m,n=a+(i%count)*u,b+(i//count)*v
        elif kind=="circular":
            t=i*angle
            c,s=math.cos(math.radians(t)),math.sin(math.radians(t))
            m=u+c*(a-u)-s*(b-v)
            n=v+s*(a-u)+c*(b-v)
            transform_profile(item, rotation=t)
            if item["type"]=="slot":
                item["angle"]=(op.get("angle",0)+t)%180
        elif kind in ("mirror-u","mirror-v") and count==2:
            m,n=(2*u-a,b) if kind=="mirror-u" else (a,2*v-b)
            transform_profile(item, mirror=kind)
            if item["type"]=="slot":
                item["angle"]=(-op.get("angle",0))%180
        else:
            raise ValueError("请选择有效的复制方式。")
        if abs(m)>1e6 or abs(n)>1e6:
            raise ValueError("复制后的位置超出范围。")
        if any(math.dist((m,n),(old[x],old[y]))<1e-5 for old in (op,*result)):
            raise ValueError("新位置与已有位置重合，请修改间距、圆心或总数。")
        item.update({x:round(m,6),y:round(n,6)})
        result.append(item)
    return result


def repeat(dialog):
    i=dialog.selected()
    if i is None or len(dialog.operations)>=64:
        dialog.hint.set("请先选要复制的特征，每版最多 64 个。")
        return
    op=dialog.operations[i]
    if op["type"] in ELEMENTS:
        dialog.hint.set("双击该特征，可继续点选边或面。")
        return
    if op["type"] in ("shell","chamfer","fillet"):
        dialog.hint.set("抽壳和外缘处理作用于整个端面，无需阵列。")
        return
    x,y=AXES[op.get("face","+Z")[1]].upper()
    names={"直线阵列":"linear","圆周阵列":"circular",f"关于 {x} 坐标镜像":"mirror-u",f"关于 {y} 坐标镜像":"mirror-v","矩形阵列":"grid"}
    form=tk.Toplevel(dialog)
    form.title("阵列和镜像")
    form.transient(dialog)
    form.grab_set()
    box=ttk.Frame(form,padding=16)
    box.pack(fill="both",expand=True)
    mode=tk.StringVar(form,"直线阵列")
    choices=ttk.Combobox(box,state="readonly",values=tuple(names),textvariable=mode,width=24)
    choices.pack(fill="x",pady=(0,10))
    fields=ttk.Frame(box)
    fields.pack(fill="x")
    fields.columnconfigure(1,weight=1)
    form.entries={}
    text=tk.StringVar(form)
    ttk.Label(box,textvariable=text,foreground="#526783",wraplength=round(278*dialog.app.scale_ui)).pack(anchor="w",pady=10)
    def refresh(*_):
        kind=names[mode.get()]
        for child in fields.winfo_children():
            child.destroy()
        form.entries.clear()
        specs={
            "linear":[("count","总数（含原件）",3),("u",x+" 间距",20),("v",y+" 间距",0)],
            "circular":[("count","总数（含原件）",4),("u","中心 "+x,0),("v","中心 "+y,0),("angle","每步角度 °","")],
            "grid":[("count",x+" 列数（含原件）",2),("rows",y+" 行数",2),
                    ("u",x+" 列间距",20),("v",y+" 行间距",20)],
            "mirror-u":[("u","镜像线 "+x,0)],
            "mirror-v":[("v","镜像线 "+y,0)]
        }[kind]
        for r,(key,title,default) in enumerate(specs):
            ttk.Label(fields,text=title).grid(row=r,column=0,pady=4,sticky="w")
            e=ttk.Entry(fields,width=14)
            e.grid(row=r,column=1,sticky="ew",padx=(8,0),pady=4)
            e.insert(0,default)
            form.entries[key]=e
        text.set({"circular":"角度留空时整圈均分。槽和轮廓随圆周转向，普通矩形不旋转。",
                  "grid":"选中项位于第一行第一列。间距可填负值。每处均可单独编辑。"
                 }.get(kind,"复制位置在原平面，单位 mm。每项均可单独修改。"))
    def close():
        form.destroy()
        dialog.grab_set()
    def apply(preview=False):
        try:
            raw={k:e.get().strip() for k,e in form.entries.items()}
            n=int(raw.get("count",2))
            rows=int(raw.get("rows",1))
            if n<2 or rows<1 or len(dialog.operations)+n*rows-1>64:
                raise ValueError("本次总数须大于 1，特征总量不能超过 64。")
            add=copies(op,names[mode.get()],n,float(raw.get("u",0)),float(raw.get("v",0)),
                       float(raw.get("angle") or 360/n),rows)
        except (ValueError,OverflowError) as exc:
            text.set(str(exc) if str(exc) and not str(exc)[0].isascii() else "请输入有效数字，总数需为整数。")
            return
        if preview:
            items=dialog.operations[:i+1]+add+dialog.operations[i+1:]
            form.check=Preview(dialog,parent=form,operations=items,index=i)
            return form.check
        dialog.before_change()
        dialog.operations[i+1:i+1]=add
        dialog.refresh(i+1)
        dialog.hint.set(f"已新增 {len(add)} 处。点“预览”可检查实际几何。")
        close()
    choices.bind("<<ComboboxSelected>>",refresh)
    refresh()
    row=ttk.Frame(box)
    row.pack(fill="x")
    ttk.Button(row,text="取消",command=close).pack(side="left")
    form.apply=ttk.Button(row,text="应用",command=apply,style="Primary.TButton")
    form.apply.pack(side="right")
    form.preview=ttk.Button(row,text="三维预览",command=lambda:apply(True),width=-4)
    form.preview.pack(side="right",padx=4)
    form.choice=choices
    form.mode=mode
    form.protocol("WM_DELETE_WINDOW",close)
    form.bind("<Escape>",lambda _:close())
    form.bind("<Return>",lambda _:apply())
    return form


class Preview(tk.Toplevel):
    def __init__(self,dialog,*,parent=None,operations=None,index=None):
        super().__init__(parent or dialog)
        self.dialog=dialog
        self.operations=operations if operations is not None else dialog.operations
        self.index=dialog.selected() if index is None else index
        self.title("本机预览")
        self.transient(parent or dialog)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.bind("<Destroy>",self.disposed)
        self.proc=self.timer=self.work=self.log=None
        self.status=tk.StringVar(self)
        box=ttk.Frame(self,padding=12)
        box.pack(fill="both",expand=True)
        panel=ttk.Frame(box)
        panel.pack(fill="x",pady=(0,9))
        ttk.Label(panel,text="重建预览",style="Heading.TLabel").pack(side="left")
        ttk.Button(panel,text="返回修改",command=self.close).pack(side="right")
        self.direction=ttk.Button(panel,text="正对特征",command=self.swap)
        self.direction.pack(side="right",padx=6)
        s=dialog.app.scale_ui
        size=min(round(660*s),self.winfo_screenwidth()-90,int((self.winfo_screenheight()-235*s)*1.57))
        self.size=max(260,size)
        area=tk.Frame(box,bg="#ebf2fa",width=self.size,height=round(self.size/1.57))
        area.pack(fill="both",expand=True)
        self.preview=tk.Label(area,bg="#ebf2fa",fg="#435c78",text="正在本机计算和渲染…",bd=0)
        self.preview.place(relx=.5,rely=.5,anchor="center")
        ttk.Label(box,textvariable=self.status,foreground="#184785",wraplength=size).pack(anchor="w",pady=(8,0))
        self.axis="iso"
        self.start()

    def swap(self):
        idx=self.index
        if idx is None:
            return
        op=self.operations[idx]
        if op["type"] in ELEMENTS and "face" not in op:
            face="+Z"
            if op.get("faces"):
                normal=op["faces"][0][11:14]
                i=max(range(3),key=lambda axis:abs(normal[axis]))
                if abs(normal[i])>.999:
                    face=("+" if normal[i]>0 else "-")+"XYZ"[i]
        else:
            face=op.get("face","+Z")
        self.axis=face if self.axis=="iso" else "iso"
        self.direction.configure(text="轴测" if self.axis!="iso" else "正对特征")
        self.start()

    def start(self):
        self.stop()
        d=self.dialog
        self.direction.state(["disabled"])
        self.preview.configure(image="",text="正在本机计算和渲染…")
        self.status.set("正在用临时文件预览。不会保存版本。")
        self.work=tempfile.TemporaryDirectory(prefix="forma-feature-")
        self.log=tempfile.TemporaryFile()
        self.image=None
        try:
            env=os.environ.copy()
            for key in ("OPENAI_API_KEY","FORMA_AI_COMMAND"):
                env.pop(key,None)
            config={"operations":self.operations,"direction":self.axis,"stock":json.loads(d.stock.dumps()) if d.stock else None}
            with tempfile.TemporaryFile() as spec:
                spec.write(json.dumps(config,allow_nan=False).encode())
                spec.seek(0)
                self.proc=subprocess.Popen([sys.executable,Path(__file__).with_name("feature_preview.py"),d.base,self.work.name],
                  stdin=spec,stdout=self.log,stderr=subprocess.STDOUT,env=env,start_new_session=True)
            self.deadline=time.monotonic()+65
            self.timer=self.after(90,self.poll)
        except (ValueError,OSError):
            self.finish("启动预览失败，请检查临时空间。")

    def poll(self):
        self.timer=None
        if self.proc.poll() is None:
            if time.monotonic()>self.deadline:
                self.finish("生成预览超时，可减少特征后重试。")
            else:
                self.timer=self.after(80,self.poll)
            return
        self.log.seek(0)
        raw=self.log.read(2048).decode(errors="replace").strip()
        if self.proc.returncode:
            self.finish(raw[:220] or "几何计算中断，预览未生成。")
            return
        try:
            result=json.loads(raw)
            with Image.open(Path(self.work.name)/"preview.png") as img:
                img.thumbnail((self.size,round(self.size/1.57)),Image.Resampling.LANCZOS)
                self.image=ImageTk.PhotoImage(img,master=self)
            self.preview.configure(image=self.image,text="")
            size=" × ".join(f"{n:g}" for n in result["size"])
            self.result=result
            self.finish(f"{size} mm     体积 {result['volume']:,.2f} mm³     已启用 {result['enabled']} 项     尚未保存")
        except (OSError,ValueError,KeyError,TypeError):
            self.finish("未能读取预览画面。")

    def finish(self,message):
        self.stop()
        self.direction.state(["!disabled"])
        self.status.set(message)
        if not self.image:
            self.preview.configure(image="",text="预览未生成，请返回检查尺寸和位置。")

    def stop(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer=None
        if self.proc:
            if self.proc.poll() is None:
                try:
                    os.killpg(self.proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self.proc.wait()
            self.proc=None
        if self.work:
            self.work.cleanup()
            self.work=None
        if self.log:
            self.log.close()
            self.log=None

    def disposed(self,event):
        if event.widget is self:
            self.stop()

    def close(self):
        self.stop()
        self.destroy()
        self.master.grab_set()

