"""Shared list, local snapshots and exports for STEP and sheet dimensions."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog,messagebox,ttk

from dim_draw import save_csv
from dimensions import History, Store, STALE


def enable(button,allowed):
    button.state(["!disabled" if allowed else "disabled"])


class Panel(ttk.Frame):
    def __init__(self,parent,owner):
        super().__init__(parent)
        self.owner=owner
        self.h=owner.history
        self.caption=tk.StringVar()
        head=ttk.Frame(self)
        head.pack(fill="x",pady=(0,3))
        ttk.Label(head,textvariable=self.caption,font=("Sans",10,"bold"),foreground="#173454").pack(side="left")
        self.keep=ttk.Button(head,text="记住标注",width=-5,command=owner.remember)
        self.keep.pack(side="right")
        outputs=ttk.Frame(self)
        outputs.pack(side="bottom",fill="x",pady=(4,0))
        self.png=ttk.Button(outputs,text="存标注图",width=-5,command=owner.save_png,style="Primary.TButton")
        self.png.pack(side="left",fill="x",expand=True)
        self.csv=ttk.Button(outputs,text="导出 CSV",width=-5,command=owner.save_csv)
        self.csv.pack(side="right",fill="x",expand=True,padx=(4,0))
        editing=ttk.Frame(self)
        editing.pack(side="bottom",fill="x",pady=(4,0))
        self.buttons={}
        for label,action in [("撤销","undo"),("重做","redo"),("删除","delete"),("清空","clear")]:
            button=ttk.Button(editing,text=label,width=-3,command=lambda a=action:owner.change(a))
            button.pack(side="left",padx=(0 if action=="undo" else 3,0),fill="x",expand=True)
            self.buttons[action]=button
        self.listbox=box=tk.Listbox(self,height=3,width=1,exportselection=False,activestyle="none",
                font=("Sans",10),bg="white",fg="#173454",selectbackground="#dcecff",selectforeground="#1257b6",
                borderwidth=0,highlightthickness=1,highlightbackground="#cfdeef")
        scroll=ttk.Scrollbar(self,command=box.yview)
        scroll.pack(side="right",fill="y")
        box.configure(yscrollcommand=scroll.set)
        box.pack(fill="both",expand=True)
        box.bind("<<ListboxSelect>>",self.choose)
        box.bind("<Delete>",lambda _:owner.change("delete"))

    def choose(self,_):
        choices=self.listbox.curselection()
        if choices and choices[0]<len(self.h.rows) and choices[0]!=self.h.active:
            self.h.select(choices[0])
            self.owner.update_reading()

    def refresh(self):
        h=self.h
        self.caption.set(f"测量记录   {len(h.rows)}")
        box=self.listbox
        box.delete(0,"end")
        for n,pair in enumerate(h.rows,1):
            box.insert("end",f"  {n:02d}     {h.caption(pair)}")
        if h.active is not None:
            box.selection_set(h.active)
            box.activate(h.active)
            box.see(h.active)
        enable(self.buttons["undo"],h.past or h.draft)
        enable(self.buttons["redo"],h.future)
        enable(self.buttons["delete"],h.active is not None)
        enable(self.buttons["clear"],h.rows or h.draft)
        enable(self.png,h.rows)
        enable(self.csv,h.rows)
        store=self.owner.store
        enable(self.keep,store and (h.rows or h.calibration or store.previous))
        self.keep.configure(text="记住标注" if h.rows or h.calibration or not store or not store.previous else "移除记录")


class Measuring:
    def connect(self,source,size=None,default=None,context=None):
        self.history=History(size,default)
        self.source=Path(source)
        self.store=None
        self.start_note=""
        try:
            if self.source.is_relative_to(self.app.reference_dir.name):
                self.start_note="临时预览支持存图和导出，另存原件后可记住标注。"
                return
            self.store=Store(source,context)
            if self.store.load(self.history):
                self.start_note=f"已恢复本机的 {len(self.history.rows)} 条标注。"
        except (OSError,ValueError,RuntimeError,RecursionError) as exc:
            self.start_note="未加载标注。"+str(exc)[:120]

    def current(self):
        if self.store:
            self.store.current()

    def fresh(self):
        try:
            self.current()
            return True
        except (ValueError,OSError):
            self.app.status.set(STALE)
            return False

    def remember(self):
        if not self.store:
            self.app.status.set("临时文件请使用“存标注图”或“导出 CSV”。")
            return
        try:
            self.current()
            if (self.store.previous and not self.history.rows and not self.history.calibration
                    and not messagebox.askyesno("移除记录","移除这份文件在本机记住的标注？原文件不受影响。",
                                               parent=self.app,default="no")):
                return
            self.store.save(self.history)
        except (OSError,ValueError,RecursionError,RuntimeError) as exc:
            self.app.status.set("保存标注失败。"+str(exc)[:135])
            return
        self.tools.refresh()
        self.app.status.set(("已记住完成的标注。下次打开同一文件进入测量可恢复。" if self.store.previous
                             else "已移除本机记录。")+"    原文件未改动。")

    def change(self,action):
        if action=="cancel":
            self.history.select()
        else:
            self.history.change(action)
        self.update_reading()

    def destination(self,ext):
        if not self.fresh():
            return
        if not self.history.rows:
            self.app.status.set("请先在图上点两次，完成一条标注。")
            return
        title="标注图" if ext==".png" else "测量记录"
        return filedialog.asksaveasfilename(parent=self.app,title="另存"+title+"，请选择新文件名",
            initialfile=title+ext,defaultextension=ext,filetypes=[(title,"*"+ext)])

    def save_csv(self):
        target=self.destination(".csv")
        if target and self.winfo_exists():
            try:
                self.current()
                save_csv(target,self.history)
                self.app.status.set("已另存测量记录    "+target)
            except (ValueError,OSError) as exc:
                self.app.status.set("导出失败。"+str(exc)[:135])

