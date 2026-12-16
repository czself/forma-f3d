"""Interactive exact STEP cross sections. Original geometry is always read-only."""
import json
import math
from pathlib import Path
import shutil
import tempfile
import time
import tkinter as tk
from tkinter import filedialog,ttk

from file_actions import copy_original
from geometry_job import Job
from pair_data import checked,source_record
from picture import Picture
from properties_panel import center_window
from section_sheet import fmt

INK="#142f4d"
MUTED="#466080"
BLUE="#1262cb"
BIN=Path(__file__).resolve().parent
FILES={"PDF":"section.pdf","DXF":"section.dxf","明细":"regions.csv","PNG":"section.png"}


def request(axis,position,record,ids):
    if axis not in ("X","Y","Z") or not ids or len(ids)>2000:
        raise ValueError("请先选择有效的实体和剖切轴。")
    if type(position) not in (float,int,str):
        raise ValueError("坐标需要填写数字。")
    try:
        position=float(position)
    except ValueError:
        raise ValueError("坐标需要填写数字。") from None
    i="XYZ".index(axis)
    lo,hi=record["min"][i],record["max"][i]
    if not math.isfinite(position) or not lo<=position<=hi:
        raise ValueError(f"{axis} 方向的坐标需在 {lo:g} 至 {hi:g} mm 之间。")
    return dict(ids=list(ids),axis=axis,value=position)


def begin(app,step,record,panel=None):
    if app.task or app.reader or panel and panel.proc:
        app.status.set("请先完成操作，或退出问答。")
        return
    if not record["metrics"]["valid"]:
        app.status.set("需要通过检查的有效实体，未生成剖面。")
        return
    try:
        stamp=panel.stamp if panel else source_record(step)
        checked(stamp)
    except (OSError,ValueError,TypeError):
        app.status.set("原文件有变化，请重新打开再查看剖面。")
        return
    if getattr(app,"section_dialog",None):
        app.section_dialog.lift()
        return
    app.section_dialog=Section(app,stamp,record,panel)
    return app.section_dialog


class Section(tk.Toplevel):
    def __init__(self,app,stamp,record,panel):
        super().__init__(app)
        self.app=app
        self.stamp=stamp
        self.panel=panel
        self.transient(app)
        self.title("剖面图    ·    "+Path(stamp["path"]).name)
        center_window(self,app,1170,765)
        self.minsize(min(890,app.winfo_screenwidth()-42),min(565,app.winfo_screenheight()-92))
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.cancel() if self.job else self.close())
        self.bind("<Control-s>",lambda _:self.save("PDF"))
        self.root_dir=Path(tempfile.mkdtemp(prefix="forma-section-"))
        self.job=self.pending=self.out=self.data=self.built=None
        self.command_id=None
        self.lock=False
        self.closed=False
        self.buttons={}
        self.all=list(range(1,record["metrics"]["bodies"]+1))
        self.bodies={i:record["parts"][f"实体 {i}"] for i in self.all}
        self.visible=sorted(panel.visible) if panel else self.all
        self.selected=sorted(panel.selection()) if panel else []
        self.scopes={"全部实体":self.all}
        if panel and self.visible:
            self.scopes["当前可见"]=self.visible
        if self.selected:
            self.scopes["仅所选"]=self.selected
        picker=panel.picker if panel else None
        self.scope=tk.StringVar(value="当前可见" if panel else "全部实体")
        self.axis=tk.StringVar(value=picker.cut if picker and picker.cut else "Z")
        self.fraction=tk.DoubleVar(value=picker.ratio if picker and picker.cut else .5)
        self.position=tk.StringVar()
        self.note=tk.StringVar()
        self.range=tk.StringVar()
        self.page=tk.StringVar(value="实体截面")
        self._build()
        self.position.trace_add("write",self.typed)
        self.grab_set()
        self.fill_fraction()
        self.start()

    def _build(self):
        frame=ttk.Frame(self,padding=13)
        frame.pack(fill="both",expand=True)
        bar=ttk.Frame(frame)
        bar.pack(fill="x",pady=(0,10))
        ttk.Label(bar,text="剖面图",style="Heading.TLabel").pack(side="left",padx=(0,9))
        ttk.Label(bar,textvariable=self.page,width=1,foreground=MUTED,anchor="w").pack(side="left",expand=True,fill="x")
        ttk.Button(bar,text="返回",width=-4,command=self.close).pack(side="right",padx=(5,0))
        for key in ("明细","DXF","PDF","PNG"):
            title="导出明细" if key=="明细" else "存图" if key=="PNG" else "导出 "+key
            self.buttons[key]=ttk.Button(bar,text=title,command=lambda k=key:self.save(k),width=-4)
            self.buttons[key].pack(side="right",padx=3)
        self.buttons["AI"]=ttk.Button(bar,text="AI 读剖面",width=-5,command=self.ask)
        self.buttons["AI"].pack(side="right",padx=3)
        foot=ttk.Frame(frame)
        foot.pack(side="bottom",fill="x",pady=(9,0))
        self.run=ttk.Button(foot,text="更新剖面",style="Primary.TButton",width=-8,
                            command=lambda:self.cancel() if self.job else self.start())
        self.run.pack(side="right",padx=(8,0))
        self.notice=tk.Label(foot,textvariable=self.note,anchor="w",bg="#eaf2fe",fg="#174887",width=1,padx=8,pady=8)
        self.notice.pack(side="left",fill="both",expand=True)
        ribbon=ttk.Frame(frame)
        ribbon.pack(fill="x",pady=(0,9))
        for axis in "XYZ":
            ttk.Radiobutton(ribbon,text=axis,variable=self.axis,value=axis,command=self.orient).pack(side="left",padx=(0,5))
        self.entry=ttk.Entry(ribbon,textvariable=self.position,width=10,justify="right")
        self.entry.pack(side="left",padx=(4,3))
        self.entry.bind("<Return>",lambda _:self.start())
        ttk.Label(ribbon,text="mm",foreground=MUTED).pack(side="left")
        self.scale=ttk.Scale(ribbon,variable=self.fraction,from_=0.,to=1.,command=self.slide)
        self.scale.pack(side="left",expand=True,fill="x",padx=10)
        ttk.Button(ribbon,text="居中",width=-3,command=self.orient).pack(side="left")
        self.combo=ttk.Combobox(ribbon,textvariable=self.scope,state="readonly",width=9,values=list(self.scopes))
        self.combo.pack(side="left",padx=(8,0))
        self.combo.bind("<<ComboboxSelected>>",self.orient)
        legend=ttk.Frame(frame)
        legend.pack(side="bottom",fill="x",pady=(7,0))
        ttk.Label(legend,textvariable=self.range,anchor="w",foreground=MUTED,width=1).pack(side="left",fill="x",expand=True)
        for name,call in [("放大",lambda:self.pic.zoom(1.4)),("缩小",lambda:self.pic.zoom(1/1.4)),
                          ("适合窗口",lambda:self.pic.fit())]:
            ttk.Button(legend,text=name,width=-4,command=call).pack(side="left",padx=3)
        self.pic=Picture(frame)
        self.pic.configure(bg="#dce6f1")
        self.pic.pack(fill="both",expand=True)

    def bounds(self):
        i="XYZ".index(self.axis.get())
        source=[self.bodies[k] for k in self.scopes[self.scope.get()]]
        return min(b["min"][i] for b in source),max(b["max"][i] for b in source)

    def spec(self):
        lo,hi=self.bounds()
        return request(self.axis.get(),self.position.get(),{"min":[lo]*3,"max":[hi]*3},self.scopes[self.scope.get()])

    def fill_fraction(self):
        lo,hi=self.bounds()
        self.lock=True
        self.position.set(f"{lo+(hi-lo)*self.fraction.get():.6f}".rstrip("0").rstrip(".") or "0")
        self.lock=False
        self.range.set(f"{self.axis.get()} 坐标    {lo:g} 至 {hi:g} mm    ·    选择 {len(self.scopes[self.scope.get()])} 件    ·    按实体原始位置")

    def orient(self,event=None):
        self.fraction.set(.5)
        self.fill_fraction()
        self.defer(40)

    def slide(self,_):
        if self.lock:
            return
        self.fill_fraction()
        self.defer(300)

    def defer(self,delay):
        self.cancel()
        self.state_changed()
        self.command_id=self.after(delay,self.start)
        self.note.set("正在调整剖切位置，松开后更新。")

    def typed(self,*_):
        if self.lock or self.closed:
            return
        self.cancel()
        self.state_changed()
        try:
            target=self.spec()
        except ValueError as exc:
            self.notice.configure(bg="#fff0dc",fg="#915111")
            self.note.set(str(exc))
            return
        self.lock=True
        lo,hi=self.bounds()
        self.fraction.set((target["value"]-lo)/max(hi-lo,.000001))
        self.lock=False
        self.note.set("按回车更新剖面，下方图纸仍为上次计算的结果。")

    def valid(self):
        try:
            return self.out and not self.job and self.built==self.spec()
        except ValueError:
            return False

    def state_changed(self):
        state="normal" if self.valid() else "disabled"
        for b in self.buttons.values():
            b.configure(state=state)
        self.run.configure(text="停止计算" if self.job else "更新剖面")

    def start(self):
        self.cancel()
        try:
            spec=self.spec()
            path=checked(self.stamp)
            self.pending=Path(tempfile.mkdtemp(dir=self.root_dir))
            def done(text):
                checked(self.stamp)
                data=json.loads(text)
                if not data["items"] or data["area"]<=0:
                    raise ValueError("未得到可用截面。")
                prev=self.out
                self.pic.open(self.pending/"section.png")
                self.pic.paper.open(self.pending/"section.pdf",1)
                self.data=data
                self.out,self.pending=self.pending,None
                self.built=spec
                self.job=None
                self.page.set(f"{data['axis']} = {data['value']:g} mm    ·    截到 {len(data['items'])} 个实体")
                self.notice.configure(bg="#eaf2fe",fg="#174887")
                self.note.set(f"面积 {fmt(data['area'])} mm²    轮廓 {fmt(data['length'])} mm    ·    DXF 按 1∶1 毫米导出闭合折线")
                if prev:
                    shutil.rmtree(prev,ignore_errors=True)
                self.state_changed()
            self.job=Job(self,done,self.failed)
            self.state_changed()
            self.note.set("按原始实体求交，正在计算面积、形心与轮廓…")
            self.job.run(["/usr/bin/python3",BIN/"section_sheet.py",path,self.pending],spec,timeout=115)
        except (ValueError,OSError) as exc:
            self.failed(str(exc))

    def failed(self,text):
        self.job=None
        self.discard()
        self.state_changed()
        self.notice.configure(bg="#fff0dc",fg="#915111")
        self.note.set(text+("    保留上一次剖面。" if self.out else ""))

    def discard(self):
        if self.pending:
            shutil.rmtree(self.pending,ignore_errors=True)
            self.pending=None

    def cancel(self):
        if self.command_id:
            self.after_cancel(self.command_id)
            self.command_id=None
        if self.job:
            self.job.stop()
            self.failed("已停止。")

    def save(self,key):
        if not self.valid():
            self.note.set("请先按当前位置更新剖面。")
            return
        suffix=Path(FILES[key]).suffix
        path=filedialog.asksaveasfilename(parent=self,title="导出剖面，使用新文件名",initialfile="剖面-"+self.data["axis"]+
                str(self.data["value"])+suffix,defaultextension=suffix,filetypes=[(key,"*"+suffix)],confirmoverwrite=False)
        if not path:
            return
        try:
            copy_original(self.out/FILES[key],Path(path))
            if suffix!=".csv":
                self.app.browser.remember(Path(path))
            self.note.set("已导出 "+Path(path).name+"。")
        except (OSError,ValueError) as exc:
            self.note.set(str(exc))

    def ask(self):
        if not self.valid() or self.app.task:
            return
        try:
            target=Path(self.app.reference_dir.name)/("剖面-"+str(time.monotonic_ns())+".png")
            copy_original(self.out/"section.png",target)
        except (ValueError,OSError) as exc:
            self.note.set(str(exc))
            return
        self.close()
        reader=self.app.ask_drawing(images=[target],snapshot=target,section=True)
        if reader:
            reader.fill("请读这张截面图。按图上标注列出剖切位置、尺寸、面积及形心，指出需要进一步核对的地方。")
            self.app.status.set("仅附这张带标注的剖面图，点“提问”才会发出。")

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.cancel()
        self.pic.paper.clear()
        self.app.section_dialog=None
        self.destroy()
        shutil.rmtree(self.root_dir,ignore_errors=True)

