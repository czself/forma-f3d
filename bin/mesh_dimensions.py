"""快速三维测量。保存、截图和表格都标注网格近似值。"""

import time
import tkinter as tk
from tkinter import ttk

from PIL import Image
from dim_draw import save_png, segments
from dim_panel import Panel, Measuring
from dimensions import approximate
from view_state import digest


def summary(pair):
    def coord(pt):
        return "   ".join(approximate(x) for x in pt)
    return "\n".join(f"{name}   {coord(item['point'])}" for name,item in zip("AB",pair))


class MeshDimensions(Measuring,ttk.Frame):
    def __init__(self,panel):
        super().__init__(panel.app.side,padding=(12,10))
        self.panel=panel
        self.app=panel.app
        self.records={}
        self.context=None
        self.shot=self.timer=None
        self.mode=tk.StringVar(value="表面")
        self.note=tk.StringVar()
        self.value=tk.StringVar()
        self.xyz=tk.StringVar()
        self.extra=tk.StringVar()
        self.top=top=ttk.Frame(self)
        top.pack(fill="x",pady=(0,7))
        ttk.Label(top,text="近似测距",style="Heading.TLabel").pack(side="left")
        ttk.Button(top,text="结束",width=-5,command=panel.measure).pack(side="right")
        methods=ttk.Frame(self)
        methods.pack(fill="x")
        for i,name in enumerate(("表面","圆心","顶点","三角面")):
            ttk.Radiobutton(methods,text=name,variable=self.mode,value=name,command=self.switch).pack(
                side="left",fill="x",expand=True)
        ttk.Label(self,textvariable=self.note,wraplength=round(292*self.app.scale_ui),
                  foreground="#425b78").pack(fill="x",pady=6)
        result=tk.Frame(self,bg="#e9f2ff",padx=10,pady=8)
        result.pack(fill="x",pady=(0,6))
        tk.Label(result,textvariable=self.value,bg="#e9f2ff",fg="#0953ab",
                 font=("Sans",13,"bold"),anchor="w").pack(fill="x")
        for text in (self.xyz,self.extra):
            tk.Label(result,textvariable=text,bg="#e9f2ff",fg="#183650",justify="left",
                     anchor="w",wraplength=round(270*self.app.scale_ui)).pack(fill="x",pady=2)
        tools=ttk.Frame(self)
        tools.pack(fill="x",pady=(0,8))
        self.clip=ttk.Button(tools,text="复制读数",width=-6,command=self.copy)
        self.clip.pack(side="left",fill="x",expand=True)
        ttk.Button(tools,text="重新取点",width=-6,command=lambda:self.change("cancel")).pack(
            side="right",fill="x",expand=True,padx=(5,0))
        from mount_plate import from_measurement
        self.plate=ttk.Button(tools,text="孔位做板",width=-5,command=lambda:from_measurement(self))
        self.plate.pack(side="left",fill="x",expand=True,padx=(5,0))
        self.tools=None

    def begin(self):
        p=self.panel
        info=self.app.sw_files.get(p.path,(None,{}))[1]
        key=digest([info.get("configuration",""),info.get("hiddenShown"),
                    sorted(p.visible),p.cut_axis,round(p.step.get(),4) if p.cut_axis else None,
                    p.inverted if p.cut_axis else None])
        if self.context!=key:
            if key in self.records:
                self.history,self.store=self.records[key]
            else:
                self.connect(p.source,context=["mesh-mm",key])
                self.history.mesh=True
                if len(self.records)>=24:
                    self.records.pop(next(iter(self.records)))
                self.records[key]=self.history,self.store
            self.context=key
            if self.tools:
                self.tools.destroy()
            self.tools=Panel(self,self)
            self.tools.pack(fill="both",expand=True)
        p.pack_forget()
        self.pack(fill="both",expand=True)
        self.switch()
        if self.start_note:
            self.app.status.set(self.start_note)
            self.start_note=""

    def switch(self):
        self.panel.send("measure",True,self.mode.get())
        self.note.set({"表面":"点两处可见表面，连续测量。读数基于三维网格，单位为毫米。",
                       "圆心":"放大后点完整圆边旁的表面。可读直径，再点另一个孔测中心距。小孔请先单独看。",
                       "顶点":"点靠近角点的位置。只吸附到当前面片上的顶点，请放大后核对。",
                       "三角面":"点两个三角面，可读夹角或平行面间距。曲面上的结果只代表局部面片。"}[self.mode.get()])
        self.update_reading()

    def end(self):
        if self.history.draft:
            self.history.select(len(self.history.rows)-1 if self.history.rows else None)
        self.pack_forget()
        self.panel.pack(fill="both",expand=True)

    def pick(self,item):
        if not self.fresh():
            return
        try:
            self.history.pick(item)
        except ValueError as exc:
            self.app.status.set(str(exc))
            self.note.set(str(exc))
            return
        self.update_reading()

    def update_reading(self):
        h=self.history
        from mount_plate import records
        self.plate.state(["!disabled" if records(h) else "disabled"])
        self.clip.state(["!disabled" if h.points else "disabled"])
        self.tools.refresh()
        self.panel.send("marks",segments(h))
        self.extra.set("")
        self.xyz.set(summary(h.points) or "点两次完成测量，拖动旋转模型。")
        if len(h.points)==2:
            result=h.result(h.points)
            reading=f"近似距离  {approximate(result['distance'])} mm"
            if "pitch" in result:
                reading=f"中心距 ≈ {approximate(result['pitch'])} mm"
            self.value.set(reading)
            self.panel.tip.set(reading)
            x,y,z=(approximate(v) for v in result["delta"])
            detail=f"ΔX  {x}    ΔY  {y}    ΔZ  {z}"
            if any("diameter" in p for p in h.points):
                detail+="\n"+"    ".join(f"{label}  ⌀{approximate(p['diameter'])}" for label,p in zip("AB",h.points)
                                       if "diameter" in p)+" mm"
            if "pitch" in result and result["axial"]>.001:
                detail+=f"\n直线 ≈ {approximate(result['distance'])}    轴向 ≈ {approximate(result['axial'])} mm"
            if "angle" in result:
                detail+=f"\n三角面锐夹角 ≈ {result['angle']:.2f}°"
            if "separation" in result:
                detail+=f"\n平行三角面间距 ≈ {approximate(result['separation'])} mm"
            self.extra.set(detail)
            self.app.status.set(reading+"    网格近似值    继续点选可测下一组    Esc 结束")
        elif h.draft:
            self.value.set(f"直径 ≈ {approximate(h.draft['diameter'])} mm" if "diameter" in h.draft else "已选 A 点")
            self.panel.tip.set("请再选 B 点。")
            self.app.status.set("再点一个位置完成标注    Ctrl + Z 撤销本次点击")
        else:
            self.value.set("请选择 A 点")
            self.app.status.set("三维显示网格估算    需要精确尺寸请转为实体后使用「测量」")

    def copy(self):
        text="\n".join(s for s in ("三维网格近似值（mm）",self.value.get(),self.xyz.get(),self.extra.get()) if s)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.app.status.set("已复制读数和坐标，单位为毫米。")

    def save_png(self):
        if self.shot or not self.panel.window or not self.winfo_exists():
            return
        path=self.destination(".png")
        if not path or not self.winfo_exists() or not self.panel.measuring:
            return
        self.shot=str(time.monotonic_ns())
        self.target=path
        self.timer=self.after(30000,lambda:self.captured({"dimshot":self.shot,"failure":"取图超时。"}))
        self.panel.send("dimshot",self.shot)
        self.app.status.set("正在生成带标注的清晰视图…")

    def captured(self,data):
        if not self.shot or self.shot!=data["dimshot"]:
            return
        image=self.panel.root/(self.shot+".png")
        self.after_cancel(self.timer)
        self.shot=self.timer=None
        try:
            if data.get("failure"):
                raise ValueError(data["failure"])
            self.current()
            with Image.open(image) as source:
                save_png(self.target,source,data["lines"],data["scale"])
            self.app.status.set("已保存标注图。图中 ~ 表示网格近似值。")
        except (OSError,ValueError,KeyError) as exc:
            self.app.status.set("标注图未保存。"+str(exc)[:120])
        finally:
            image.unlink(missing_ok=True)

    def close(self):
        if self.timer:
            self.after_cancel(self.timer)
        self.destroy()
