"""在一张表里调整零件尺寸并预览各个配置。"""
import json
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk,filedialog

from geometry_job import Job
from part_configs import FIELDS,update,remove,variants
from properties_panel import center_window,tree
from sketch import Sketch


class ConfigPanel(tk.Toplevel):
    def __init__(self,panel):
        super().__init__(panel.app)
        self.transient(panel.app)
        self.app=panel.app
        self.panel=panel
        self.part=panel.part
        self.index=None
        self.title("尺寸配置")
        center_window(self,self.app,985,620)
        self.job=Job(self,self.done,self.failed)
        self.temp=None
        self.note=tk.StringVar()
        self.title_text=tk.StringVar()
        self.pending=False
        self.locked=False
        self.fields={}
        body=ttk.Frame(self,padding=(14,12))
        body.pack(fill="both",expand=True)
        top=ttk.Frame(body)
        top.pack(fill="x",pady=(0,8))
        ttk.Label(top,text="尺寸配置",style="Heading.TLabel").pack(side="left")
        ttk.Label(top,text="共用草图和孔位约束    ·    mm",foreground="#495f78").pack(side="left",padx=10)
        self.ok=ttk.Button(top,text="使用此配置",command=self.accept,style="Primary.TButton")
        self.ok.pack(side="right")
        self.cancel_button=ttk.Button(top,text="取消",command=self.close)
        self.cancel_button.pack(side="right",padx=6)
        self.export_button=ttk.Button(top,text="批量导出",command=self.choose)
        self.export_button.pack(side="right")
        ttk.Label(body,textvariable=self.note,foreground="#235691",wraplength=round(913*self.app.scale_ui)).pack(
            side="bottom",fill="x",pady=(7,0))
        left=ttk.Frame(body,width=round(409*self.app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,14))
        left.pack_propagate(False)
        ttk.Label(left,text="点一行预览该配置，双击采用。",foreground="#405f81").pack(anchor="w",pady=(0,4))
        self.table=tree(left,[("name","名称",144),("w","长 / 直径",86),("h","宽",76),("d","厚",75)],self.app.scale_ui)
        self.table.configure(selectmode="browse")
        self.table.bind("<<TreeviewSelect>>",self.select)
        self.table.bind("<Double-Button-1>",self.double)
        fields=ttk.Frame(left)
        fields.pack(fill="x",pady=(9,5))
        for i,(k,label) in enumerate({"name":"名称",**FIELDS}.items()):
            if self.part.profile=="circle" and k in ("height","corner"):
                continue
            row=ttk.Frame(fields)
            row.pack(fill="x",pady=2)
            ttk.Label(row,text=label,width=14).pack(side="left")
            var=self.fields[k]=tk.StringVar()
            var.trace_add("write",self.change)
            widget=ttk.Entry(row,textvariable=var)
            widget.pack(side="right",fill="x",expand=True)
            widget.bind("<Return>",lambda e:self.apply())
        row=ttk.Frame(left)
        row.pack(fill="x",pady=(3,0))
        self.commands=[]
        for label,fn in [("更新当前",self.apply),("另存为新配置",lambda:self.apply(True)),("移除",self.remove)]:
            b=ttk.Button(row,text=label,command=fn,width=-6)
            b.pack(side="left",fill="x",expand=True,padx=(0,4))
            self.commands.append(b)
        right=ttk.Frame(body)
        right.pack(fill="both",expand=True)
        ttk.Label(right,textvariable=self.title_text,foreground="#1451a2").pack(anchor="w",pady=(0,4))
        self.preview=Sketch(right,self)
        self.preview.pack(fill="both",expand=True)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.grab_set()
        self.show()

    def change(self,*_):
        if not self.locked and self.initial:
            self.pending={k:v.get() for k,v in self.fields.items()}!=self.initial
            if self.pending:
                self.note.set("输入新名称后点「另存为新配置」可保留原尺寸。按回车更新当前配置。")
            else:
                self.note.set("共享草图约束。修改孔或约束会影响全部配置。")

    def show(self):
        self.locked=True
        self.table.delete(*self.table.get_children())
        self.rows=sorted(variants(self.part),key=lambda p:p["name"].casefold())
        for i,r in enumerate(self.rows):
            self.table.insert("","end",iid=str(i),values=(r["name"],f"{r['width']:g}",
                 "—" if self.part.profile=="circle" else f"{r['height']:g}",f"{r['depth']:g}"))
            if self.part.active==r["name"]:
                self.current=str(i)
        self.table.selection_set(self.current)
        self.table.see(self.current)
        self.table.focus(self.current)
        row=self.part.configuration()
        for k,var in self.fields.items():
            var.set(row[k] if k=="name" else str(row[k]))
        self.initial={k:v.get() for k,v in self.fields.items()}
        self.pending=False
        self.title_text.set(f"{self.part.active}    ·    {len(self.part.holes)} 个孔槽    ·    {len(self.part.constraints)} 条约束")
        self.commands[-1].state(["!disabled" if len(self.rows)>1 else "disabled"])
        self.preview.draw()
        self.note.set("输入新名称和尺寸，点「另存为新配置」。使用后按 Ctrl + S，所有配置保存在同一份 .fpart。")
        self.locked=False

    def select(self,_=None):
        selection=self.table.selection()
        if self.locked or not selection or selection[0]==self.current:
            return
        if self.pending or self.job.proc:
            self.table.selection_set(self.current)
            if self.pending:
                self.note.set("请先更新尺寸或另存为新配置。")
            return
        self.part=self.part.select_config(self.rows[int(selection[0])]["name"])
        self.show()

    def double(self,e):
        i=self.table.identify_row(e.y)
        if i and i==self.current and not self.pending:
            self.accept()
        return "break"

    def apply(self,add=False):
        if self.job.proc:
            return False
        try:
            name=self.fields["name"].get().strip()
            data={k:float(v.get()) for k,v in self.fields.items() if k!="name"}
            self.part=update(self.part,dict(data,name=name),add=add)
        except ValueError as e:
            self.note.set(str(e) if not str(e).isascii() else "请填写有效数字。")
            return False
        self.show()
        return True

    def remove(self):
        if self.job.proc:
            return
        if self.pending:
            self.note.set("请先更新尺寸或恢复原输入。")
            return
        self.part=remove(self.part)
        self.show()

    def ready(self):
        if self.job.proc:
            return False
        if self.pending:
            self.note.set("请先点「更新当前」或「另存为新配置」，再继续。")
            return False
        return True

    def accept(self):
        if self.ready() and self.panel.commit(self.part,selection=self.panel.selected):
            self.destroy()

    def choose(self):
        if not self.ready():
            return
        folder=filedialog.askdirectory(parent=self,title="选择输出位置，自动创建独立的尺寸配置文件夹")
        if folder:
            self.export(Path(folder))

    def export(self,folder):
        if not self.ready():
            return
        try:
            self.temp=tempfile.TemporaryDirectory(prefix=".forma-sizes-",dir=folder)
            source=Path(__file__).with_name("part_configs.py")
            self.job.run(["/usr/bin/python3",source,self.temp.name],json.loads(self.part.dumps()),timeout=160)
            self.note.set(f"正在生成 {len(self.rows)} 个配置的 STEP、孔位尺寸图 PDF、DXF 和零件副本…")
            self.controls(True)
        except (OSError,ValueError) as e:
            self.failed(str(e))

    def controls(self,active):
        for b in [self.ok,self.export_button,*self.commands]:
            b.state(["disabled" if active else "!disabled"])
        self.commands[-1].state(["disabled" if active or len(self.rows)<2 else "!disabled"])
        self.cancel_button.configure(text="停止导出" if active else "取消")

    def done(self,text):
        info=json.loads(text)
        src=Path(self.temp.name)
        dest=Path(tempfile.mkdtemp(prefix="尺寸配置-",dir=src.parent))
        try:
            src.replace(dest)
        except OSError:
            dest.rmdir()
            raise
        self.temp.cleanup()
        self.temp=None
        self.controls(False)
        self.note.set(f"已生成 {info['count']} 个配置、{info['files']} 个文件    {dest}")

    def failed(self,message):
        if self.temp:
            self.temp.cleanup()
            self.temp=None
        self.controls(False)
        self.note.set(message)

    def close(self):
        if self.job.proc:
            self.job.stop()
            self.failed("已停止导出，保留当前配置。")
            return
        self.destroy()
