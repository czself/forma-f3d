"""同窗对照：工作进程仅接收两个本机路径，提问只取对照画面。"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import ttk,filedialog

from mesh_channel import MeshChannel
from pair_data import MODEL,SUPPORTED,source_record,brief,delta,explain_prompt,pair_dimensions
from properties_panel import center_window,tree

BLUE="#1262cb"
INK="#132c48"


def targets(app):
    values=[]
    for path in [*app.ui.paths,*app.browser.recent]:
        if path.suffix.lower() in SUPPORTED and path.is_file() and path not in values:
            values.append(path)
    return values


def current_source(app):
    if app.mode!="view" or app.linked_view or app.assembly or app.mesh_panel or app.comparison or app.measurement:
        return None
    source=app.ui.original()
    if not source or source.suffix.lower() not in SUPPORTED or app.file in app.sw_files and app.sw_files[app.file][1].get("type")=="preview":
        return None
    return source


class Choose(tk.Toplevel):
    def __init__(self,app,base):
        super().__init__(app)
        self.app=app
        self.base=base
        self.title("同窗对照    ·    选择 B")
        self.transient(app)
        center_window(self,app,760,475)
        self.minsize(480,320)
        self.bind("<Escape>",lambda e:self.destroy())
        block=ttk.Frame(self,padding=17)
        block.pack(fill="both",expand=True)
        ttk.Label(block,text="选择另一份图或模型",style="Heading.TLabel").pack(anchor="w")
        ttk.Label(block,text="A    "+base.name,foreground=INK,anchor="w",width=1).pack(fill="x",pady=(6,12))
        actions=ttk.Frame(block)
        actions.pack(side="bottom",fill="x",pady=(12,0))
        ttk.Button(actions,text="从磁盘选择…",command=self.browse).pack(side="left")
        self.go=ttk.Button(actions,text="开始对照",command=self.take,style="Primary.TButton")
        self.go.pack(side="right")
        ttk.Button(actions,text="取消",command=self.destroy).pack(side="right",padx=(0,8))
        self.note=tk.StringVar(value="可选已打开的标签，也可以从磁盘选择。")
        ttk.Label(block,textvariable=self.note,foreground="#516781",anchor="w",width=1).pack(side="bottom",fill="x",pady=(8,0))
        self.table=tree(block,[("name","文件名",335),("format","格式",86),("folder","文件夹",185),
                               ("state","来源",91)],app.scale_ui)
        self.table.configure(selectmode="browse")
        self.files=[p for p in targets(app) if p!=base]
        if base.suffix.lower() in (".pdf",".slddrw"):
            self.files.insert(0,base)
        for i,path in enumerate(self.files):
            self.table.insert("","end",iid=str(i),values=(path.name,path.suffix[1:].upper(),path.parent.name,
                                  "同一份" if path==base else "已打开" if path in app.ui.paths else "最近"))
        if self.files:
            self.table.selection_set("0")
        else:
            self.go.state(["disabled"])
            self.note.set("还没有其他已打开的图。点“从磁盘选择”添加第二份。")
        self.table.bind("<<TreeviewSelect>>",self.details)
        self.table.bind("<Double-1>",lambda e:self.take())
        self.bind("<Return>",lambda e:self.take())
        self.grab_set()
        self.table.focus_set()

    def details(self,event=None):
        selected=self.table.selection()
        if selected:
            self.note.set(str(self.files[int(selected[0])]))

    def take(self,path=None):
        if not path:
            rows=self.table.selection()
            if not rows:
                return
            path=self.files[int(rows[0])]
        self.destroy()
        return self.app.start_pair(path,self.base)

    def browse(self):
        chosen=filedialog.askopenfilename(parent=self,initialdir=self.base.parent,title="选择 B，与当前文件对照",
                  filetypes=[("可对照的模型或图纸"," ".join("*"+s for s in sorted(SUPPORTED|{s.upper() for s in SUPPORTED}))),
                             ("全部文件","*")])
        if chosen:
            self.take(Path(chosen))


def start(app,other=None,base=None):
    if app.task or (app.pair and app.pair.waiting):
        app.status.set("请先完成当前任务。")
        return
    base=base or current_source(app)
    if not base:
        app.status.set("请先在看图页打开图纸、图片、STEP 或三角网格。")
        return
    base=Path(base)
    if not other:
        app.pair_choice=Choose(app,base)
        return app.pair_choice
    other=Path(other).absolute()
    page=app.drawing[1] if app.drawing and app.drawing[0]==base else 1
    try:
        specs=[source_record(base,page),source_record(other)]
        if base.samefile(other) and base.suffix.lower() not in (".pdf",".dxf",".slddrw"):
            raise ValueError("请选择另一份图或模型。")
    except (OSError,ValueError) as exc:
        app.status.set(str(exc))
        return
    # Never mutate the active design record or replace it with a mesh preview.
    panel=CompareView(app,specs)
    try:
        panel.open()
    except (OSError,ValueError,tk.TclError) as exc:
        panel.finish()
        app.status.set("未能启动对照。"+str(exc))
        return
    return panel


class CompareView(MeshChannel,tk.Frame):
    def __init__(self,app,specs):
        super().__init__(app.stage,bg="#b8c9dc")
        self.init_channel()
        self.app=app
        self.specs=specs
        self.paths=[Path(s["path"]) for s in specs]
        self.original=app.file
        self.path0,self.path1=self.paths
        self.scratch=tempfile.TemporaryDirectory(prefix="forma-pair-")
        self.root=Path(self.scratch.name)
        self.path=self.root/"pair.json"
        self.path.write_text(json.dumps(specs),encoding="utf-8")
        self.info=None
        self.state={}
        self.compatible=False
        self.changed=False
        self.adjust_timer=None
        self.link=tk.BooleanVar(value=True)
        self.center=tk.BooleanVar(value=True)
        self.mix=tk.BooleanVar()
        self.edges=tk.BooleanVar()
        self.ratio=tk.DoubleVar(value=50)
        self.headers=[]
        self.labels=[]
        self.footers=[]
        self.paging=[]
        self.latch=False
        self.numbers=[]
        self.fields=[]
        self._make()

    def _make(self):
        app=self.app
        controls=self.controls=tk.Frame(self,bg="white",padx=8,pady=4)
        controls.pack(side="bottom",fill="x")
        def toggle(text,variable,command):
            b=ttk.Checkbutton(controls,text=text,variable=variable,command=command)
            b.pack(side="left",padx=(0,9))
            return b
        self.syncbtn=toggle("同步视角",self.link,lambda:self.action("sync",self.link.get()))
        self.centerbtn=toggle("中心对齐",self.center,lambda:self.action("center",self.center.get()))
        self.edgebtn=toggle("边线",self.edges,lambda:self.action("edge",self.edges.get()))
        self.mixbtn=toggle("叠加",self.mix,self.overlay)
        self.mixbox=ttk.Frame(controls)
        ttk.Label(self.mixbox,text="A",foreground="#bd4a15").pack(side="left")
        self.slider=ttk.Scale(self.mixbox,from_=0,to=100,variable=self.ratio,command=self.change,
                             length=round(140*app.scale_ui))
        self.slider.pack(side="left",fill="x")
        ttk.Label(self.mixbox,text="B",foreground=BLUE).pack(side="left")
        self.tip=tk.Label(controls,text="左键旋转    右键平移    滚轮缩放",anchor="e",width=1,
                          font=("Sans",9),fg="#45607e",bg="white")
        self.tip.pack(side="right",fill="x",expand=True)
        self.head=tk.Frame(self,bg="#bdcddd")
        self.head.pack(side="top",fill="x")
        self.head.columnconfigure((0,1),weight=1,uniform="files")
        for n,p in enumerate(self.paths):
            column=tk.Frame(self.head,bg="#fff9f4" if n==0 else "#f0f6ff",padx=9,pady=6)
            column.grid(row=0,column=n,sticky="nsew",padx=(0,1) if not n else (1,0))
            color="#ba4b18" if not n else BLUE
            badge=tk.Label(column,text="AB"[n],bg=color,fg="white",width=3,font=("Sans",10,"bold"))
            badge.pack(side="left",ipady=4,padx=(0,9))
            turn=tk.Frame(column,bg=column["bg"])
            ttk.Button(turn,text="‹",width=2,command=lambda i=n:self.next_page(i,-1)).pack(side="left")
            var=tk.StringVar()
            field=ttk.Entry(turn,textvariable=var,width=4,justify="center")
            field.pack(side="left",padx=2)
            field.bind("<Return>",lambda e,i=n:self.jump(i))
            field.bind("<FocusOut>",lambda e,i=n:self.restore_number(i))
            app.ui.hint.bind(field,"输入页码后按回车跳转")
            self.numbers.append(var)
            self.fields.append(field)
            ttk.Button(turn,text="›",width=2,command=lambda i=n:self.next_page(i,1)).pack(side="left")
            self.paging.append(turn)
            ttk.Button(column,text="单独打开",width=-5,command=lambda i=n:self.new(i)).pack(side="right",padx=(4,0))
            rows=tk.Frame(column,bg=column["bg"])
            rows.pack(side="left",fill="x",expand=True)
            name=tk.Label(rows,text=p.name,width=1,fg=INK,anchor="w",bg=column["bg"],font=("Sans",10,"bold"))
            name.pack(fill="x")
            info=tk.Label(rows,text="正在准备…",anchor="w",width=1,fg="#45607e",bg=column["bg"],font=("Sans",9))
            info.pack(fill="x")
            app.ui.hint.bind(name,str(p))
            self.labels.append(name)
            self.footers.append(info)
            self.headers.append(column)
        self.canvas=tk.Frame(self,bg="#e8eff7")
        self.canvas.pack(fill="both",expand=True,pady=1)
        self.canvas.bind("<Configure>",self.resize)
        self.loading=tk.Label(self.canvas,text="正在准备两份文件…",bg="#e8eff7",fg=INK,font=("Sans",13,"bold"))
        self.loading.place(relx=.5,rely=.5,anchor="center")
        self.available()

    def new(self,n):
        p=self.paths[n]
        if p.is_relative_to(self.app.reference_dir.name):
            self.app.status.set("请先另存该临时文件，再单独打开。")
        else:
            self.app.browser.open_new(p)

    def open(self):
        a=self.app
        actions=[("返回原图",self.back),("更换 B",lambda:start(a,base=self.path0)),
                 ("交换位置",lambda:self.action("swap")),("适合窗口",lambda:self.action("view",None)),
                 ("放大",lambda:self.action("zoom",1.25)),("缩小",lambda:self.action("zoom",.8))]
        if any(p.suffix.lower() in MODEL for p in self.paths):
            for label,what in [("正视","front"),("右视","right"),("俯视","top"),("轴测","iso")]:
                actions.append((label,lambda h=what:self.action("view",h)))
        actions.extend([("AI 看对照",lambda:self.capture("ask")),("批注",lambda:self.capture("mark")),
                        ("存图",lambda:self.capture("save")),("全屏",a.fullscreen)])
        a.switch("view",self,actions)
        a.pair=self
        a.title(f"{self.path0.name}   ↔   {self.path1.name}    ·    Forma + F3D")
        a.status.set("正在本机读取两份文件。Esc 随时返回。")
        self.update_idletasks()
        self.launch("pair_view.py")
        self.deadline=time.monotonic()+175

    def action(self,what,*args):
        if not self.window:
            self.app.status.set("对照视图尚未准备好。")
            return
        if what=="swap" and self.mix.get():
            self.app.status.set("取消叠加后可以交换左右位置。")
            return
        self.send(what,*args)

    def available(self):
        def enable(btn,yes):
            btn.configure(state="normal" if yes else "disabled")
        ready=self.info is not None
        enable(self.syncbtn,ready and self.compatible and not self.mix.get())
        enable(self.centerbtn,ready and all(not s.get("flat") for s in self.info))
        enable(self.edgebtn,ready and any(not s.get("flat") for s in self.info))
        enable(self.mixbtn,ready and self.compatible)
        if ready:
            if self.mix.get():
                self.mixbox.pack(side="left",after=self.mixbtn)
            else:
                self.mixbox.pack_forget()

    def refresh(self):
        for i,description in enumerate(self.info):
            self.restore_number(i)
            self.footers[i].configure(text=brief(description))
            self.app.ui.hint.bind(self.footers[i],brief(description))
            if description.get("pages",0)>1 and not self.paging[i].winfo_manager():
                self.paging[i].pack(side="right",before=self.labels[i].master,padx=(3,0))
        if not self.compatible:
            tip="模型和图纸可分别操作"
        elif self.mix.get():
            tip="A 为橙色    B 为蓝色" if not self.info[0].get("flat") else "拖动滑块调节 B 的透明度"
        elif self.info[0].get("flat"):
            tip="左键平移    滚轮缩放"
        else:
            tip="左键旋转    右键平移    滚轮缩放"
        self.tip.configure(text=tip)
        if not self.app.reader:
            report=delta(self.info)
            if self.mix.get():
                report=("画面叠加，仅供目视检查    "+report).strip()
            if not report:
                if not self.compatible:
                    report="模型和图纸独立查看"
                elif not self.link.get():
                    report="两侧可以分别旋转、平移或缩放"
                elif self.info[0].get("flat"):
                    report="图纸按最长边对齐，仅用于目视核对"
                else:
                    report=("按外形中心" if self.center.get() else "按原坐标")+"对齐，网格尺寸仅供参考"
            self.app.status.set(report+"    ·    Esc 返回原图")

    def overlay(self):
        if not self.compatible:
            return
        if self.mix.get():
            self.link.set(True)
        self.action("overlay",self.mix.get())
        self.available()
        self.refresh()

    def change(self,_):
        if self.adjust_timer:
            self.after_cancel(self.adjust_timer)
        def apply():
            self.adjust_timer=None
            self.action("alpha",self.ratio.get()*.01)
        self.adjust_timer=self.after(24,apply)

    def restore_number(self,index):
        if self.info and "page" in self.info[index]:
            self.numbers[index].set(str(self.info[index]["page"]))

    def jump(self,index):
        if self.info and not self.latch:
            try:
                page=int(self.numbers[index].get())
            except ValueError:
                page=0
            info=self.info[index]
            if not 1<=page<=info["pages"]:
                self.app.status.set(f"页码应在 1 到 {info['pages']} 之间。")
                self.restore_number(index)
            elif page!=info["page"]:
                self.next_page(index,page-info["page"])
        return "break"

    def next_page(self,index,direction):
        if self.latch:
            return
        info=self.info[index]
        n=info["page"]+direction
        if 1<=n<=info["pages"]:
            self.latch=True
            self.action("page",index,n)
            self.app.status.set("正在读取第 "+str(n)+" 页…")

    def received(self,data):
        if data.get("ready"):
            self.window=int(data["window"])
            self.info=data["info"]
            self.compatible=data["compatible"]
            self.link.set(self.compatible)
            self.loading.place_forget()
            self.available()
            self.sync_size()
            self.refresh()
        elif data.get("updated"):
            self.version+=1
            if any(self.state.get(key)!=data[key] for key in ("linked","centered")):
                self.refresh()
            self.state=data
            for i,box in enumerate(self.headers):
                box.grid_configure(column=i^data["swapped"])
        elif "pages" in data:
            self.latch=False
            self.info=data["pages"]
            self.refresh()
        elif "key" in data:
            if data["key"]=="escape":
                self.app.escape()
            elif data["key"]=="space" and self.mixbtn.instate(["!disabled"]) and not self.app.reader:
                self.mixbtn.invoke()
            elif data["key"]=="f12":
                self.capture("save")
        elif "progress" in data:
            self.loading.configure(text=data["progress"])
            self.app.status.set(data["progress"])
        elif "warning" in data:
            self.latch=False
            for i in range(2):
                self.restore_number(i)
            self.app.status.set(data["warning"])
        elif "error" in data:
            self.fail(data["error"])
        elif "capture" in data:
            self.captured(data["capture"],data.get("ok"))

    def captured(self,name,ok):
        if name not in self.waiting:
            return
        what,timer=self.waiting.pop(name)
        self.after_cancel(timer)
        path=self.root/(name+".png")
        if not ok or not path.is_file():
            self.app.status.set("未能取得对照画面，请重试。")
            return
        if self.app.task or self.closed:
            return
        if what=="save":
            self.app.save_screenshot(path)
        elif what=="mark":
            self.app.markup_view(image=path)
        elif not self.app.reader:
            target=Path(self.app.reference_dir.name)/("对照画面-"+name+".png")
            try:
                path.rename(target)
            except OSError:
                self.app.status.set("临时图片保存失败，请检查磁盘空间。")
                return
            r=self.app.ask_drawing(images=[target],snapshot=target,pair_facts=pair_dimensions(self.info))
            if r:
                info=explain_prompt(self.info,self.state.get("overlay"),self.state.get("centered"),
                                    self.state.get("linked"),self.state.get("swapped"))
                r.fill(info)
                self.app.status.set("只附当前对照画面。可以先核对发送范围，点“提问”才发送。")

    def fail(self,message):
        self.stop()
        self.info=None
        self.available()
        self.loading.configure(text=message+"\n点“更换 B”重试，或返回原图。",wraplength=540)
        self.loading.place(relx=.5,rely=.5,anchor="center")
        self.app.status.set(message)

    def back(self):
        if self.app.task:
            self.app.status.set("请先完成或取消提问。")
            return
        a=self.app
        if not self.original or not self.original.is_file():
            a.ui.start()
            a.status.set("已退出对照，原文件未找到，打开其他文件即可继续。")
            return
        a.file=self.original
        a.load(self.original)

    def finish(self):
        if self.closed:
            return
        self.closed=True
        if self.adjust_timer:
            self.after_cancel(self.adjust_timer)
        self.stop()
        if self.app.pair is self:
            self.app.pair=None
        self.destroy()
        self.scratch.cleanup()
