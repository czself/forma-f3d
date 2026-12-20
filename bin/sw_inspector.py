"""SolidWorks 设计树：从本机原文件读取记录，与可旋转视图双向定位。"""

from collections import Counter
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from geometry_job import Job
from properties_panel import center_window, write_table
from sw_sources import sources, signature
from sw_metadata import TABS

BIN=Path(__file__).resolve().parent
TIPS={
    "features":"显示能读到的原始记录和明确的从属关系。尺寸保留原值，编号不代表重建顺序。",
    "properties":"文件写入的原值可能已过期。需要重算质量、重心时，请使用三维实体的「质量属性」。",
    "configs":"双击切换记录。可核对位置的装配配置可单独查看。零件配置仅查看已保存的资料。",
    "components":"双击定位到三维部件。原点是该零件局部坐标系在装配中的位置，单位为毫米。",
    "bom":"按零件文件和配置合并。包括隐藏件，忽略已压缩项和标记为不计入明细的项。",
    "references":"只在当前装配目录及子目录中按文件名查找，遇到同名文件不会自动选用。",
}
PAGE=500


def inspect_document(app,source,tab=None):
    existing=getattr(app,"sw_inspector",None)
    if existing and existing.winfo_exists():
        if existing.source==source:
            existing.lift()
            if tab in existing.tabs:
                existing.choose(tab)
            return existing
        existing.close()
    result=Document(app,source,tab)
    app.sw_inspector=result
    return result


def select_in_mesh(app,focus):
    panel=app.mesh_panel
    if not panel or not focus:
        return
    if "path" in focus:
        key=panel.index.paths.get(tuple(focus["path"]))
        ids={key} if key is not None else set()
    else:
        ids={k for k,n in panel.index.nodes.items()
             if n.name.casefold()==focus["name"].casefold() and n.config==focus["config"]}
    if not ids:
        panel.tip.set("未能关联到当前视图中的实例。可在左侧按文件名查找。")
        return
    panel.set_selection(ids)
    show=ids&panel.index.drawable
    if not show:
        panel.tip.set("已定位到装配树。该实例没有可用的显示数据。")
        return
    if show-panel.visible:
        panel.reveal()
    if panel.window:
        panel.zoom()
    else:
        panel.focus_after_open=True


class Document(tk.Toplevel):
    def __init__(self,app,source,tab):
        super().__init__(app)
        self.app,self.source=app,Path(source)
        self.title("设计树    ·    "+source.name)
        self.transient(app)
        center_window(self,app,970,640)
        self.minsize(665,395)
        self.job=Job(self,self.loaded,self.failed)
        self.timer=None
        self.report=None
        self.tab=tab
        self.tabs={}
        self.indices=[]
        self.page=0
        self.sort=None
        self.reversed=False
        self.bind("<Escape>",lambda _:self.close())
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Destroy>",self.destroyed)
        self.bind("<Control-f>",self.focus_search)
        self.bind("<Control-s>",lambda _:self.export())
        self.body=box=ttk.Frame(self,padding=(14,12))
        box.pack(fill="both",expand=True)
        top=ttk.Frame(box)
        top.pack(fill="x")
        self.meta=tk.StringVar(value="正在核对原文件…")
        ttk.Label(top,text="设计树",foreground="#13335a",font=("Sans",14,"bold")).pack(side="left",padx=(0,10))
        self.setting=tk.StringVar()
        self.config_list=ttk.Combobox(top,state="readonly",width=19,textvariable=self.setting)
        self.config_list.pack(side="right",padx=4)
        self.config_list.bind("<<ComboboxSelected>>",self.change)
        self.config_label=ttk.Label(top,text="配置")
        self.config_label.pack(side="right")
        ttk.Label(top,textvariable=self.meta,foreground="#365476",width=12).pack(side="left",fill="x",expand=True)
        self.nav=ttk.Frame(box)
        self.nav.pack(fill="x",pady=(11,8))
        self.query=tk.StringVar()
        filters=ttk.Frame(box)
        filters.pack(fill="x",pady=(0,6))
        ttk.Label(filters,text="查找").pack(side="left")
        self.entry=ttk.Entry(filters,textvariable=self.query,width=16)
        self.entry.pack(side="left",fill="x",expand=True,padx=6)
        ttk.Button(filters,text="清空",width=5,command=lambda:self.query.set("")).pack(side="left")
        self.count=tk.StringVar()
        ttk.Label(filters,textvariable=self.count,anchor="center",width=19).pack(side="left",padx=4)
        self.prev=ttk.Button(filters,text="上页",command=lambda:self.turn(-1),width=5)
        self.next=ttk.Button(filters,text="下页",command=lambda:self.turn(1),width=5)
        for btn in (self.prev,self.next):
            btn.pack(side="left",padx=2)
        self.query.trace_add("write",self.delayed)
        tools=ttk.Frame(box)
        tools.pack(side="bottom",fill="x",pady=(7,0))
        self.buttons={}
        for name,fn in (("定位到三维",self.locate),("打开原件",self.open_file),("查看此配置",self.view),
                        ("复制",self.copy),("导出 CSV",self.export),("问 AI",self.ask),("关闭",self.close)):
            b=ttk.Button(tools,text=name,command=fn,width=-(len(name)+3))
            b.pack(side="right" if name=="关闭" else "left",padx=2)
            self.buttons[name]=b
        self.status=tk.StringVar(value="只读取本机保存的记录，原文件保持不变。")
        self.note=ttk.Label(box,textvariable=self.status,foreground="#345778",wraplength=860)
        self.note.pack(side="bottom",fill="x",pady=(5,0))
        self.note.bind("<Configure>",lambda e:self.note.configure(wraplength=max(e.width-10,300)))
        self.detail=tk.StringVar()
        ttk.Entry(box,textvariable=self.detail,state="readonly").pack(side="bottom",fill="x",pady=(6,0))
        area=ttk.Frame(box)
        area.pack(fill="both",expand=True)
        area.rowconfigure(0,weight=1)
        area.columnconfigure(0,weight=1)
        tree=self.tree=ttk.Treeview(area,height=5,show="tree headings",selectmode="extended")
        v=ttk.Scrollbar(area,command=tree.yview)
        h=ttk.Scrollbar(area,orient="horizontal",command=tree.xview)
        tree.configure(yscrollcommand=v.set,xscrollcommand=h.set)
        tree.grid(row=0,column=0,sticky="nsew")
        v.grid(row=0,column=1,sticky="ns")
        h.grid(row=1,column=0,sticky="ew")
        tree.tag_configure("missing",foreground="#a44b10")
        tree.tag_configure("group",foreground="#115ea8")
        tree.tag_configure("stripe",background="#f1f6fc")
        tree.bind("<<TreeviewSelect>>",self.selected)
        tree.bind("<Control-c>",lambda _:self.copy())
        tree.bind("<Return>",self.activate)
        tree.bind("<Double-1>",self.activate)
        original,info=app.sw_files.get(app.file,(None,{}))
        current=info.get("configuration") if original==source and info.get("alternate") else None
        self.read(current)

    def read(self,choice=None):
        self.job.stop()
        self.meta.set("正在读取保存的记录…")
        for label,b in self.buttons.items():
            b.state(["!disabled" if label=="关闭" else "disabled"])
        self.entry.configure(state="disabled")
        self.config_list.configure(state="disabled")
        command=["/usr/bin/python3","-I",BIN/"sw_metadata.py",self.source]
        if choice:
            command.append(choice)
        try:
            self.job.run(command,None,timeout=55)
        except (OSError,ValueError):
            self.failed("无法启动文件读取组件。")

    def failed(self,text):
        self.meta.set("读取未完成")
        self.status.set(text)
        self.setting.set(self.report["selected"] if self.report else "")
        self.config_list.configure(state="readonly")
        self.entry.configure(state="normal")
        self.enable()

    def loaded(self,output):
        data=self.report=json.loads(output)
        if data["assembly"]:
            title=f'{data["total"]} 件   ·   隐藏 {data["hidden"]}   ·   压缩 {data["suppressed"]} 项'
        else:
            title=f'{len(data["features"])} 条特征记录   ·   {len(data["properties"])} 项属性'
        self.meta.set(title)
        self.entry.configure(state="normal")
        self.setting.set(data["selected"])
        self.config_list.configure(values=data["options"],state="readonly" if len(data["options"])>1 else "disabled")
        self.config_label.configure(text="配置" if data["options"] else "无配置记录")
        for widget in self.nav.winfo_children():
            widget.destroy()
        self.tabs={}
        order=["components","bom","references","features","properties","configs"] if data["assembly"] else list(TABS)
        for key in order:
            if not data[key]:
                continue
            btn=ttk.Button(self.nav,text=TABS[key][0],width=len(TABS[key][0])+3,command=lambda k=key:self.choose(k))
            btn.pack(side="left",padx=(0,4))
            self.tabs[key]=btn
        if not self.tabs:
            self.failed("未找到可读取的记录。")
            return
        self.choose(self.tab if self.tab in self.tabs else next(iter(self.tabs)))
        self.focus_search()

    def focus_search(self,event=None):
        self.entry.focus_set()
        self.entry.selection_range(0,"end")
        return "break"

    def change(self,event=None):
        if self.report and self.setting.get()!=self.report["selected"]:
            self.read(self.setting.get())

    def enable(self):
        for name,w in self.buttons.items():
            w.state(["!disabled" if name=="关闭" else "disabled"])
        if not self.report or not self.tab or self.job.proc:
            return
        chosen=self.chosen()
        types=("components","references","bom")
        if chosen and len(chosen)==1 and self.tab in types:
            row=chosen[0]
            if self.tab!="references":
                self.buttons["定位到三维"].state(["!disabled"])
            if "已找到" in row:
                self.buttons["打开原件"].state(["!disabled"])
        if self.report.get("canView"):
            self.buttons["查看此配置"].state(["!disabled"])
        if self.tab=="configs" and chosen and chosen[0][0] in self.report["options"]:
            self.buttons["查看此配置"].state(["!disabled"])
        if chosen:
            self.buttons["复制"].state(["!disabled"])
            self.buttons["问 AI"].state(["!disabled"])
        if self.indices and self.tab not in self.report["truncated"]:
            self.buttons["导出 CSV"].state(["!disabled"])

    def choose(self,key):
        if key not in self.tabs or self.job.proc:
            return
        self.tab=key
        self.query.set("")
        self.sort=None
        self.reversed=False
        for other,button in self.tabs.items():
            button.state(["disabled" if other==key else "!disabled"])
        self.tree.delete(*self.tree.get_children())
        _,titles,widths=TABS[key]
        self.tree.configure(columns=tuple(f"c{i}" for i in range(1,len(titles))))
        for i,width in enumerate(widths):
            minimum=max(len(titles[i])*13,55)
            if key=="components" and i==3:
                minimum=152
            self.tree.column(f"#{i}",width=int(width*self.app.scale_ui),minwidth=int(minimum*self.app.scale_ui),stretch=True)
        self.refresh()

    def delayed(self,*args):
        if self.timer:
            self.after_cancel(self.timer)
        self.timer=self.after(160,self.refresh)

    def refresh(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer=None
        if not self.tab or not self.report or self.job.proc:
            return
        self.page=0
        words=self.query.get().casefold().split()
        n=len(TABS[self.tab][1])
        rows=self.report[self.tab]
        self.indices=[i for i,r in enumerate(rows) if not words or
                      all(term in " ".join(map(str,r[:n])).casefold() for term in words)]
        if self.sort is not None:
            def key(i):
                value=rows[i][self.sort]
                s=str(value)
                return (0,int(s)) if s.isdecimal() and len(s)<20 else (1,s.casefold())
            self.indices.sort(key=key,reverse=self.reversed)
        self.render()

    def order(self,i):
        if self.sort==i:
            if self.reversed:
                self.sort=None
            self.reversed=not self.reversed
        else:
            self.sort=i
            self.reversed=False
        self.refresh()

    def turn(self,direction):
        self.page=max(0,min((len(self.indices)-1)//PAGE,self.page+direction))
        self.render()

    def render(self):
        tree=self.tree
        tree.delete(*tree.get_children())
        self.detail.set("")
        rows=self.report[self.tab]
        _,titles,_=TABS[self.tab]
        for i,name in enumerate(titles):
            arrow=(" ↓" if self.reversed else " ↑") if self.sort==i else ""
            tree.heading(f"#{i}",text=name+arrow,anchor="w",command=lambda j=i:self.order(j))
        offset=self.page*PAGE
        ids=self.indices[offset:offset+PAGE]
        hierarchy=self.sort is None and not self.query.get().strip()
        parents={}
        features={}
        if self.tab=="features" and hierarchy:
            counts=Counter(r[2] for r in rows)
            features={rows[i][2]:str(i) for i in ids if counts[rows[i][2]]==1}
        for j,i in enumerate(ids):
            r=rows[i]
            parent=""
            text=r[0]
            if hierarchy and self.tab=="components":
                path=r[-1]
                for n in range(1,len(path)):
                    prefix=tuple(path[:n])
                    if prefix not in parents:
                        parents[prefix]=tree.insert(parent,"end",text=prefix[-1],tags=("group",),open=True)
                    parent=parents[prefix]
                text=path[-1]
            tags=["stripe"] if j%2 else []
            if "同名冲突" in r or "未找到" in r or "待更新或重名" in r:
                tags.append("missing")
            tree.insert(parent,"end",iid=str(i),text=text,values=r[1:len(titles)],tags=tags,open=True)
        if features:
            for i in ids:
                parent=features.get(rows[i][-1])
                if parent and parent!=str(i):
                    try:
                        tree.move(str(i),parent,"end")
                    except tk.TclError:
                        pass
        self.prev.state(["!disabled" if offset else "disabled"])
        self.next.state(["!disabled" if offset+PAGE<len(self.indices) else "disabled"])
        self.count.set(f"{offset+1}–{offset+len(ids)} / {len(self.indices)}" if ids else "没有匹配项")
        tips=list(self.report["warnings"])
        if self.tab in self.report["truncated"]:
            tips.append("记录过多，此页仅显示部分内容，已停用导出。")
        self.status.set(" ".join(tips+[TIPS[self.tab]]))
        self.enable()

    def chosen(self):
        if not self.report or not self.tab:
            return []
        rows=self.report[self.tab]
        return [rows[int(key)] for key in self.tree.selection() if key.isdecimal() and int(key)<len(rows)]

    def selected(self,event=None):
        self.enable()
        selected=self.chosen()
        n=len(TABS[self.tab][1]) if self.tab else 0
        self.detail.set("   ·   ".join(str(v) for v in selected[0][:n] if v!="") if selected else "")

    def activate(self,event=None):
        if event and event.keysym!="Return" and self.tree.identify_region(event.x,event.y) not in ("tree","cell"):
            return
        if self.tab=="configs":
            self.view()
        elif self.tab in ("components","bom"):
            self.locate()
        elif self.tab=="references":
            self.open_file()
        elif self.chosen():
            self.copy()
        return "break"

    def ask(self):
        from model_questions import selected_rows
        name,labels,_=TABS[self.tab]
        return selected_rows(self,name,labels,self.chosen())

    def copy(self):
        rows=self.chosen()
        if rows:
            n=len(TABS[self.tab][1])
            self.clipboard_clear()
            self.clipboard_append("\n".join("\t".join(map(str,r[:n])) for r in rows))
            self.status.set(f"已复制 {len(rows)} 条记录。")
        return "break"

    def export(self):
        if not self.report or self.job.proc or not self.indices or self.tab in self.report["truncated"]:
            return
        name,fields,_=TABS[self.tab]
        try:
            rows=[fields]+[self.report[self.tab][i][:len(fields)] for i in self.indices]
            if write_table(self,self.source.stem+"-"+name,rows):
                self.status.set(f"已导出筛选后的 {len(self.indices)} 行记录。")
        except (ValueError,OSError) as ex:
            self.status.set("无法导出，请换一个新文件名。"+str(ex)[:80])

    def fresh(self):
        if self.job.proc or not self.report or self.app.task:
            return False
        try:
            self.files=sources(self.source)
            if self.report["stamp"]==signature(self.source,self.files):
                return True
        except OSError:
            pass
        self.status.set("文件已变化，请关闭此窗口并重新打开原文件。")
        return False

    def open_file(self):
        rows=self.chosen()
        if len(rows)!=1 or self.tab not in ("components","references","bom") or not self.fresh():
            return
        r=rows[0]
        name=r[1] if self.tab=="components" else r[0]
        path=self.files.get(name.casefold())
        if not path or "已找到" not in r or path.is_symlink() or not path.resolve().is_relative_to(self.source.parent.resolve()):
            self.status.set("未找到唯一的本地原件。请把相应文件放在同一个装配目录中。")
            return
        self.app.browser.open_new(path)

    def view(self):
        chosen=self.chosen()
        if self.tab=="configs" and len(chosen)==1:
            name=chosen[0][0]
            if name!=self.report["selected"]:
                if name and name in self.report["options"]:
                    self.setting.set(name)
                    self.change()
                return
        if self.report["canView"]:
            self.show(None)
        else:
            self.status.set("此配置仅提供已保存的属性与记录。")

    def locate(self):
        rows=self.chosen()
        if len(rows)!=1 or self.tab not in ("components","bom"):
            self.status.set("请选择一行零件或一条实例记录。")
            return
        r=rows[0]
        focus={"path":r[-1]} if self.tab=="components" else {"name":r[0],"config":r[1]}
        self.show(focus)

    def show(self,focus):
        if not self.fresh() or not self.report["assembly"]:
            return
        if not self.report["canView"]:
            self.status.set("该配置缺少可靠位置或需要重建。")
            return
        app=self.app
        name=self.report["selected"]
        original,meta=app.sw_files.get(app.file,(None,{}))
        self.close()
        if original==self.source and meta["type"]=="mesh" and meta.get("configuration")==name and meta.get("hiddenShown") and not meta.get("stale"):
            if focus:
                if not app.mesh_panel:
                    app.show_mesh_parts(app.file,self.source)
                select_in_mesh(app,focus)
            return
        if (original==self.source and meta.get("retained") and not meta.get("stale") and
                meta.get("configuration")==name and not meta.get("hiddenShown")):
            return app.inspect_source(self.source,"sw_mesh",selection={"retained":True,"focus":focus})
        app.inspect_source(self.source,"sw_mesh",selection={"configuration":name,"focus":focus})

    def destroyed(self,event):
        if event.widget is self:
            self.job.stop()
            if getattr(self.app,"sw_inspector",None) is self:
                self.app.sw_inspector=None

    def close(self):
        self.job.stop()
        if self.timer:
            self.after_cancel(self.timer)
        self.destroy()
