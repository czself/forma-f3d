"""STEP 装配编辑器。位置草稿通过几何回读后才进入撤销历史。"""
import copy
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import layout_model as model
import layout_source as source_files
import layout_extra as extra
import mate_rules
from layout_extra_ui import ChangeDialog, InventoryDialog
from properties_panel import center_window, tree
from viewport import Viewport

# own datum, reference datum. Includes both canonic and mixed datums for AI edits.
ANCHORS = {"最小端": "min", "中心": "center", "最大端": "max"}
BIN = Path(__file__).resolve().parent
STEP = [("STEP 零件或子装配", "*.step *.stp *.STEP *.STP")]


class Layout(tk.Toplevel):
    def __init__(self, app, *, source=None, label=None, project=None):
        super().__init__(app)
        self.app = app
        self.transient(app)
        self.title("装配设计   ·   Forma + F3D")
        self.scratch = tempfile.TemporaryDirectory(prefix="forma-layout-")
        self.folder = Path(self.scratch.name)
        self.project = Path(project) if project else None
        self.parts = []
        self.report = {}
        self.selected = None
        self.modal = None
        self.solo = False
        self.model = None
        self.seq = 0
        self.saved = []
        self.back = []
        self.forward = []
        self.pending = None
        self.run = None
        self.after_id = None
        self.busy = False
        self.note = tk.StringVar(value="添加零件或子装配。可选 STEP、SolidWorks、板件、钣金和装配工程。")
        self.stats = tk.StringVar(value="装配预览")
        self.label = tk.StringVar()
        self.prompt = tk.StringVar()
        self.active_info = tk.StringVar(value="选中零件后可调整")
        self.attach_to = tk.StringVar()
        self.ref = [tk.StringVar() for _ in range(3)]
        self.own = [tk.StringVar() for _ in range(3)]
        self.other = [tk.StringVar() for _ in range(3)]
        self.offset = [tk.StringVar() for _ in range(3)]
        self.rotation = [tk.StringVar() for _ in range(3)]
        self.last_edit = None
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _:self.cancel() if self.run else self.close())
        for seq, fn in (("<Control-s>", self.save), ("<Control-z>", self.undo),
                        ("<Control-y>", self.redo), ("<Control-o>", self.add)):
            self.bind(seq, lambda e, call=fn: self.shortcut(e, call))
        center_window(self, app, 1160, 736)
        self.minsize(min(round(935*app.scale_ui), app.winfo_screenwidth()-42),
                     min(round(590*app.scale_ui), app.winfo_screenheight()-92))
        self.ui()
        self.display(None)
        self.update_idletasks()
        self.grab_set()
        if self.project:
            self.open_saved()
        elif source:
            self.add([Path(source)], label=label)

    def shortcut(self, event, action):
        if self.busy or (event.keysym in ("z", "y") and event.widget.winfo_class() == "TEntry"):
            return
        action()
        return "break"

    def ui(self):
        outer = ttk.Frame(self, padding=(14,10))
        outer.pack(fill="both", expand=True)
        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0,8))
        self.controls = {}
        for label, fn in (("＋ 添加零件", self.add), ("单独看", self.toggle_solo), ("替换原件", self.replace),
                          ("复制实例", self.duplicate), ("阵列", self.pattern), ("移除", self.remove)):
            btn = ttk.Button(top, text=label, command=fn, width=-1)
            btn.pack(side="left", padx=(0,4))
            self.controls[label] = btn
        for label, fn in (("导出 STEP", self.export), ("保存装配", self.save), ("检查装配", self.inspect),
                          ("明细表",self.inventory)):
            btn = ttk.Button(top, text=label, command=fn, width=-1,
                             style="Primary.TButton" if label=="保存装配" else "TButton")
            btn.pack(side="right", padx=(5,0))
            self.controls[label] = btn

        foot = ttk.Frame(outer)
        foot.pack(fill="x", side="bottom", pady=(8,0))
        self.exit = ttk.Button(foot, text="关闭", command=self.close, width=7)
        self.exit.pack(side="right")
        ttk.Label(foot, textvariable=self.note, anchor="w", foreground="#184778").pack(
            fill="x", side="left", expand=True, padx=(0,6))
        assistant = ttk.Frame(outer)
        assistant.pack(side="bottom", fill="x", pady=(9,0))
        ttk.Label(assistant, text="AI 定位", style="Heading.TLabel").pack(side="left", padx=(0,8))
        self.plan = ttk.Button(assistant, text="发送指令并预览", command=self.ask)
        self.plan.pack(side="right")
        self.input = ttk.Entry(assistant, textvariable=self.prompt)
        self.input.pack(side="left", fill="x", expand=True, padx=(0,8))
        self.input.bind("<Return>", lambda _: self.ask())
        self.plan_hint = tk.StringVar(self)
        ttk.Label(outer, textvariable=self.plan_hint,
                  foreground="#4e6481").pack(side="bottom", anchor="w", pady=(4,0))
        pane = ttk.Frame(outer)
        pane.pack(fill="both", expand=True)
        left = ttk.Frame(pane)
        left.pack(side="left", fill="y", padx=(0,14))
        right = ttk.Frame(pane)
        right.pack(side="right", fill="both", expand=True)
        title = ttk.Frame(right)
        title.pack(fill="x", pady=(0,7))
        for label,fn in (("重做", self.redo),("撤销", self.undo)):
            btn=ttk.Button(title,text=label,width=-1,command=fn)
            btn.pack(side="right",padx=(4,0))
            self.controls[label]=btn
        ttk.Button(title, text="适合窗口", width=-1, command=lambda:self.view.key("Return")).pack(side="right")
        ttk.Label(title, textvariable=self.stats, width=1, anchor="w", foreground="#23476a").pack(side="left",fill="x",expand=True)
        self.view = Viewport(right, self.note.set, self.folder)
        self.view.pack(fill="both", expand=True)
        self.empty = tk.Label(self.view, bg="#e7edf5", fg="#40546d", justify="center",
                              text="从一个零件开始\n\n点“＋ 添加零件”选择工程或实体文件。\n添加第二件后，试试“放到上方”。")
        self.empty.place(relx=.5, rely=.5, anchor="center")
        editor = ttk.Frame(left)
        editor.pack(side="bottom", fill="x", pady=(5,0))
        self.list = tree(left, [("order","编号",45),("name","零件或子装配",178),("size","外形尺寸 · mm",176)],
                         self.app.scale_ui)
        self.list.configure(selectmode="browse")
        self.list.bind("<<TreeviewSelect>>", self.select)
        self.list.bind("<Double-1>", self.double_click)
        self.list.bind("<Button-3>", self.context)
        self.list.bind("<Return>", lambda _:self.toggle_solo())
        self.list.bind("<Control-Return>", lambda _:self.open_original())
        line=ttk.Frame(editor)
        line.pack(fill="x",pady=(0,4))
        btn=ttk.Button(line,text="新窗口看原件",width=-1,command=self.open_original)
        btn.pack(side="right")
        self.controls["新窗口看原件"]=btn
        self.mate_button=ttk.Button(line,text="面配合",width=-5,command=self.mate,style="Primary.TButton")
        self.mate_button.pack(side="right",padx=(0,4))
        self.controls["面配合"]=self.mate_button
        ttk.Label(line,textvariable=self.active_info,width=1,foreground="#12467e").pack(side="left",fill="x",expand=True)
        labels = ttk.Frame(editor)
        labels.pack(fill="x")
        ttk.Label(labels, text="名称").pack(side="left")
        self.name = ttk.Entry(labels, textvariable=self.label)
        self.name.pack(side="left", fill="x", expand=True, padx=(10,0))
        self.name.bind("<Return>", lambda _:self.apply())
        grid = ttk.Frame(editor)
        grid.pack(fill="x", pady=4)
        self.refs = []
        self.rules = []
        self.fields = []
        for col, (word, factor) in enumerate(zip(("轴","偏移 mm","转角 °","参照编号","本件","参照件"), (0,2,2,1,2,2))):
            ttk.Label(grid, text=word).grid(row=0, column=col, sticky="w", padx=2, pady=(0,3))
            grid.columnconfigure(col, weight=factor)
        for n, axis in enumerate("XYZ"):
            ttk.Label(grid, text=axis).grid(row=n+1, column=0, sticky="w", padx=(2,6))
            for col, var in enumerate([self.offset[n], self.rotation[n]],1):
                f = ttk.Entry(grid, textvariable=var, width=7)
                f.grid(row=n+1, column=col, sticky="ew", padx=2, pady=2)
                f.bind("<Return>",lambda _:self.apply())
                self.fields.append(f)
            ref = ttk.Combobox(grid, textvariable=self.ref[n], state="readonly", width=6)
            ref.grid(row=n+1, column=3, sticky="ew", padx=2)
            ref.bind("<<ComboboxSelected>>", lambda e,i=n:self.refresh_rules(i))
            self.refs.append(ref)
            cells = []
            for col, var in enumerate([self.own[n], self.other[n]],4):
                item = ttk.Combobox(grid, textvariable=var, width=6, values=tuple(ANCHORS), state="readonly")
                item.grid(row=n+1, column=col, sticky="ew", padx=2)
                cells.append(item)
            self.rules.append(cells)
        self.explain = tk.StringVar(self)
        ttk.Label(editor,textvariable=self.explain,foreground="#53667c",width=1).pack(fill="x")
        quick = ttk.Frame(editor)
        quick.pack(fill="x", pady=(5,5))
        ttk.Label(quick,text="参照").pack(side="left")
        self.pick = ttk.Combobox(quick,textvariable=self.attach_to, state="readonly",width=5)
        self.pick.pack(side="left",padx=5)
        self.snap = []
        for i,label in enumerate(("放到右侧","放到后方","放到上方")):
            button = ttk.Button(quick,text=label, width=9,command=lambda axis=i:self.stack(axis))
            button.pack(side="left",fill="x",expand=True,padx=(3,0))
            self.snap.append(button)
        tools = ttk.Frame(editor)
        tools.pack(fill="x")
        self.reset = ttk.Button(tools,text="恢复原始位置",command=self.origin)
        self.reset.pack(side="left")
        self.discard = ttk.Button(tools,text="放弃输入",command=self.revert_fields)
        self.discard.pack(side="left",padx=5)
        self.apply_btn = ttk.Button(tools,text="应用位置",style="Primary.TButton",command=self.apply)
        self.apply_btn.pack(side="right")

    def update_state(self):
        for label, btn in self.controls.items():
            on = {"＋ 添加零件":True,"撤销":self.back,"重做":self.forward}.get(label, self.parts)
            btn.configure(state="normal" if on and not self.busy else "disabled")
        enabled = bool(self.parts) and not self.busy
        mated = self.is_mated()
        self.mate_button.configure(text="编辑配合" if mated else "面配合",
                                   state="normal" if enabled and self.selected else "disabled")
        self.reset.configure(text="解除配合" if mated else "恢复原始位置")
        self.apply_btn.configure(text="应用名称" if mated else "应用位置")
        for field in self.fields:
            field.configure(state="readonly" if mated else "normal" if enabled else "disabled")
        for btn in [self.name, self.reset, self.discard, self.apply_btn, self.plan, self.input]:
            btn.configure(state="normal" if enabled else "disabled")
        for idx in range(3):
            self.refresh_rules(idx)
        for btn in self.snap:
            btn.configure(state="normal" if enabled and self.selected and not mated else "disabled")
        self.pick.configure(state="readonly" if enabled and self.selected and not mated else "disabled")
        self.exit.configure(text="取消任务" if self.run else "关闭", command=self.cancel if self.run else self.close,
                            state="disabled" if self.busy and not self.run else "normal")
        self.title((self.project.name if self.project else "未命名装配") +
                   (" *" if self.parts!=self.saved else "") + "    ·    装配设计")

    def is_mated(self):
        return self.selected is not None and self.selected < len(self.parts) and "mates" in self.parts[self.selected]

    def refresh_rules(self, index):
        available = bool(self.selected) and not self.busy and not self.is_mated()
        self.refs[index].configure(state="readonly" if available else "disabled")
        for widget in self.rules[index]:
            widget.configure(state="readonly" if available and self.ref[index].get()!="自由" else "disabled")

    @staticmethod
    def size(values):
        return " × ".join(format(round(v,3),"g") for v in values)

    def display(self, selected):
        self.selected = None
        self.solo = False
        self.controls["单独看"].configure(text="单独看")
        self.list.delete(*self.list.get_children())
        if self.parts:
            for n, (p,b) in enumerate(zip(self.parts, self.report["components"])):
                name=("◇ " if "mates" in p else "")+p["name"]
                self.list.insert("", "end", iid=str(n), values=(n+1,name,self.size(b["size"])))
            self.stats.set(f"{len(self.parts)} 件   ·   {self.report['bodies']} 个实体   ·   "
                           f"{self.size(self.report['size'])} mm")
            self.empty.place_forget()
            self.view.open(self.model)
            self.fields_for(min(selected or 0,len(self.parts)-1))
            self.list.selection_set(str(self.selected))
            self.list.see(str(self.selected))
        else:
            self.view.stop()
            self.empty.place(relx=.5,rely=.5,anchor="center")
            self.stats.set("装配预览")
            self.fields_for(None)
        self.update_state()

    def raw_edit(self):
        return tuple(v.get() for v in [self.label, *self.offset, *self.rotation,
                                      *self.ref, *self.own, *self.other])

    def fields_for(self, index):
        self.selected = index
        p = self.parts[index] if index is not None else model.empty_pose(1,"")
        self.label.set(p["name"])
        if index is not None:
            dims = self.size(self.report["components"][index]["size"])
            self.active_info.set(f"编辑 {index+1} 号    ·    {dims} mm")
        else:
            self.active_info.set("选中零件后可调整")
        ids = [str(i+1) for i in range(index or 0)]
        self.pick.configure(values=ids)
        self.attach_to.set(ids[-1] if ids else "")
        keys = {v:k for k,v in ANCHORS.items()}
        example = "把 2 号放到 1 号正上方，间隔 5 毫米"
        if self.is_mated():
            offset = self.report["components"][index]["shift"]
            rotation = [round(v,6) or 0 for v in extra.effective_angles(p,self.report["components"][index])]
            count = len(p["mates"])
            self.explain.set(f"已设 {count} 项配合，上方显示实际位置。点“编辑配合”调整。")
            self.attach_to.set(str(p["mates"][0]["index"]))
            example = f"将 {index+1} 号的绕轴角设为 30 度"
            for n, rule in enumerate(p["mates"], 1):
                if rule["type"] in ("plane","center"):
                    example = f"把 {index+1} 号的第 {n} 项配合间距改为 5 毫米"
                    break
        else:
            offset, rotation = p["offset"], p["rotation"]
            self.explain.set("从第 2 件开始，可点“面配合”贴合或同轴。")
        self.plan_hint.set(f"例如“{example}”。发送指令、编号、尺寸、位置与配合参数，不发送文件。")
        for i, rule in enumerate(p["align"]):
            self.offset[i].set(str(offset[i]))
            self.rotation[i].set(str(rotation[i]))
            self.refs[i].configure(values=["自由",*ids])
            if self.is_mated():
                self.ref[i].set("配合")
                self.own[i].set("—")
                self.other[i].set("—")
            else:
                self.ref[i].set(str(rule["index"]) if rule else "自由")
                self.own[i].set(keys[rule["own"]] if rule else "中心")
                self.other[i].set(keys[rule["other"]] if rule else "中心")
        self.last_edit = self.raw_edit()
        self.update_state()

    def available(self):
        if self.busy:
            return False
        if self.last_edit != self.raw_edit():
            label = self.apply_btn["text"]
            self.note.set(f"输入还未生效，请点“{label}”或“放弃输入”。")
            return False
        return True

    def select(self,_=None):
        values = self.list.selection()
        if not values:
            return
        index = int(values[0])
        if index == self.selected:
            return
        if not self.available():
            if self.selected is not None:
                self.list.selection_set(str(self.selected))
            return
        self.fields_for(index)
        if self.solo:
            self.preview_source()

    def double_click(self,event):
        row=self.list.identify_row(event.y)
        if row and self.available():
            self.list.selection_set(row)
            self.fields_for(int(row))
            self.toggle_solo()
        return "break"

    def context(self,event):
        row=self.list.identify_row(event.y)
        if not row or not self.available():
            return "break"
        self.list.selection_set(row)
        self.select()
        menu=tk.Menu(self,tearoff=False)
        for key in ("单独看","新窗口看原件","面配合","替换原件","复制实例","阵列","明细表","移除"):
            button=self.controls[key]
            menu.add_command(label=button["text"],command=button.invoke,
                             state="disabled" if button.instate(["disabled"]) else "normal")
        def restore():
            menu.destroy()
            if not self.modal:
                self.grab_set()
        # tk_popup returns while the menu is still on screen under X11.
        menu.bind("<Unmap>",lambda _:self.after_idle(restore))
        menu.tk_popup(event.x_root,event.y_root)
        return "break"

    def locate(self,index,*,solo=False):
        if not self.available() or not 0<=index<len(self.parts):
            return
        self.list.selection_set(str(index))
        self.list.focus(str(index))
        self.list.see(str(index))
        self.fields_for(index)
        if solo:
            self.preview_source()
        else:
            if self.solo:
                self.toggle_solo()
            self.note.set(f"已选中第 {index+1} 件。双击可单独查看原件。")

    def preview_source(self):
        asset=self.parts[self.selected]["asset"]
        path=model.asset_path(self.folder,asset)
        if not path.is_file():
            self.note.set("未找到原件。请重新打开工程。")
            return
        self.solo=True
        self.controls["单独看"].configure(text="看装配")
        self.view.open(path)
        self.stats.set(f"原件 {asset}    ·    {self.selected+1} 号    ·    原始坐标")
        self.note.set("只显示工程中的 STEP 原件。选择其他行可切换，点“看装配”返回。")

    def toggle_solo(self):
        if self.selected is None or not self.available():
            return
        if not self.solo:
            self.preview_source()
        else:
            self.solo=False
            self.controls["单独看"].configure(text="单独看")
            self.stats.set(f"{len(self.parts)} 件   ·   {self.report['bodies']} 个实体   ·   "
                           f"{self.size(self.report['size'])} mm")
            self.view.open(self.model)
            self.note.set("已返回当前装配。")

    def open_original(self):
        if self.selected is None or self.busy:
            return
        part=self.parts[self.selected]
        script=BIN/"forma-f3d-studio.py"
        # Use the same inherited file descriptor as the independent STEP viewer.
        try:
            title=f"所选部件-{self.selected+1}-{part['name'][:40]}.step"
            with model.asset_path(self.folder,part["asset"]).open("rb") as src:
                child=subprocess.Popen([sys.executable,script,"--step-stdin",title],stdin=src,start_new_session=True)
            self.app.browser._watch(child,"原件独立窗口")
            self.note.set("已在新窗口打开 STEP 原件，修改后可另存。原装配保持不变。")
        except OSError as error:
            self.note.set(f"打开原件失败。{error}")

    def mate(self):
        if not self.selected or not self.available() or self.modal:
            return
        from mate_panel import MateDialog
        self.modal=MateDialog(self)

    def pattern(self):
        if self.selected is None or not self.available() or self.modal:
            return
        if len(self.parts)>=model.MAX_ITEMS:
            self.note.set("当前已放满 128 个实例，无法再阵列。")
            return
        self.modal=ChangeDialog(self)

    def replace(self):
        if self.selected is None or not self.available() or self.modal:
            return
        try:
            mate_rules.protect_replacement(self.parts, {self.selected + 1})
        except ValueError as error:
            self.note.set(str(error))
            return
        self.modal=ChangeDialog(self,replace=True)

    def inventory(self):
        if self.parts and self.available() and not self.modal:
            self.modal=InventoryDialog(self)

    def revert_fields(self):
        self.fields_for(self.selected)
        self.note.set("已恢复上次应用的位置。可拖动旋转，滚轮缩放。")

    def read_fields(self):
        updated = copy.deepcopy(self.parts)
        part = updated[self.selected]
        part["name"] = self.label.get().strip()
        if "mates" in part:
            return model.checked(updated)
        try:
            part["offset"] = [float(v.get()) for v in self.offset]
            part["rotation"] = [float(v.get()) for v in self.rotation]
        except ValueError:
            raise ValueError("请在偏移和转角里输入数字。") from None
        part["align"] = [None if v.get()=="自由" else {
            "index":int(v.get()),"own":ANCHORS[self.own[i].get()],"other":ANCHORS[self.other[i].get()]}
            for i,v in enumerate(self.ref)]
        return model.checked(updated)

    def apply(self):
        if self.selected is None or self.busy:
            return
        try:
            self.rebuild(self.read_fields(), self.selected)
        except ValueError as error:
            self.note.set(str(error))

    def stack(self, axis):
        if not self.selected or self.busy:
            return
        try:
            proposed = model.attach(self.read_fields(),self.selected,int(self.attach_to.get())-1,axis)
            self.rebuild(proposed,self.selected)
        except ValueError as error:
            self.note.set(str(error))

    def origin(self):
        if self.busy or self.selected is None:
            return
        if self.is_mated():
            if self.available():
                try:
                    proposed = extra.detached(self.parts,self.report,self.selected)
                except ValueError as error:
                    self.note.set(str(error))
                    return
                self.rebuild(proposed,self.selected,action="detach")
            return
        proposed = copy.deepcopy(self.parts)
        p = proposed[self.selected]
        proposed[self.selected] = model.empty_pose(p["asset"],p["name"])
        self.rebuild(proposed,self.selected)

    def duplicate(self):
        if self.selected is None or not self.available():
            return
        try:
            proposed = copy.deepcopy(self.parts)
            p = (extra.detached(self.parts,self.report,self.selected)[self.selected]
                 if self.is_mated() else copy.deepcopy(self.parts[self.selected]))
            p["name"] = p["name"][:75]+" 副本"
            proposed.append(p)
            self.rebuild(model.attach(proposed,len(proposed)-1,self.selected,0),len(proposed)-1)
        except ValueError as error:
            self.note.set(str(error))

    def remove(self):
        if self.selected is None or not self.available():
            return
        try:
            self.rebuild(model.remove(self.parts,self.selected),max(0,self.selected-1))
        except ValueError as error:
            self.note.set(str(error))

    def undo(self):
        if self.back and self.available():
            self.rebuild(*self.back[-1],action="undo")

    def redo(self):
        if self.forward and self.available():
            self.rebuild(*self.forward[-1],action="redo")

    def open_saved(self):
        def opened(parts):
            self.rebuild(parts,0,action="open")
        self.worker("正在核对工程和原件…",lambda:model.unpack(self.project,self.folder),opened)

    def add(self, paths=None, *, label=None):
        if not self.available():
            return
        paths = list(paths or filedialog.askopenfilenames(parent=self,title="选择零件或子装配，可多选",filetypes=source_files.FILTERS))
        if not paths:
            return
        if len(self.parts)+len(paths)>model.MAX_ITEMS:
            self.note.set("每个装配最多可放 128 个实例。")
            return
        proposed=copy.deepcopy(self.parts)
        free=[i for i in range(1,model.MAX_ITEMS+1) if not model.asset_path(self.folder,i).exists()]
        if len(free)<len(paths):
            self.note.set("原件和撤销历史已占满可用位置，请保存后重新打开。")
            return
        batch=[]
        try:
            for asset,path in zip(free,paths):
                src=Path(path)
                config=source_files.choose_config(self,src)
                if config is False:
                    return
                name="".join(c for c in label if c.isprintable() and c not in "/\\").strip() if label else ""
                proposed.append(model.empty_pose(asset,name[:80] or source_files.instance_name(src,config)))
                batch.append(dict(path=str(src.absolute()),asset=asset,configuration=config))
        except (OSError,ValueError,OverflowError,RecursionError) as error:
            self.note.set(str(error)[:130])
            return
        self.load_sources(batch,lambda:self.rebuild(proposed,len(proposed)-1,action="add"))

    def load_sources(self,batch,done):
        if all(Path(row["path"]).suffix.lower() in (".step",".stp") for row in batch):
            def copy_step():
                added=[]
                try:
                    for item in batch:
                        added.append(model.copy_source(self.folder,Path(item["path"]),item["asset"]))
                except Exception:
                    for target in added:
                        target.unlink(missing_ok=True)
                    raise
            return self.worker("正在复制 STEP，原件保持不变…",copy_step,lambda _:done())
        def after_read(text):
            if json.loads(text)["count"]!=len(batch):
                raise ValueError("新原件没有全部读入，保留上一次装配。")
            done()
        self.execute([sys.executable,BIN/"layout_source.py"],batch,
                     f"正在本机读取 {len(batch)} 件并核对实体。可随时取消…",after_read,seconds=180)

    def collect(self):
        # Preserve input copies for all undo and redo versions, including a temporarily removed part.
        keep = {p["asset"] for parts,_ in self.back+self.forward+[(self.parts,None)] for p in parts}
        for f in self.folder.glob("source-*.step"):
            if int(f.stem.split("-")[1]) not in keep:
                f.unlink(missing_ok=True)

    def rebuild(self, proposed, selected, action="apply", *, preview=None):
        if self.busy:
            return
        if proposed == self.parts:
            self.fields_for(selected)
            self.note.set("位置没有变化。")
            return
        if proposed:
            try:
                model.checked(proposed)
            except ValueError as error:
                self.note.set(str(error))
                self.collect()
                return
        if preview:
            path,verified=preview
        else:
            self.seq += 1
            path = self.folder / f"assembly-{self.seq}.step" if proposed else None
        def commit(report):
            if proposed:
                mate_rules.check_report(proposed,report)
            snapshot = (self.parts,self.selected)
            if action == "open":
                self.saved = copy.deepcopy(proposed)
            elif action == "redo":
                self.forward.pop()
                self.back.append(snapshot)
            elif action == "undo":
                self.back.pop()
                self.forward.append(snapshot)
            else:
                self.back.append(snapshot)
                self.forward.clear()
            self.back = self.back[-40:]
            old = self.model
            self.parts = proposed
            self.model = path
            self.report = report
            self.display(selected)
            if old:
                old.unlink(missing_ok=True)
            self.collect()
            if not proposed:
                self.note.set("已移除全部零件，可撤销。")
            elif action=="open":
                self.app.browser.remember(self.project)
                self.note.set("已核对装配。可修改定位关系或在下方输入 AI 指令。")
            elif action=="add":
                self.note.set("已按原坐标放入。若零件重叠，可选参照后点“放到上方”。")
            elif action=="ai":
                self.note.set("AI 定位已预览，请核对位置与干涉。可撤销，尚未保存。")
            elif action=="mate":
                self.note.set("已应用面配合。移动参照件会自动重算，点“检查装配”可核对干涉。")
            elif action=="detach":
                self.note.set("已解除该件的全部面配合，保留当前位置。Ctrl + Z 可撤销。")
            elif action=="replace":
                self.note.set("已替换原件并按既有定位关系重算。Ctrl + Z 可撤销。")
            elif action=="array":
                self.note.set("已建立独立副本，共用原件。可单独编辑位置或 Ctrl + Z 撤销本次阵列。")
            else:
                self.note.set("已核对实体数和体积。选中一行可改位置，Ctrl + Z 撤销。")
        if preview:
            commit(verified)
            return
        if not proposed:
            commit({})
            return
        poses = [{k:v for k,v in p.items() if k!="name"} for p in proposed]
        self.pending = path
        self.execute([model.TOOL,"assemble",path], poses, "正在放置零件并核对实体…",
                     lambda text:commit(json.loads(text)), seconds=150)

    def ask(self):
        if not self.parts or not self.available():
            return
        instruction = self.prompt.get().strip()
        if not instruction or len(instruction)>2800:
            self.note.set("请填写 1 到 2800 字的定位指令。")
            return
        try:
            env = self.app.model_settings.environment()
        except ValueError as error:
            self.note.set(str(error))
            return
        command = ["node",BIN/"layout-ai.mjs"]
        if self.app.model_settings.source=="cc" and not env.get("FORMA_AI_COMMAND"):
            command = [sys.executable,BIN/"forma-f3d-cc-switch.py","ask-layout"]
        def received(text):
            try:
                proposed = model.apply_plan(self.parts,model.read_plan(text))
            except ValueError as error:
                self.note.set(str(error) if "配合" in str(error) else "定位方案无效，请按编号说明位置与方向。")
                return
            moved = [i for i,(p,q) in enumerate(zip(proposed,self.parts)) if p!=q]
            self.rebuild(proposed,moved[0] if moved else self.selected,action="ai")
        self.execute(command,{"instruction":instruction,"selection":self.selected+1,
                    "components":model.ai_context(self.parts,self.report)},
                    "AI 正在根据尺寸和编号生成定位方案…",received,seconds=200,env=env,ai=True)

    def inspect(self):
        if not self.parts or not self.available():
            return
        if self.report["bodies"]<2:
            self.note.set("干涉检查至少需要两个实体。")
            return
        ids = list(range(1,self.report["bodies"]+1))
        self.execute([model.TOOL,"collisions",self.model],{"ids":ids,"limit":0},
                     "检查当前装配中的干涉和接触…",lambda text:self.scan(json.loads(text)),seconds=100)

    def scan(self, report):
        from clearances import summary, LABEL, ORDER, report_csv
        status = summary(report)
        self.note.set(status)
        box = tk.Toplevel(self)
        box.title("干涉与接触   ·   当前装配")
        box.transient(self)
        center_window(box, self.app, 720, 446)
        box.grab_set()
        self.check_window = box
        def close():
            box.destroy()
            self.grab_set()
        def export():
            name = filedialog.asksaveasfilename(parent=box,title="保存检查结果",defaultextension=".csv",
                                                filetypes=[("CSV 表格","*.csv")])
            if not name:
                return
            try:
                report_csv(model.output_ok(name,(".csv",)),report,{i:f"实体 {i}" for i in report["ids"]})
                self.note.set("已保存检查表。")
            except (OSError,ValueError) as error:
                messagebox.showerror("无法保存",str(error),parent=box)
        box.protocol("WM_DELETE_WINDOW",close)
        box.bind("<Escape>",lambda _:close())
        pad = ttk.Frame(box,padding=16)
        pad.pack(fill="both",expand=True)
        ttk.Label(pad,text=status,foreground="#12467e").pack(anchor="w",pady=(0,6))
        ttk.Label(pad,text="编号按导出 STEP 中的实体排列。一个零件可能包含多个实体。").pack(anchor="w",pady=(0,9))
        foot = ttk.Frame(pad)
        foot.pack(side="bottom",fill="x",pady=(8,0))
        ttk.Button(foot,text="关闭",command=close).pack(side="right")
        ttk.Button(foot,text="保存 CSV",command=export).pack(side="right",padx=6)
        grid = tree(pad,[("a","实体 A",92),("b","实体 B",92),("type","关系",108),
                         ("volume","干涉体积 mm³",162),("distance","间距 mm",108)],self.app.scale_ui)
        for p in sorted(report["pairs"],key=lambda p:ORDER[p["status"]]):
            grid.insert("","end",values=(p["i"],p["j"],LABEL[p["status"]],p.get("overlap","—"),p.get("distance","—")))
        self.scan_result = report

    def save(self):
        if not self.parts or not self.available():
            return
        path = filedialog.asksaveasfilename(parent=self, title="另存装配工程，含 STEP 原件",
            initialfile=(self.project.stem+"-副本" if self.project else "装配")+".ffasm",
            filetypes=[("可编辑装配工程","*.ffasm")],defaultextension=".ffasm")
        if not path:
            return
        def done(target):
            self.project = target
            self.app.browser.remember(target)
            self.saved = copy.deepcopy(self.parts)
            self.note.set(f"已保存 {target.name}，可直接重新打开。")
            self.update_state()
        self.worker("正在保存原件和定位关系…",lambda:model.pack(self.folder,self.parts,path),done)

    def export(self):
        if not self.parts or not self.available():
            return
        name = self.project.stem if self.project else "装配"
        path = filedialog.asksaveasfilename(parent=self,title="另存 STEP 装配体",
                    initialfile=name+".step",defaultextension=".step",filetypes=STEP)
        if path:
            self.worker("正在另存实体…",lambda:model.export(self.model,path),
                        lambda target:self.note.set(f"已导出 {target.name}。如需保留对齐关系，请再点“保存装配”。"))

    def worker(self, status, call, done):
        messages = queue.SimpleQueue()
        self.busy = True
        self.update_state()
        self.note.set(status)
        def work():
            try:
                messages.put((True,call()))
            except Exception as exc:
                messages.put((False,exc))
        def poll():
            self.after_id = None
            try:
                ok, result = messages.get_nowait()
            except queue.Empty:
                self.after_id = self.after(75,poll)
                return
            self.busy = False
            self.update_state()
            if not ok:
                self.note.set(str(result)[:130])
                return
            done(result)
        threading.Thread(target=work,daemon=True).start()
        self.after_id = self.after(60,poll)

    def execute(self, args, data, status, done, *, seconds, env=None, ai=False):
        self.stdout_log = tempfile.TemporaryFile()
        self.stderr_log = tempfile.TemporaryFile()
        self.note.set(status)
        self.busy = True
        if env is None:
            env = os.environ.copy()
            env.pop("OPENAI_API_KEY",None)
            env.pop("FORMA_AI_COMMAND",None)
        try:
            with tempfile.TemporaryFile() as src:
                src.write(json.dumps(data,ensure_ascii=False,allow_nan=False).encode())
                src.seek(0)
                self.run = subprocess.Popen(args,stdin=src,stdout=self.stdout_log,stderr=self.stderr_log,
                     cwd=self.folder,env=env,start_new_session=True)
        except (OSError,ValueError):
            self.end_job()
            self.note.set("无法启动，请检查本机几何工具或 AI 设置。")
            return
        self.update_state()
        deadline = time.monotonic()+seconds
        def poll():
            self.after_id = None
            if self.run.poll() is None:
                if time.monotonic()>deadline:
                    self.cancel("已超时，保留上一次装配。")
                else:
                    self.after_id = self.after(90,poll)
                return
            code = self.run.returncode
            log = self.stderr_log if code else self.stdout_log
            log.seek(0)
            text = log.read(4*model.MB).decode(errors="replace").strip()
            if code:
                self.end_job()
                self.note.set("未获得 AI 定位方案，请检查模型设置或重试。" if ai else
                              (text.splitlines()[-1][:112] if text else "计算未通过，保留上一次装配。"))
                return
            path = self.pending
            self.pending = None
            self.end_job(keep=True)
            try:
                done(text)
            except (ValueError,OSError,KeyError,RecursionError,TypeError) as error:
                if path and path!=self.model:
                    path.unlink(missing_ok=True)
                self.collect()
                self.note.set("AI 定位方案无效，请按编号说明位置与方向。" if ai else str(error)[:112])
        self.after_id = self.after(50,poll)

    def end_job(self, keep=False):
        self.stdout_log.close()
        self.stderr_log.close()
        self.run = None
        self.busy = False
        if not keep:
            if self.pending:
                self.pending.unlink(missing_ok=True)
                self.pending = None
            self.collect()
        self.update_state()

    def cancel(self, message="已取消，保留上一次装配。"):
        if self.run is None:
            return
        if self.after_id:
            self.after_cancel(self.after_id)
            self.after_id = None
        if self.run.poll() is None:
            try:
                os.killpg(self.run.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.run.wait()
        self.end_job()
        self.note.set(message)

    def close(self):
        if self.modal:
            self.modal.close()
            return
        if self.busy and self.run is None:
            self.note.set("正在读写文件，完成后即可关闭。")
            return
        if (self.parts!=self.saved or self.last_edit!=self.raw_edit() or self.busy):
            if not messagebox.askyesno("关闭装配","有未保存的更改或进行中的任务，仍要关闭吗？",
                                        parent=self,default="no"):
                return
        self.cancel()
        self.view.stop()
        self.grab_release()
        self.destroy()
        self.scratch.cleanup()
