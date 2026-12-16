"""先预览引用文件，再将确认的装配打包。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import subprocess

import assembly_pack as pack
from properties_panel import center_window, tree


class PackPanel(tk.Toplevel):
    def __init__(self, app, path):
        super().__init__(app)
        self.app=app
        self.source=path
        self.transient(app)
        self.title("打包装配    ·    Forma + F3D")
        center_window(self,app,874,606)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda e:self.close())
        self.data=None
        self.future=None
        self.progress=(0,1)
        self.cancel=Event()
        self.note=tk.StringVar()
        self.summary=tk.StringVar()
        self.relative=tk.StringVar()
        self.gaps=tk.BooleanVar()
        outer=ttk.Frame(self,padding=(16,14))
        outer.pack(fill="both",expand=True)
        top=ttk.Frame(outer)
        top.pack(fill="x")
        ttk.Label(top,text="打包装配",style="Heading.TLabel").pack(side="left")
        self.reload=ttk.Button(top,text="刷新清单",command=self.scan)
        self.reload.pack(side="right")
        ttk.Label(top,textvariable=self.summary,foreground="#195794").pack(side="left",padx=16)
        ttk.Label(outer,text="从主文件所在文件夹及子目录查找保存的引用。只收录表中已匹配的文件，解压后请再核对关联。",
                  foreground="#516681",wraplength=round(780*app.scale_ui)).pack(anchor="w",pady=(4,10))
        form=ttk.Frame(outer)
        form.pack(fill="x",pady=(0,6))
        ttk.Checkbutton(form,text="只看待处理的引用",variable=self.gaps,command=self.render).pack(side="left")
        self.assign=ttk.Button(form,text="选择同名文件",command=self.choose,state="disabled")
        self.assign.pack(side="right")
        self.open=ttk.Button(form,text="新窗口打开所选",command=self.separate,state="disabled")
        self.open.pack(side="right",padx=6)
        bottom=ttk.Frame(outer)
        bottom.pack(side="bottom",fill="x",pady=(12,0))
        self.save=ttk.Button(bottom,text="保存 ZIP",style="Primary.TButton",command=self.export)
        self.save.pack(side="right")
        self.end=ttk.Button(bottom,text="关闭",command=self.close)
        self.end.pack(side="right",padx=6)
        ttk.Label(bottom,textvariable=self.note,width=1,foreground="#285883").pack(side="left",fill="x",expand=True)
        self.bar=ttk.Progressbar(outer,mode="determinate",maximum=100)
        self.bar.pack(side="bottom",fill="x",pady=(6,0))
        ttk.Entry(outer,state="readonly",textvariable=self.relative).pack(side="bottom",fill="x",pady=(7,2))
        self.table=tree(outer,[("state","状态",110),("name","文件名",238),("size","大小",90),
                               ("path","相对位置",338)],app.scale_ui)
        self.table.configure(selectmode="browse")
        self.table.tag_configure("missing",foreground="#ad4514",background="#fff4eb")
        self.table.bind("<<TreeviewSelect>>",lambda _:self.select())
        self.table.bind("<Double-1>",lambda _:self.choose() if self.assign.instate(["!disabled"]) else self.separate())
        self.update_idletasks()
        self.grab_set()
        self.scan()

    def scan(self):
        if self.future:
            return
        self.note.set("正在查找装配引用…")
        self.data=None
        self.summary.set("")
        self.table.delete(*self.table.get_children())
        self.relative.set("")
        self.run(lambda:pack.plan(self.source,self.cancel),None)

    def run(self,fn,path):
        self.progress=(0,1)
        self.cancel.clear()
        for b in [self.reload,self.save,self.assign,self.open]:
            b.state(["disabled"])
        self.end.configure(text="取消任务")
        pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="pack-files")
        self.future=pool.submit(fn)
        pool.shutdown(wait=False)
        def tick():
            done,total=self.progress
            self.bar.configure(value=100*done/total)
            if not self.future.done():
                self.after(80,tick)
                return
            future,self.future=self.future,None
            self.end.configure(text="关闭")
            self.reload.state(["!disabled"])
            try:
                result=future.result()
                if path:
                    self.bar.configure(value=100)
                    self.note.set(f"已保存 {result['已收录']} 个文件    未收录 {result['未收录']} 个")
                    self.app.status.set(f"装配已打包    {path.name}    未收录 {result['未收录']} 个")
                    self.relative.set(str(path))
                else:
                    self.data=result
                    self.render()
                    self.note.set("请核对未收录项和同名文件。" if pack.totals(result)[1] else "清单可用。原件和文件内部路径保持不变。")
            except InterruptedError:
                self.note.set("已取消，原文件未修改。")
            except (subprocess.TimeoutExpired,subprocess.SubprocessError):
                self.note.set("读取装配文件表超时或失败。")
            except (OSError,ValueError,RuntimeError) as exc:
                self.note.set(str(exc))
            if self.data:
                self.save.state(["!disabled"])
                if not path:
                    self.select()
        tick()

    def render(self):
        if not self.data:
            return
        n,missing,total=pack.totals(self.data)
        self.summary.set(f"将保存 {n} 个    未收录 {missing} 个    共 {total/pack.MB:.2f} MiB")
        self.table.delete(*self.table.get_children())
        for i,row in enumerate(self.data["rows"]):
            p=row["path"]
            if p and self.gaps.get():
                continue
            size=f"{row['stamp'][2]/1024:,.1f} KB" if p else ""
            title=str(p.relative_to(self.data["base"])) if p else "不会写入 ZIP"
            self.table.insert("","end",iid=str(i),values=(row["state"],row["name"],size,title),
                              tags=() if p else ("missing",))
        if self.data["skipped"]:
            self.table.insert("","end",iid="skipped",values=("无法解析",f"{self.data['skipped']} 条引用","","不会写入 ZIP"),
                              tags=("missing",))
        ids=self.table.get_children()
        if ids:
            self.table.selection_set(ids[0])
        self.select()

    def selected(self):
        sel=self.table.selection()
        return int(sel[0]) if self.data and sel and sel[0].isdigit() else None

    def select(self):
        ix=self.selected()
        item=self.data["rows"][ix] if ix is not None else {}
        self.relative.set(str(item.get("path") or item.get("name") or ""))
        self.open.configure(state="normal" if item.get("path") and not self.future else "disabled")
        self.assign.configure(state="normal" if len(item.get("choices",()))>1 and not self.future else "disabled")

    def separate(self):
        ix=self.selected()
        if self.future or ix is None:
            return
        p=self.data["rows"][ix]["path"]
        if p:
            self.app.browser.open_new(p)

    def choose(self):
        ix=self.selected()
        if self.future or ix is None:
            return
        options=self.data["rows"][ix].get("choices",[])
        if len(options)<2:
            return
        dlg=tk.Toplevel(self)
        dlg.title("重名文件    ·    请核对相对位置")
        dlg.transient(self)
        center_window(dlg,self.app,670,356)
        self.choices=dlg
        ttk.Label(dlg,text="本次只收录下列同名文件中的一份。不修改引用。").pack(anchor="w",pady=12,padx=12)
        line=ttk.Frame(dlg)
        line.pack(side="bottom",fill="x",padx=12,pady=10)
        rows=dlg.items=tk.Listbox(dlg,exportselection=False,activestyle="dotbox",height=4)
        bar=ttk.Scrollbar(dlg,orient="horizontal",command=rows.xview)
        bar.pack(side="bottom",fill="x",padx=12)
        vert=ttk.Scrollbar(dlg,command=rows.yview)
        vert.pack(side="right",fill="y",padx=(0,12))
        rows.configure(xscrollcommand=bar.set,yscrollcommand=vert.set)
        rows.pack(fill="both",expand=True,padx=(12,0))
        for p in options:
            rows.insert("end",str(p.relative_to(self.data["base"])))
        def dismiss():
            dlg.destroy()
            self.grab_set()
        def take():
            if not rows.curselection():
                return
            try:
                pack.choose(self.data,ix,options[rows.curselection()[0]])
            except (OSError,ValueError) as exc:
                self.note.set(str(exc))
            else:
                self.render()
                if self.table.exists(str(ix)):
                    self.table.selection_set(str(ix))
                    self.table.see(str(ix))
                self.note.set("本次按手动指定的路径收录。")
            dismiss()
        dlg.apply=ttk.Button(line,text="指定这一份",style="Primary.TButton",command=take)
        dlg.apply.pack(side="right")
        ttk.Button(line,text="取消",command=dismiss).pack(side="right",padx=8)
        dlg.bind("<Escape>",lambda _:dismiss())
        dlg.bind("<Return>",lambda _:take())
        dlg.protocol("WM_DELETE_WINDOW",dismiss)
        dlg.grab_set()
        rows.focus_set()

    def export(self):
        if self.future or not self.data:
            return
        n,missing,_=pack.totals(self.data)
        if missing and not messagebox.askyesno("仍有未收录的引用",
                f"将只保存找到的 {n} 个文件。{missing} 条引用未收录，解压后可能无法完整打开。\n仍然保存吗？",
                parent=self,default="no"):
            return
        dest=filedialog.asksaveasfilename(parent=self,title="保存装配包，请使用新文件名",
                initialdir=str(self.source.parent),initialfile=self.source.stem+"-装配.zip",defaultextension=".zip",
                filetypes=[("装配包","*.zip")],confirmoverwrite=False)
        if not dest:
            return
        self.note.set("正在打包并校验文件…")
        def advance(done,total):
            self.progress=done,total
        self.run(lambda:pack.archive(self.data,dest,partial=bool(missing),cancel=self.cancel,progress=advance),Path(dest))

    def close(self):
        if self.future:
            self.cancel.set()
            self.note.set("正在取消…")
            return
        self.grab_release()
        self.destroy()
