"""二维测距。使用原始图像坐标，保持跨平移和缩放时的测量基准。"""

from math import atan2, degrees, dist, isfinite
import tkinter as tk
from tkinter import font,ttk

from PIL import Image

from dim_draw import layout, save_png, segments
from dim_panel import Measuring, Panel
from dimensions import approximate, STALE


def convert(point, old, new):
    """坐标转换不裁剪，缩放后已选端点可以落在视口外。"""
    return tuple(new[i]+(point[i]-old[i])*(new[i+2]-new[i])/(old[i+2]-old[i]) for i in (0,1))


def length_label(points, scale, approx=False):
    a,b=points
    length=dist(a,b)
    x,y=b[0]-a[0],a[1]-b[1]
    units="mm" if scale else "像素"
    k=scale or 1.
    if scale and approx:
        return (f"距离    ≈ {approximate(length*k)} mm\n"
                f"ΔX {approximate(x*k)}    ΔY {approximate(y*k)} mm\n"
                f"方向角    {degrees(atan2(y,x)):.1f}°")
    return (f"距离    {length*k:.6g} {units}\n"
            f"ΔX {x*k:.5g}    ΔY {y*k:.5g} {units}\n"
            f"方向角    {degrees(atan2(y,x)):.4g}°")


class Ruler(Measuring,ttk.Frame):
    def __init__(self,app,image,info):
        super().__init__(app.side,padding=(14,12))
        self.app,self.image=app,image
        self.pic=app.picture
        self.pic.select()
        self.pic.ruler=self
        self.pic.configure(cursor="crosshair")
        page=app.rendered_pages.get(image)
        source=page[0] if page else image
        self.connect(source,self.pic.source.size,info.get("mmPerPixel"),
                     ["2D",page[1] if page else 1,self.pic.source.size,info.get("layers"),info.get("mmPerPixel")])
        self.default=self.history.default
        self.scale=self.default
        self.snaps=info.get("snap",[])
        self.face=font.Font(self,family="Sans",size=10,weight="bold")
        self.points=[]
        self.snapped=[]
        self.baseline=None
        self.note=tk.StringVar()
        self.answer=tk.StringVar()
        self.legend=tk.StringVar()
        self.snap=tk.BooleanVar(value=True)
        self.saved_panel=app.side.pack_slaves()
        for widget in self.saved_panel:
            widget.pack_forget()
        app.side.configure(width=round(319*app.scale_ui))
        if not app.side.winfo_manager():
            app.side.pack(side="left",fill="y",before=app.stage)
        self.pack(fill="both",expand=True)
        wrap=round(285*app.scale_ui)
        heading=ttk.Frame(self)
        heading.pack(fill="x")
        ttk.Label(heading,text="图上测距",style="Heading.TLabel").pack(side="left")
        ttk.Button(heading,text="返回",width=-4,command=self.close).pack(side="right")
        ttk.Label(self,textvariable=self.legend,foreground="#1463ce",wraplength=wrap).pack(
                  anchor="w",fill="x",pady=(5,2))
        ttk.Label(self,textvariable=self.note,foreground="#526783",wraplength=wrap).pack(anchor="w",fill="x")
        if self.snaps:
            ttk.Checkbutton(self,text="吸附 DXF 线端点和圆心",variable=self.snap).pack(anchor="w",pady=(3,0))
        tk.Label(self,textvariable=self.answer,bg="#eaf3ff",fg="#142641",font=("Sans",10,"bold"),
                 justify="left",anchor="w",padx=8,pady=7,wraplength=wrap-16).pack(fill="x",pady=5)
        controls=ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls,text="重新选点",command=self.clear,width=-4).pack(side="left",expand=True,fill="x")
        self.copy_btn=ttk.Button(controls,text="复制读数",command=self.copy,width=-4)
        self.copy_btn.pack(side="left",fill="x",expand=True,padx=(4,0))
        self.transfer=ttk.Button(controls,text="带到建模",width=-4,command=self.to_design)
        self.transfer.pack(side="left",fill="x",expand=True,padx=(4,0))
        ttk.Label(self,text="选已知长度的两点，填入实际尺寸",foreground="#526783",wraplength=wrap).pack(
                     anchor="w",pady=(8,4),fill="x")
        row=ttk.Frame(self)
        row.pack(fill="x")
        self.value=ttk.Entry(row,width=7)
        self.value.pack(side="left",fill="x",expand=True)
        self.value.bind("<Return>",lambda _:self.calibrate())
        ttk.Label(row,text="mm").pack(side="left",padx=5)
        self.apply=ttk.Button(row,text="校准",width=-3,command=self.calibrate)
        self.apply.pack(side="left")
        self.reset_btn=ttk.Button(row,text="重置比例",width=-4,command=self.reset)
        self.reset_btn.pack(side="right",padx=(4,0))
        ttk.Separator(self).pack(fill="x",pady=7)
        self.tip=ttk.Label(self,foreground="#526783",wraplength=wrap,
                  text="校准会换算本页所有读数。仅适用于同一比例的平面，标注尺寸优先。")
        self.tip.pack(side="bottom",fill="x",pady=(6,0))
        self.tools=Panel(self,self)
        self.tools.pack(fill="both",expand=True)
        self.update_reading()
        if self.start_note:
            self.app.status.set(self.start_note)

    def current(self):
        super().current()
        if self.store and self.pic.paper.path and self.pic.paper.stamp!=self.store.stamp[:5]:
            raise ValueError(STALE)

    def pick(self,x,y):
        box,screen=self.pic.transform
        if not (screen[0]<=x<=screen[2] and screen[1]<=y<=screen[3]):
            self.app.status.set("请在图像范围内选点。")
            return
        point=convert((x,y),screen,box)
        hit=False
        if self.snaps and self.snap.get():
            closest=min(self.snaps,key=lambda p:dist(point,p))
            if dist((x,y),convert(closest,box,screen))<=10*self.app.scale_ui:
                point=tuple(closest)
                hit=True
        try:
            self.current()
            self.history.pick(dict(point=point,kind="snap" if hit else "pixel"))
        except (ValueError,OSError) as exc:
            self.app.status.set(str(exc)[:135])
            return
        self.update_reading()

    def update_reading(self):
        self.scale=self.history.scale
        self.points=[p["point"] for p in self.history.points]
        self.snapped=[p["kind"]=="snap" for p in self.history.points]
        self.baseline=self.history.calibration
        ready=len(self.points)==2
        if self.baseline:
            self.legend.set(f"已校准    参考线 {self.baseline[1]:g} mm · 估算")
        elif self.default:
            self.legend.set("按 DXF 模型空间单位换算为毫米")
        else:
            self.legend.set("尚未校准    当前显示像素距离")
        approx=bool(self.baseline) or not all(self.snapped)
        self.answer.set(length_label(self.points,self.scale,approx) if ready else
                        ("再点一下，选择 B 点" if self.points else "先在图上点选 A 点"))
        self.note.set("".join(f"{label} 已吸附    " for label,hit in zip("AB",self.snapped) if hit)
                      or "每两点一条。拖动平移，滚轮缩放。")
        for btn in (self.apply,self.copy_btn):
            btn.configure(state="normal" if ready else "disabled")
        self.transfer.configure(state="normal" if ready and self.scale else "disabled")
        self.app.status.set("图上测距    "+self.answer.get().replace("\n","    ")+"    Esc 返回")
        self.reset_btn.state(["!disabled" if self.baseline else "disabled"])
        self.tools.refresh()
        self.draw()

    def draw(self):
        pic=self.pic
        pic.delete("ruler")
        if not pic.transform:
            return
        s=self.app.scale_ui
        def measure(label):
            return self.face.measure(label),self.face.metrics("linespace")
        lines=[([convert(p,*pic.transform) for p in pts],name,color) for pts,name,color in segments(self.history)]
        marks=list(layout(lines,(pic.winfo_width(),pic.winfo_height()),s,measure))
        for pts,_,color,_,lead in marks:
            if len(pts)==2:
                pic.create_line(*pts[0],*pts[1],width=5*s,fill="white",tags="ruler")
                pic.create_line(*pts[0],*pts[1],width=2*s,fill=color,tags="ruler")
            if lead:
                pic.create_line(*lead[0],*lead[1],width=s,fill=color,tags="ruler")
            for x,y in pts:
                radius=5*s
                pic.create_oval(x-radius,y-radius,x+radius,y+radius,fill=color,outline="white",width=1.5*s,tags="ruler")
        for _,name,color,pos,_ in marks:
            if pos:
                t=pic.create_text(*pos,text=name,font=self.face,fill="white",tags="ruler")
                left,top,right,bottom=pic.bbox(t)
                bg=pic.create_rectangle(left-5*s,top-2*s,right+5*s,bottom+2*s,fill=color,outline="white",tags="ruler")
                pic.tag_lower(bg,t)

    def clear(self):
        self.change("cancel")

    def reset(self):
        self.value.delete(0,"end")
        self.change("reset")

    def calibrate(self):
        if not self.fresh():
            return
        if len(self.points)!=2:
            self.note.set("请先点选已知长度的两个端点。")
            return
        try:
            actual=float(self.value.get())
            if not isfinite(actual):
                raise ValueError
            self.history.calibrate(actual)
        except ValueError:
            self.note.set("请填写正数，选择相隔至少两像素的点。")
            return
        self.value.delete(0,"end")
        self.update_reading()
        self.note.set("已校准。本页现有标注已按相同比例换算。")

    def save_png(self):
        target=self.destination(".png")
        if not target or not self.winfo_exists():
            return
        try:
            self.current()
            image=self.pic.source
            w,h=image.size
            # Keep original full sheet, rather than cropping to the viewport.
            factor=min(4096/max(w,h),max(1.,1600/max(w,h)))
            if factor!=1.:
                image=image.resize((max(1,round(w*factor)),max(1,round(h*factor))),Image.Resampling.LANCZOS)
            lines=[([(x*image.width/w,y*image.height/h) for x,y in points],label,color)
                   for points,label,color in segments(self.history) if len(points)==2]
            save_png(target,image,lines,max(1.,max(image.size)/1150))
            self.app.status.set("已另存整页标注图    "+target)
        except (ValueError,OSError,MemoryError) as exc:
            self.app.status.set("保存标注图失败。"+str(exc)[:135])

    def copy(self):
        if not self.points or not self.fresh():
            return
        self.app.clipboard_clear()
        self.app.clipboard_append(self.legend.get()+"\n"+self.answer.get())
        self.app.status.set("已复制读数。")

    def to_design(self):
        if not self.scale or len(self.points)!=2 or self.app.task or not self.fresh():
            return
        w,h=self.pic.source.size
        a,b=(f"({100*x/w:.3f}%, {100*y/h:.3f}%)" for x,y in self.points)
        note=("图上测距（近似值，图纸标注优先）\n"+self.legend.get()+f"\n从图像左上角按宽高百分比，"
              f"先向右后向下，A {a}，B {b}。\n"+self.answer.get()+"\n我的建模要求：")
        app=self.app
        if app.mode=="view":
            if not app.set_reference(self.image,new=True):
                return
        else:
            self.close()
            if app.mode=="part":
                app.ask_part_ai()
            else:
                app.show_ai()
        if app.mode=="ai":
            app.prompt.insert("1.0",note+"\n")
            app.prompt.mark_set("insert","end-1c")
            app.status.set("测距结果已带入。请说明这段距离对应哪一处，并核对要求。")

    def close(self,restore=True):
        self.pic.ruler=None
        self.pic.configure(cursor="")
        self.pic.delete("ruler")
        self.app.ruler=None
        self.destroy()
        if restore:
            if self.saved_panel:
                self.app.side.configure(width=round((322 if self.app.mode=="ai" else 298)*self.app.scale_ui))
                for panel in self.saved_panel:
                    panel.pack(fill="both",expand=True)
            else:
                self.app.side.pack_forget()
            self.app.status.set("已退出测距。")
