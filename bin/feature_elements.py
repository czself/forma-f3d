"""精确实体上的点选特征。保留几何引用，跨度变化时要求用户重新选择。"""
import json
import math
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk

from mesh_channel import MeshChannel

ELEMENTS={"edge_fillet":"选边圆角","edge_chamfer":"选边倒角","face_shell":"选面抽壳","draft":"拔模","face_pull":"平面推拉"}
SIZE={"edge_fillet":"radius","edge_chamfer":"distance","face_shell":"thickness","draft":"angle","face_pull":"distance"}
VIEWS={"轴测":"iso","顶":"+Z","底":"-Z","前":"-Y","后":"+Y","左":"-X","右":"+X"}


def group_of(kind):
    return "edges" if kind.startswith("edge_") else "faces"


def valid_number(n):
    return type(n) in (int,float) and abs(n)<=1e6 and math.isfinite(n)


def validate(op):
    kind=op["type"]
    field=SIZE[kind]
    group=group_of(kind)
    allowed={"type",group,field,"suppressed"}
    value=op.get(field)
    if not valid_number(value):
        raise ValueError("尺寸需要是有限数字。")
    if kind=="draft":
        allowed.update(("face","plane"))
        if not .01<=abs(value)<=45:
            raise ValueError("拔模角的绝对值应在 0.01° 到 45° 之间。")
        if op.get("face","+Z") not in VIEWS.values() or op.get("face")=="iso" or not valid_number(op.get("plane",0)):
            raise ValueError("拔模方向或中性面位置有误。")
    elif kind=="face_pull":
        if abs(value)<=1e-6:
            raise ValueError("推拉距离不能是 0，正数拉出，负数切入。")
    elif value<=1e-6:
        raise ValueError("特征尺寸需为正数。")
    refs=op.get(group)
    if set(op)-allowed or type(op.get("suppressed",False)) is not bool:
        raise ValueError("选边或选面特征字段有误。")
    if not isinstance(refs,list) or not 1<=len(refs)<=24:
        raise ValueError("请在模型上点选 1 到 24 处。")
    if kind=="face_pull" and len(refs)!=1:
        raise ValueError("平面推拉请只选择一个面。")
    for i,ref in enumerate(refs):
        if (not isinstance(ref,list) or len(ref)!=14 or ref in refs[:i] or
            any(type(n) not in (int,float) or not abs(n)<=1e13 for n in ref) or
            type(ref[0]) is not int or not 0<=ref[0]<=32 or ref[1]<=0):
            raise ValueError("几何引用重复或无效，请重新点选。")
        if kind=="face_pull" and ref[0]!=0:
            raise ValueError("推拉请选择平面，斜平面也可。")


def matching(refs,pick):
    return [i for i,candidate in enumerate(refs) if candidate[0]==pick[0] and
            all(abs(a-b)<=2e-5 for a,b in zip(candidate,pick))]


class ElementPicker(MeshChannel,ttk.Frame):
    def __init__(self,parent,entry,kind,picks,on_pick=None):
        super().__init__(parent)
        self.init_channel()
        self.entry=entry
        self.on_pick=on_pick
        self.app=entry.dialog.app
        self.picks=picks
        self.refs=None
        self.group=group_of(kind)
        self.work=None
        self.colour="#526783"
        self.columnconfigure(0,weight=1)
        self.rowconfigure(1,weight=1)
        bar=ttk.Frame(self)
        bar.grid(row=0,column=0,sticky="ew",pady=(0,6))
        self.heading=ttk.Label(bar,style="Heading.TLabel")
        self.heading.pack(side="left",padx=(0,10))
        for title,key in VIEWS.items():
            ttk.Button(bar,text=title,width=-2,command=lambda v=key:self.send("view",v)).pack(side="left",padx=(0,3))
        self.clear_btn=ttk.Button(bar,text="清空",width=-3,command=self.clear)
        self.clear_btn.pack(side="right")
        self.undo_btn=ttk.Button(bar,text="撤销",width=-3,command=self.undo)
        self.undo_btn.pack(side="right",padx=3)
        if on_pick:
            self.clear_btn.pack_forget()
            self.undo_btn.pack_forget()
        scale=self.app.scale_ui
        self.canvas=tk.Frame(self,bg="#e7edf5",width=round(510*scale),height=round(292*scale))
        self.canvas.grid(row=1,column=0,sticky="nsew")
        self.msg=tk.Label(self.canvas,bg="#e7edf5",fg=self.colour,text="正在本机重建前面的特征，准备点选…",
                          wraplength=round(440*scale))
        self.msg.place(relx=.5,rely=.5,anchor="center")
        self.canvas.bind("<Configure>",self.resize)
        self.status=tk.StringVar(self)
        ttk.Label(self,textvariable=self.status,foreground="#184785").grid(row=2,column=0,sticky="w",pady=(6,0))
        action="点选平面" if on_pick else "点选或取消"
        ttk.Label(self,text=action+"    左键拖动旋转    滚轮缩放    中键平移    轴测复位",
                  foreground=self.colour).grid(row=3,column=0,sticky="w",pady=(4,0))
        self.bind("<Destroy>",self.cleanup)
        self.stage(kind)
        self.idle_id=self.after_idle(self.start)

    def start(self):
        self.idle_id=None
        d=self.entry.dialog
        self.path=d.base
        try:
            self.work=tempfile.TemporaryDirectory(prefix="forma-elements-")
            self.root=Path(self.work.name)
            request={"operations":d.operations[:self.entry.index],"stock":json.loads(d.stock.dumps()) if d.stock else None}
            (self.root/"request.json").write_text(json.dumps(request,allow_nan=False))
        except (OSError,ValueError):
            self.fail("无法生成点选数据，请检查前面的特征和临时空间。")
            return
        self.launch("feature_element_view.py")

    def cleanup(self,event=None):
        if (event is None or event.widget is self) and not self.closed:
            self.closed=True
            self.stop()
            if self.work:
                self.work.cleanup()

    def fail(self,message):
        self.cleanup()
        self.msg.configure(text=message.replace("装配","点选"),fg="#a3431d")
        self.msg.place(relx=.5,rely=.5,anchor="center")
        self.status.set("可返回修改或重新进入这项特征。")

    def stage(self,kind):
        self.kind=kind
        self.group=group_of(kind)
        if kind=="face_pull" and len(self.selected)>1:
            self.selected.clear()
        self.heading.configure(text="选择位置" if self.on_pick else "点选"+self.noun)
        self.refresh()

    @property
    def noun(self):
        return "边" if self.group=="edges" else "面"

    @property
    def selected(self):
        return self.picks.setdefault(self.group,[])

    def clear(self):
        self.selected.clear()
        self.refresh()

    def undo(self):
        if self.selected:
            self.selected.pop()
            self.refresh()

    def refresh(self):
        for btn in (self.undo_btn,self.clear_btn):
            btn.state(["!disabled" if self.selected else "disabled"])
        if self.refs is None:
            self.status.set("准备点选"+self.noun+"…")
            return
        self.send("paint",self.group,[self.refs[self.group].index(ref) for ref in self.selected])
        n=len(self.selected)
        unit="条边" if self.group=="edges" else "个面"
        info=f"已选 {n} {unit}"
        if n:
            ref=self.selected[-1]
            size="长度 {:,.2f} mm" if self.group=="edges" else "面积 {:,.2f} mm²"
            pos=", ".join(f"{(q if q else 0):.2f}" for q in ref[2:5])
            info+=f"    最后一处{size.format(ref[1])}    中心 ({pos})"
        self.status.set("请选择模型上的平面，蓝点表示将要使用的位置。" if self.on_pick else info)

    def received(self,data):
        if "ready" in data:
            self.window=int(data["window"])
            self.msg.place_forget()
            self.refs=data["refs"]
            self.resize()
            missing=False
            for key,old in self.picks.items():
                found=[]
                for ref in old:
                    match=matching(self.refs[key],ref)
                    if len(match)!=1:
                        missing=True
                        found=[]
                        break
                    found.append(self.refs[key][match[0]])
                self.picks[key]=found
            self.refresh()
            if missing:
                self.status.set("前面的特征有变化，原选择已失效。请重新点选。")
        elif "error" in data:
            self.fail(data["error"])
        elif "warning" in data:
            self.status.set(data["warning"])
        elif "picked" in data and data.get("group")==self.group:
            index=data["picked"]
            if index is None:
                self.status.set("未选中。请点击模型的"+("轮廓线，避开顶点。" if self.group=="edges" else "表面，避开边缘。"))
                return
            ref=self.refs[self.group][index]
            if self.on_pick:
                if data.get("point") is None:
                    self.status.set("请点选平行于 XY、YZ 或 XZ 的平面，避开斜面和圆弧。")
                    return
                self.picks["faces"]=[ref]
                self.refresh()
                self.on_pick(ref,data["point"])
                return
            if ref in self.selected:
                self.selected.remove(ref)
            elif self.kind=="face_pull":
                if ref[0]!=0:
                    self.status.set("推拉请选择平面，斜平面也可。")
                    return
                self.picks["faces"]=[ref]
            elif len(self.selected)>=24:
                self.status.set("每项特征最多选择 24 处，可分步添加。")
                return
            elif len(matching(self.refs[self.group],ref))!=1:
                self.status.set("无法区分重合的边或面，请先简化零件。")
                return
            else:
                self.selected.append(ref)
            self.refresh()

    def value(self):
        if not self.window:
            raise ValueError("请等待三维窗口就绪，再选择"+self.noun+"。")
        return {self.group:list(self.selected)}


class Placement(tk.Toplevel):
    """定位于前序特征重建后的真实面，允许点取、取中心或精确填写。"""
    def __init__(self,entry,sides,callback):
        super().__init__(entry)
        self.title("在模型上定位")
        self.transient(entry)
        self.grab_set()
        self.sides=sides
        self.callback=callback
        self.ref=self.click_point=None
        self.face=None
        self.point=None
        self.uv=[]
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.bind("<Return>",lambda _:self.apply())
        box=ttk.Frame(self,padding=12)
        box.pack(fill="both",expand=True)
        self.picker=ElementPicker(box,entry,"origin",{},on_pick=self.locate)
        self.picker.pack(fill="both",expand=True)
        row=ttk.Frame(box)
        row.pack(fill="x",pady=(10,4))
        self.mode=tk.StringVar(self,"点选位置")
        for option in ("点选位置","面中心","边界框中心"):
            ttk.Radiobutton(row,text=option,value=option,variable=self.mode,command=self.recalc).pack(side="left",padx=(0,7))
        self.snap=tk.StringVar(self,"1")
        self.spacing=ttk.Combobox(row,textvariable=self.snap,values=("1","0.5","0.1","0.01","自由"),
                                  width=5,state="readonly")
        self.spacing.pack(side="right")
        self.spacing.bind("<<ComboboxSelected>>",lambda _:self.recalc())
        ttk.Label(row,text="吸附 mm ").pack(side="right")
        row=ttk.Frame(box)
        row.pack(fill="x",pady=(4,0))
        self.position=tk.StringVar(self,"等待选择")
        ttk.Label(row,textvariable=self.position,foreground="#184785").pack(side="left")
        self.fields=[]
        for axis in ("X","Y"):
            label=ttk.Label(row,text=axis)
            label.pack(side="left",padx=(9,4))
            field=ttk.Entry(row,width=9)
            field.pack(side="left")
            field.state(["disabled"])
            field.bind("<KeyRelease>",lambda _:self.display())
            self.fields.append((label,field))
        self.confirm=ttk.Button(row,text="使用位置",width=-5,command=self.apply,style="Primary.TButton")
        self.confirm.pack(side="right")
        self.confirm.state(["disabled"])
        ttk.Button(row,text="取消",width=-3,command=self.close).pack(side="right",padx=(5,4))

    def locate(self,ref,point):
        self.ref,self.click_point=ref,point
        self.axis=max(range(3),key=lambda i:abs(ref[11+i]))
        self.uv=[i for i in range(3) if i!=self.axis]
        self.face=("+" if ref[11+self.axis]>0 else "-")+"XYZ"[self.axis]
        self.plane=ref[2+self.axis]
        self.position.set(f"{self.sides[self.face]} {self.face[1]}={self.plane:g}")
        for i,(label,field) in zip(self.uv,self.fields):
            field.state(["!disabled"])
            label.configure(text="XYZ"[i])
        self.recalc()

    def recalc(self):
        if self.ref is None:
            return
        ref=self.ref
        mode=self.mode.get()
        self.spacing.configure(state="readonly" if mode=="点选位置" else "disabled")
        for i,(_,field) in zip(self.uv,self.fields):
            if mode=="点选位置":
                v=self.click_point[i]
                if self.snap.get()!="自由":
                    step=float(self.snap.get())
                    v=round(v/step)*step
            elif mode=="面中心":
                v=ref[2+i]
            else:
                v=(ref[5+i]+ref[8+i])/2
            field.delete(0,"end")
            field.insert(0,str(round(v,6) or 0))
        self.display()

    def display(self):
        if self.ref is None:
            return
        self.point=None
        p=[self.plane]*3
        try:
            for i,(_,field) in zip(self.uv,self.fields):
                p[i]=float(field.get())
                if not valid_number(p[i]):
                    raise ValueError
        except ValueError:
            self.confirm.state(["disabled"])
            self.picker.send("mark")
            self.picker.status.set("请填写有效的坐标。")
            return
        self.point=p
        self.confirm.state(["!disabled"])
        self.picker.send("mark",*p)
        self.picker.status.set("位置可微调。中心可能落在孔内，点三维预览检查结果。")

    def apply(self):
        self.display()
        if self.point is not None:
            self.callback(self.face,self.plane,{"xyz"[i]:self.point[i] for i in self.uv})
            self.close()

    def close(self):
        self.destroy()
        self.master.grab_set()
