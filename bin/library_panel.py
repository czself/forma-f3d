"""看图页的元件清单、资料关联和版本核对。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import parts_library as data
from properties_panel import center_window, tree, write_table

INK="#112940"
BLUE="#115ec3"
MUTED="#506783"
PALE="#eef5ff"
WARN="#a24918"
GOOD="#15715f"
ALL="全部项目"
LOGS={".csv",".tsv"}


def clean(value,limit=90):
    text=" ".join(str(value).split())
    return text if len(text)<=limit else text[:limit-1]+"…"


def mesh_identity(node):
    identity=json.dumps([node.path,node.files,node.config],ensure_ascii=True)
    return "mesh-"+hashlib.sha256(identity.encode()).hexdigest()


def scene_source(app,*,part=False):
    """The identity is scoped to the original model, never the exported preview."""
    src=app.ui.original()
    if not src or src.is_relative_to(app.reference_dir.name):
        if part:
            raise ValueError("当前是临时预览，请先另存为普通文件并重新打开。")
        return None
    if not part:
        return data.source_for(src)
    if app.mesh_panel:
        panel=app.mesh_panel
        if len(panel.selected)!=1:
            raise ValueError("请选择一个部件，再点“元件资料”。")
        node=panel.index.nodes[next(iter(panel.selected))]
        if panel.views and panel.views.store:
            panel.views.store.current()
        key=mesh_identity(node)
        label=clean(" / ".join(node.path),360)
    elif app.assembly:
        panel=app.assembly
        if len(panel.selection())!=1:
            raise ValueError("请选择一个实体，再点“元件资料”。")
        i=next(iter(panel.selection()))
        if panel.stamp:
            from pair_data import checked
            checked(panel.stamp)
        key="body-"+str(i)
        label=clean(panel.names[i])
    else:
        raise ValueError("请在部件列表里选中一件。")
    return data.source_for(src,key,label)


def source_matches(item):
    try:
        st=data.file_info(Path(item["path"]))
        return ((st.st_size,st.st_mtime_ns)==(item["size"],item["mtime"]) and
                ("stamp" not in item or [st.st_dev,st.st_ino,st.st_ctime_ns]==item["stamp"]))
    except (ValueError,OSError):
        return False


def open_dialog(app,*,part=False,verify=False):
    try:
        source=scene_source(app,part=part)
    except (OSError,ValueError) as exc:
        app.status.set(str(exc))
        return
    library=getattr(app,"library_panel",None)
    if not library or not library.winfo_exists():
        library=app.library_panel=Library(app)
    if library.future:
        library.lift()
        library.focus_set()
        return library
    if source and not part and not verify and (app.assembly or app.mesh_panel):
        # Ctrl+I is a browse action. It should select an existing linked record
        # without opening the add form when the current part is unregistered.
        try:
            active=scene_source(app,part=True)
        except (OSError,ValueError):
            active=None
        if active:
            library.context(active,True,False,prompt=False)
            return library
    library.context(source,part,verify)
    return library


class EntryForm(tk.Toplevel):
    def __init__(self,owner,prior,source):
        super().__init__(owner)
        self.owner=owner
        self.source=source
        self.prior=prior
        self.title("编辑元件" if prior else "添加元件")
        self.transient(owner)
        self.bind("<Escape>",lambda _:self.destroy())
        self.bind("<Control-Return>",lambda _:self.save())
        self.vars={}
        s=owner.scale
        b=ttk.Frame(self,padding=(18,13))
        b.pack(fill="both",expand=True)
        b.columnconfigure(1,weight=1)
        b.rowconfigure(5,weight=1)
        ttk.Label(b,text="编辑元件" if prior else "添加元件",style="Heading.TLabel").grid(row=0,column=0,columnspan=2,sticky="w",pady=(0,9))
        groups=sorted({r["group"] for r in owner.items.values() if r["group"]})
        seed=source["label"].split(" / ")[-1] if source else ""
        default=prior or dict(group=owner.group.get() if owner.group.get()!=ALL else "",
                              name=seed or (Path(source["path"]).stem[:100] if source else ""),model="",qty="1",note="")
        for n,key in enumerate(data.FIELDS[:-1],1):
            ttk.Label(b,text=data.COLUMNS[n-1]+(" *" if key in ("name","qty") else ""),foreground=MUTED).grid(
                row=n,column=0,padx=(0,14),sticky="w")
            self.vars[key]=tk.StringVar(value=default[key])
            if key=="group":
                entry=ttk.Combobox(b,values=groups,textvariable=self.vars[key])
            else:
                entry=ttk.Entry(b,textvariable=self.vars[key])
            entry.grid(row=n,column=1,sticky="ew",pady=4)
            if key=="name":
                self.entry=entry
        ttk.Label(b,text="备注",foreground=MUTED).grid(row=5,column=0,sticky="nw",pady=5)
        self.note=tk.Text(b,width=1,height=3,wrap="char",bd=0,highlightthickness=1,highlightbackground="#ccdaeb",
                          font=("Sans",10),padx=6,pady=6,bg="#f8fbff",fg=INK)
        self.note.grid(row=5,column=1,sticky="nsew",pady=5)
        self.note.insert("1.0",default["note"])
        self.bind_source=tk.BooleanVar(value=bool(source))
        if source:
            desc=clean(Path(source["path"]).name,23)
            if source["label"]:
                desc+="  /  "+clean(source["label"],16)
            ttk.Checkbutton(b,text="关联  "+desc,variable=self.bind_source).grid(
                row=6,column=0,columnspan=2,sticky="w",pady=(5,0))
        self.info=tk.StringVar(value="保存后可继续添加 PDF 手册或图纸。")
        ttk.Label(b,textvariable=self.info,foreground=BLUE,wraplength=round(405*s)).grid(
            row=7,column=0,columnspan=2,sticky="ew",pady=(8,0))
        end=ttk.Frame(b)
        end.grid(row=8,column=0,columnspan=2,sticky="ew",pady=(12,0))
        self.submit=ttk.Button(end,text="保存元件",command=self.save,style="Primary.TButton")
        self.submit.pack(side="right")
        ttk.Button(end,text="取消",command=self.destroy).pack(side="right",padx=(0,7))
        self.update_idletasks()
        center_window(self,owner.app,490,max(454,round(self.winfo_reqheight()/s)+12))
        self.entry.focus_set()
        self.entry.selection_range(0,"end")
        self.grab_set()

    def save(self):
        try:
            values=data.fields(*(self.vars[k].get() for k in data.FIELDS[:-1]),self.note.get("1.0","end-1c"))
            src=self.source if self.bind_source.get() else None
            if src and not self.prior and not source_matches(src):
                raise ValueError("原图已变动。请重新打开，或取消关联再保存。")
            row=dict(values,source=src,links=self.prior["links"] if self.prior else [])
            ident=self.prior["id"] if self.prior else data.new_id()
            revision=self.prior["rev"] if self.prior else None
            data.commit([(ident,revision,row)])
        except (ValueError,OSError) as exc:
            self.info.set(str(exc))
            return
        self.destroy()
        self.owner.refresh(ident,clear=True)
        self.owner.notice("已保存。点“关联资料”添加手册、原理图或其他文件。")


class LinkForm(tk.Toplevel):
    def __init__(self,owner,row,path,index=None):
        super().__init__(owner)
        self.owner,self.row,self.path,self.index=owner,row,path,index
        self.title("关联资料")
        self.transient(owner)
        self.bind("<Escape>",lambda _:self.destroy())
        self.bind("<Return>",lambda _:self.save())
        old=row["links"][index] if index is not None else {}
        b=ttk.Frame(self,padding=(18,14))
        b.pack(fill="both",expand=True)
        ttk.Label(b,text="关联到  "+clean(row["name"],29),style="Heading.TLabel").pack(anchor="w")
        ttk.Label(b,text=clean(path.name,46),foreground=MUTED,wraplength=round(400*owner.scale)).pack(anchor="w",pady=(5,15))
        form=ttk.Frame(b)
        form.pack(fill="x")
        self.kind=tk.StringVar(value=old.get("kind",("数据手册" if path.suffix.lower()==".pdf" else "记录"
            if path.suffix.lower() in LOGS else "尺寸图")))
        self.page=tk.StringVar(value=old.get("page",1) if path.suffix.lower()==".pdf" else 1)
        ttk.Label(form,text="类型").pack(side="left",padx=(0,6))
        ttk.Combobox(form,textvariable=self.kind,values=data.KINDS,width=9,state="readonly").pack(side="left")
        if path.suffix.lower()==".pdf":
            ttk.Label(form,text="打开第").pack(side="left",padx=(16,5))
            ttk.Entry(form,width=5,textvariable=self.page).pack(side="left")
            ttk.Label(form,text="页").pack(side="left",padx=4)
        self.info=tk.StringVar(value="只记住本机位置和版本，原件会保留在原处。")
        ttk.Label(b,textvariable=self.info,foreground=BLUE,wraplength=round(390*owner.scale)).pack(anchor="w",pady=(12,0))
        end=ttk.Frame(b)
        end.pack(side="bottom",fill="x",pady=(12,0))
        self.submit=ttk.Button(end,text="确认关联",command=self.save,style="Primary.TButton")
        self.submit.pack(side="right")
        ttk.Button(end,text="取消",command=self.destroy).pack(side="right",padx=(0,7))
        self.update_idletasks()
        center_window(self,owner.app,455,max(230,round(self.winfo_reqheight()/owner.scale)+10))
        self.grab_set()

    def save(self):
        txt=self.page.get().strip()
        if not txt.isdecimal() or len(txt)>6 or int(txt)<1:
            self.info.set("页码请填从 1 开始的整数。")
            return
        kind=self.kind.get()
        page=int(txt)
        owner=self.owner
        row=self.row
        index=self.index
        path=self.path
        self.destroy()

        def prepare(stop):
            if path.suffix.lower()==".pdf":
                from manual_qa_data import page_count, pdf_path
                from pdf_search import ReadFailure
                before=file_id(pdf_path(path))
                try:
                    pages=page_count(path,stop)
                except ReadFailure as exc:
                    raise ValueError("无法关联该 PDF。"+str(exc)) from None
                if page>pages:
                    raise ValueError(f"这份 PDF 共 {pages} 页，请重新关联并选择有效的页码。")
            item=data.link(path,kind,page,stop)
            if path.suffix.lower()==".pdf" and (before is None or before!=file_id(path)):
                raise ValueError("核对页码期间资料发生变化，请重新选择。")
            return item
        def apply(item):
            links=list(row["links"])
            if index is None:
                links.append(item)
            else:
                links[index]=item
            owner.save_row(row,links=links)
            key=str(len(links)-1 if index is None else index)
            if owner.link_table.exists(key):
                owner.link_table.selection_set(key)
                owner.link_table.see(key)
            owner.notice("资料已关联。双击资料行即可查看原件。")
        owner.run("正在本机核对资料…",prepare,apply)


class Library(tk.Toplevel):
    """All writes are explicit. Moving between items discards no unsaved forms."""
    def __init__(self,app):
        super().__init__(app)
        self.app=app
        self.scale=s=app.scale_ui
        self.title("元件清单与资料    ·    Forma + F3D")
        self.transient(app)
        center_window(self,app,1150,705)
        self.minsize(min(round(890*s),app.winfo_screenwidth()-50),min(round(545*s),app.winfo_screenheight()-100))
        self.items={}
        self.selected=None
        self.source=None
        self.focus_part=None
        self.results={}
        self.future=self.timer=None
        self.worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix="資料")
        self.bind("<Destroy>",self.cleanup,add="+")
        self.bind("<Escape>",lambda _:self.cancel() if self.future else self.destroy())
        self.search=tk.StringVar()
        self.group=tk.StringVar(value=ALL)
        self.limit=tk.BooleanVar(value=False)
        self.note=tk.StringVar()
        self.buttons={}
        box=ttk.Frame(self,padding=(round(16*s),round(12*s)))
        box.pack(expand=True,fill="both")
        bar=ttk.Frame(box)
        bar.pack(fill="x",pady=(0,round(9*s)))
        ttk.Label(bar,text="元件清单",style="Heading.TLabel").pack(side="left")
        self.stats=ttk.Label(bar,foreground=MUTED)
        self.stats.pack(side="left",padx=(10,4))
        for title,command in (("关闭",self.destroy),("导出 CSV",self.export_csv),("导入清单",self.import_csv),
                              ("清单模板",self.template),("刷新",self.reload),("核对版本",self.check_all)):
            self.button(bar,title,command,side="right")
        status=ttk.Frame(box)
        status.pack(side="bottom",fill="x",pady=(round(10*s),0))
        self.stop_btn=ttk.Button(status,text="取消",width=-3,command=self.cancel)
        self.notice_label=ttk.Label(status,textvariable=self.note,width=1,foreground=BLUE,anchor="w")
        self.notice_label.pack(side="left",fill="x",expand=True)
        filters=ttk.Frame(box)
        filters.pack(fill="x",pady=(0,round(9*s)))
        self.button(filters,"添加元件",self.new,primary=True,side="right")
        self.current_btn=ttk.Checkbutton(filters,text="仅当前文件",variable=self.limit,command=self.refilter)
        self.current_btn.pack(side="right",padx=(10,16))
        self.groups=ttk.Combobox(filters,textvariable=self.group,width=14,state="readonly")
        self.groups.pack(side="right",padx=(10,0))
        self.groups.bind("<<ComboboxSelected>>",lambda _:self.refilter())
        ttk.Label(filters,text="搜索",foreground=MUTED).pack(side="left",padx=(0,7))
        self.entry=ttk.Entry(filters,textvariable=self.search)
        self.entry.pack(side="left",fill="x",expand=True)
        self.entry.bind("<Return>",lambda _:self.pick_first())
        self.bind("<Control-f>",lambda _:self.entry.focus_set())
        self.bind("<F5>",lambda _:self.reload())
        main=ttk.Frame(box)
        main.pack(fill="both",expand=True)
        main.rowconfigure(0,weight=1)
        main.columnconfigure(0,weight=5,uniform="lib")
        main.columnconfigure(1,weight=6,uniform="lib")
        left=ttk.Frame(main)
        left.grid(row=0,column=0,sticky="nsew")
        left_foot=ttk.Frame(left)
        left_foot.pack(side="bottom",fill="x",pady=(7,0))
        self.button(left_foot,"编辑",self.edit)
        self.button(left_foot,"关联当前",self.attach)
        self.button(left_foot,"打开原图",self.open_source)
        self.button(left_foot,"移除",self.remove,side="right")
        self.list=tree(left,[("name","名称",135),("model","型号",106),("qty","数量",47),
                       ("count","资料",47),("project","项目",95)],s)
        self.list.configure(selectmode="browse")
        self.list.bind("<<TreeviewSelect>>",self.choose)
        self.list.bind("<Double-Button-1>",lambda _:self.default_action())
        self.list.bind("<Return>",lambda _:self.default_action())
        self.list.tag_configure("changed",foreground=WARN)
        self.list.tag_configure("match",foreground=BLUE)
        self.empty=tk.Label(self.list,bg="#f6f9fd",fg=MUTED,font=("Sans",11),justify="center")
        self.empty.bind("<Button-1>",lambda _:self.new())
        right=ttk.Frame(main,padding=(round(15*s),0,0,0))
        right.grid(row=0,column=1,sticky="nsew")
        head=tk.Frame(right,bg=PALE,padx=round(11*s),pady=round(9*s))
        head.pack(fill="x",pady=(0,8))
        name_row=tk.Frame(head,bg=PALE)
        name_row.pack(fill="x")
        self.button(name_row,"在图中选中",self.select_on_model,side="right")
        self.title_line=tk.Label(name_row,text="选择一行，查看原件和手册",anchor="w",width=1,bg=PALE,fg=INK,font=("Sans",11,"bold"))
        self.title_line.pack(side="left",fill="x",expand=True)
        self.origin=tk.Label(head,width=1,anchor="w",bg=PALE,fg=MUTED,font=("Sans",9))
        self.origin.pack(fill="x",pady=(3,0))
        self.details=tk.Label(head,width=1,anchor="w",bg=PALE,fg=MUTED,font=("Sans",9))
        self.details.pack(fill="x",pady=(3,0))
        tools=ttk.Frame(right)
        tools.pack(fill="x",pady=(0,6))
        ttk.Label(tools,text="关联资料",font=("Sans",10,"bold")).pack(side="left")
        self.button(tools,"关联资料",self.link,primary=True,side="right")
        self.button(tools,"问这些 PDF",self.ask,side="right")
        self.button(tools,"核对本件",self.check_item,side="right")
        bottom=ttk.Frame(right)
        bottom.pack(side="bottom",fill="x",pady=(7,0))
        self.button(bottom,"打开资料",self.open_link,primary=True)
        self.button(bottom,"更换文件",self.relink)
        self.button(bottom,"确认版本",self.accept)
        self.button(bottom,"取消关联",self.unlink,side="right")
        self.file_note=ttk.Label(right,text="",width=1,foreground=MUTED)
        self.file_note.pack(side="bottom",fill="x",pady=(6,0))
        self.link_table=tree(right,[("name","文件",206),("kind","类型",79),("page","页",46),("state","版本",84)],s)
        self.link_table.configure(selectmode="browse")
        self.link_table.bind("<<TreeviewSelect>>",self.choose_file)
        self.link_table.bind("<Double-Button-1>",lambda _:self.open_link())
        self.link_table.bind("<Return>",lambda _:self.open_link())
        self.link_table.tag_configure("changed",foreground=WARN)
        self.link_table.tag_configure("ok",foreground=GOOD)
        self.prompt=tk.Label(self.link_table,bg="#f6f9fd",fg=MUTED,font=("Sans",10),justify="center")
        self.prompt.bind("<Button-1>",lambda _:self.link())
        from transfer import dialog_drop
        self.can_drop=dialog_drop(self,self.drop_link,self.link_table,self.prompt,right)
        self.search.trace_add("write",lambda *_:self.refilter())

    def button(self,parent,label,cmd,*,primary=False,side="left"):
        btn=ttk.Button(parent,text=label,command=cmd,width=-3,style="Primary.TButton" if primary else "TButton")
        btn.pack(side=side,padx=(5,0) if side=="right" else (0,5))
        self.buttons[label]=btn
        return btn

    def notice(self,msg,warning=False):
        self.note.set(clean(msg,150))
        self.notice_label.configure(foreground=WARN if warning else BLUE)

    def cleanup(self,event):
        if event.widget!=self:
            return
        if self.future:
            self.stop.set()
            self.future.cancel()
        if self.timer:
            self.after_cancel(self.timer)
        self.worker.shutdown(wait=False,cancel_futures=True)
        if getattr(self.app,"library_panel",None) is self:
            self.app.library_panel=None

    def cancel(self):
        if self.future:
            self.stop.set()
            self.notice("正在取消…")

    def run(self,msg,task,on_done):
        if self.future:
            return
        self.stop=Event()
        self.stop_btn.pack(side="right",padx=(6,0))
        self.notice(msg)
        self.future=self.worker.submit(task,self.stop)
        self.enabled()

        def poll():
            if not self.future.done():
                self.timer=self.after(65,poll)
                return
            self.timer=None
            self.stop_btn.pack_forget()
            future,self.future=self.future,None
            self.enabled()
            if self.stop.is_set():
                self.notice("已取消，记录未改动。")
                return
            try:
                on_done(future.result())
            except FileExistsError:
                self.notice("目标文件已存在，请换一个名字。",True)
            except (OSError,ValueError,csv.Error) as exc:
                self.notice(str(exc),True)
        self.timer=self.after(50,poll)

    def context(self,source,part,verify,*,prompt=True):
        self.source=source
        self.focus_part=source if part else None
        self.limit.set(False)
        self.current_btn.state(["!disabled" if source else "disabled"])
        self.lift()
        self.entry.focus_set()
        if not self.refresh(clear=True):
            return
        match=next((r for r in self.items.values() if data.same_source(r["source"],source)),None)
        if match:
            self.list.selection_set(match["id"])
            self.list.see(match["id"])
            self.choose()
            if not source_matches(match["source"]):
                self.notice("关联原图版本有变化，请核对元件并点“关联当前”确认。",True)
            else:
                self.notice("已定位当前元件。双击资料行查看原文。")
        elif part:
            self.notice("所选部件还没有资料。可点“添加元件”，或选已有记录再点“关联当前”。")
            if prompt:
                self.new()
        elif source:
            self.notice("当前文件  "+source["path"]+"    ·    添加元件可关联到这份文件。")
        else:
            self.notice("清单只存本机。可手动添加，或在部件中选一件点“元件资料”。")
        if verify and self.items:
            self.check_all()

    def reload(self):
        if not self.future:
            self.results.clear()
            if self.refresh(self.selected):
                self.notice("已刷新。版本栏按大小和修改时间提示，点“核对版本”检查内容。")

    def refresh(self,ident=None,clear=False):
        try:
            rows=data.records()
        except (OSError,ValueError) as exc:
            self.notice(str(exc),True)
            return False
        self.items=rows
        groups=[ALL,*sorted({item["group"] for item in rows.values() if item["group"]})]
        self.groups.configure(values=groups)
        if clear or self.group.get() not in groups:
            self.group.set(ALL)
        if clear:
            self.search.set("")
            self.limit.set(False)
        self.refilter(ident)
        return True

    def refilter(self,ident=None):
        if not self.link_table.winfo_exists():
            return
        previous=ident or self.selected
        self.list.delete(*self.list.get_children())
        current=self.source if self.limit.get() else None
        self.visible=list(data.filtered(self.items.values(),self.search.get(),
                            self.group.get() if self.group.get()!=ALL else "",current))
        total=sum(item["qty"] for item in self.visible)
        count=len(self.visible)
        self.stats.configure(text=f"{count} 项    共 {total} 件")
        for item in self.visible:
            src=item["source"] or {}
            match=data.same_source(src,self.source)
            flagged=any(self.results.get(self.result_key(item,k),("",None))[0] not in ("","内容一致")
                        for k in range(len(item["links"])))
            self.list.insert("","end",iid=item["id"],values=(item["name"],item["model"] or "—",item["qty"],
                len(item["links"]),item["group"] or "—"),tags=("changed",) if flagged else ("match",) if match else ())
        if count:
            self.empty.place_forget()
            first=previous if previous and self.list.exists(previous) else self.visible[0]["id"]
            self.list.selection_set(first)
            self.list.see(first)
        else:
            self.empty.configure(text="没有匹配的元件" if self.items else "点这里登记第一件元件\n也可用“清单模板”批量填写")
            self.empty.place(relx=.5,rely=.5,anchor="center")
        self.choose()

    def pick_first(self):
        if self.visible:
            self.list.selection_set(self.visible[0]["id"])
            self.list.focus_set()
            self.choose()

    def row(self):
        return self.items.get(self.selected)

    def link_index(self):
        selection=self.link_table.selection()
        if selection and self.row() and int(selection[0])<len(self.row()["links"]):
            return int(selection[0])

    def enabled(self):
        item=self.row()
        doc=self.link_index() is not None
        assignments={"移除":item,"编辑":item,"关联当前":item and self.source,"打开原图":item and item["source"],
            "在图中选中":item and item["source"] and item["source"]["key"],
            "核对本件":item and item["links"],"问这些 PDF":item and any(v["path"].lower().endswith(".pdf") for v in item["links"]),
            "关联资料":item,"打开资料":doc,"更换文件":doc,"确认版本":doc,"取消关联":doc,
            "导出 CSV":self.visible,"核对版本":self.visible}
        for label,button in self.buttons.items():
            active=label=="关闭" or (not self.future and assignments.get(label,True))
            button.state(["!disabled" if active else "disabled"])

    def result_key(self,row,index):
        return (row["id"],row["rev"],index)

    def link_status(self,row,i):
        item=row["links"][i]
        result=self.results.get(self.result_key(row,i))
        if result and result[1]==file_id(item["path"]):
            return result[0]
        return data.status(item)

    def choose(self,event=None):
        ids=self.list.selection()
        selected=ids[0] if ids else None
        # Treeview queues selection events even when a refresh picks the same row.
        # Keep an explicitly highlighted document, especially a changed version.
        if event is not None and self.selected==selected:
            return
        previous=self.link_index() if self.selected==selected else None
        self.selected=selected
        self.link_table.delete(*self.link_table.get_children())
        item=self.row()
        if not item:
            self.title_line.configure(text="选择一个元件")
            self.origin.configure(text="从“添加元件”开始，填名称、型号和数量。",fg=MUTED)
            self.details.configure(text="保存后，点“关联资料”选手册或图纸。")
        else:
            self.title_line.configure(text=clean(item["name"]+"    "+item["model"],42))
            src=item["source"]
            state="关联原图" if src and source_matches(src) else "原图已移动或变化" if src else ""
            line=state+"    "+Path(src["path"]).name+"   "+src["label"] if src else "没有关联原图"
            self.origin.configure(text=clean(line,58),fg=WARN if src and state!="关联原图" else MUTED)
            self.details.configure(text=clean(item["note"],66) or "双击左侧条目打开首份资料，点“编辑”修改记录。")
            for i,file in enumerate(item["links"]):
                status=self.link_status(item,i)
                tag="changed" if status not in ("未见变化","内容一致") else "ok" if status=="内容一致" else ""
                self.link_table.insert("","end",iid=str(i),values=(Path(file["path"]).name,
                    file["kind"],file["page"] if file["path"].lower().endswith(".pdf") else "—",status),tags=(tag,))
        if item and item["links"]:
            self.prompt.place_forget()
            active=str(previous) if previous is not None and previous<len(item["links"]) else "0"
            self.link_table.selection_set(active)
            self.link_table.see(active)
        else:
            start="拖入文件或点“关联资料”" if self.can_drop else "点“关联资料”选择文件"
            self.prompt.configure(text=start+"\n可以设置 PDF 打开页" if item else "手册、图纸和记录都会显示在这里")
            self.prompt.place(relx=.5,rely=.55,anchor="center")
        self.choose_file()

    def choose_file(self,event=None):
        index=self.link_index()
        self.file_note.configure(text=clean(self.row()["links"][index]["path"],90) if index is not None else "双击资料行查看，取消关联会保留原文件。")
        self.enabled()

    def edit(self):
        if self.row() and not self.future:
            self.form=EntryForm(self,self.row(),self.row()["source"])

    def new(self):
        if not self.future:
            try:
                if self.source and scene_source(self.app,part=self.focus_part is not None)!=self.source:
                    raise ValueError("当前图纸或部件已改变，请重新打开清单。")
            except (ValueError,OSError) as exc:
                self.notice(str(exc),True)
                return
            self.form=EntryForm(self,None,self.source)

    def save_row(self,row,**changes):
        data.commit([(row["id"],row["rev"],{**row,**changes})])
        self.refresh(row["id"],clear=True)

    def remove(self):
        row=self.row()
        if not row or self.future:
            return
        if messagebox.askyesno("移除记录",f"从本机清单移除“{row['name']}”？\n关联的原图和资料都会保留。",parent=self,default="no"):
            try:
                data.commit([(row["id"],row["rev"],None)])
                self.refresh()
                self.notice("已移除这条记录，原件保留在原处。")
            except (OSError,ValueError) as e:
                self.notice(str(e),True)

    def attach(self):
        row=self.row()
        if not self.source or not row or self.future:
            return
        try:
            current=scene_source(self.app,part=self.focus_part is not None)
            if not current or current!=self.source:
                self.notice("当前图纸或所选部件已改变。请从新图纸或部件重新打开清单再关联。",True)
                return
        except (ValueError,OSError) as exc:
            self.notice(str(exc),True)
            return
        label=Path(self.source["path"]).name+"   "+self.source["label"]
        if messagebox.askyesno("关联当前",f"把“{row['name']}”的关联原图改为\n{label}？\n保存前请确认选择正确。",parent=self,default="no"):
            try:
                if not source_matches(self.source):
                    raise ValueError("源文件已发生变化，请先重新打开原图。")
                self.save_row(row,source=self.source)
                self.notice("已关联当前原图。")
            except (OSError,ValueError) as e:
                self.notice(str(e),True)

    def drop_link(self,value):
        row=self.row()
        if not row or self.future or self.grab_current():
            self.notice("请先选中一个元件，并完成当前操作。",True)
            return "refuse_drop"
        from transfer import dropped_paths
        try:
            path,=dropped_paths(self,value,limit=1)
            p=data.file_path(path,attachment=True)
        except (OSError,ValueError):
            self.notice("请一次拖入一份本机手册、图纸、模型、图片或日志。",True)
            return "refuse_drop"
        # Retain the original target until the user explicitly confirms the association.
        self.after_idle(self.link_file,row,p,None)
        return "copy"

    def link(self,index=None):
        row=self.row()
        if not row or self.future:
            return
        patterns=" ".join("*"+ext for ext in sorted(data.FILES|{s.upper() for s in data.FILES}))
        path=filedialog.askopenfilename(parent=self,title="选择本机资料，不会移动原文件",
                filetypes=[("可关联的资料",patterns),("PDF 手册","*.pdf *.PDF"),("全部文件","*")])
        if path:
            self.link_file(row,path,index)

    def link_file(self,row,path,index):
        if self.future or self.row()!=row or self.grab_current():
            self.notice("当前记录或操作已改变，请重新选择资料。",True)
            return
        try:
            p=data.file_path(path,attachment=True)
            data.file_info(p)
            if p.is_relative_to(self.app.reference_dir.name):
                raise ValueError("请先将临时文件另存到本机。")
            self.form=LinkForm(self,row,p,index)
        except (OSError,ValueError) as exc:
            self.notice(str(exc),True)

    def relink(self):
        if self.link_index() is not None:
            self.link(self.link_index())

    def accept(self):
        index=self.link_index()
        if index is None or self.future:
            return
        row=self.row()
        doc=row["links"][index]
        if messagebox.askyesno("确认资料版本","已核对这份资料并用当前版本更新记录？\n"+Path(doc["path"]).name+
                "\n只更新校验记录，文件不变。",parent=self,default="no"):
            self.form=LinkForm(self,row,Path(doc["path"]),index)
            self.form.save()

    def unlink(self):
        index=self.link_index()
        if index is None or self.future:
            return
        row=self.row()
        links=list(row["links"])
        item=links.pop(index)
        if messagebox.askyesno("取消关联","从当前元件移除资料链接？原文件会保留。\n"+Path(item["path"]).name,
                                parent=self,default="no"):
            try:
                self.save_row(row,links=links)
                self.notice("已取消关联，资料原件保留在原处。")
            except (ValueError,OSError) as exc:
                self.notice(str(exc),True)

    def default_action(self):
        if self.row() and self.row()["links"]:
            self.open_link()
        elif self.row() and self.row()["source"]:
            self.open_source()
        else:
            self.edit()

    def select_on_model(self):
        row=self.row()
        if self.future or not row or not row["source"]:
            return
        app=self.app
        src=row["source"]
        key=src["key"]
        try:
            if not source_matches(src):
                raise ValueError("关联原图已移动或变更，请核对原图和零件后重新关联。")
            if app.reader or app.task or app.grab_current():
                raise ValueError("请先完成当前任务或关闭操作窗口。")
            if app.ui.original()!=Path(src["path"]):
                raise ValueError("请点“打开原图”，在新窗口进入“部件”，按 Ctrl + I 再选择本条记录。")
            if app.mesh_panel and key.startswith("mesh-"):
                panel=app.mesh_panel
                if not panel.window or panel.closed:
                    raise ValueError("请等三维视窗加载完毕。")
                if panel.views and panel.views.store:
                    panel.views.store.current()
                matches=[k for k,node in panel.index.nodes.items() if mesh_identity(node)==key]
                if len(matches)!=1:
                    raise ValueError("当前部件路径缺失或重复，请手动选择原件核对。")
                ident=matches[0]
                if ident not in panel.index.drawable:
                    raise ValueError("此部件没有可显示的网格，请从部件列表查看原文件。")
                if ident not in panel.visible:
                    raise ValueError("这件元件已隐藏。请先用“全部显示”恢复需要的部件。")
                panel.set_selection({ident})
            elif app.assembly and key.startswith("body-"):
                panel=app.assembly
                if panel.proc or not panel.picker or not panel.picker.window:
                    raise ValueError("请在可以点选的三维部件视图中使用。")
                if not panel.stamp:
                    raise ValueError("无法核实实体版本，请重新打开本机 STEP。")
                from pair_data import checked
                checked(panel.stamp)
                ident=next((n for n in panel.bodies if key=="body-"+str(n)),None)
                if ident is None or clean(panel.names[ident])!=src["label"]:
                    raise ValueError("原图中的实体或名称已变化，请先核对。")
                if ident not in panel.visible:
                    raise ValueError("这件元件已隐藏。请先用“全部显示”恢复需要的部件。")
                panel.tree.selection_set(str(ident))
                panel.tree.see(str(ident))
                panel.tree.focus(str(ident))
                panel.selected()
            else:
                raise ValueError("请打开关联原图的“部件”视图，再按 Ctrl + I 选本条。")
        except (OSError,ValueError) as exc:
            self.notice(str(exc),True)
            return
        self.destroy()
        app.lift()
        panel.tree.focus_set()
        app.status.set("已在当前视图中选中  "+clean(row["name"],36)+"    ·    F 定位    Ctrl + I 回到清单")

    def open_source(self):
        if not self.row() or self.future:
            return
        source=self.row()["source"]
        if not source:
            return
        try:
            path=Path(source["path"])
            data.file_info(path)
            if not source_matches(source) and not messagebox.askyesno("原图有变化",
                    "原图文件已变动，部件可能不同。仍然打开当前原图吗？",parent=self,default="no"):
                return
            if path.suffix.lower() not in data.FILES or path.suffix.lower() in LOGS:
                raise ValueError("当前来源无法作为普通图纸打开。")
            self.app.browser.open_new(path)
            self.notice("已请求打开原图。")
        except (ValueError,OSError) as exc:
            self.notice(str(exc),True)

    def open_link(self):
        index=self.link_index()
        if index is None or self.future:
            return
        item=self.row()["links"][index]
        path=Path(item["path"])
        try:
            if not check_for_open(self,self.row(),index):
                return
            if path.suffix.lower()==".pdf":
                self.app.open_document_page(path,item["page"])
            elif path.suffix.lower() in LOGS:
                self.app.show_logs(path)
            else:
                self.app.browser.open_new(path)
            self.notice("已请求打开  "+path.name)
        except (ValueError,OSError) as exc:
            self.notice(str(exc),True)

    def ask(self):
        row=self.row()
        if not row or self.future:
            return
        files=[(i,f) for i,f in enumerate(row["links"]) if f["path"].lower().endswith(".pdf")]
        active=self.link_index()
        files.sort(key=lambda pair:pair[0]!=active)
        paths=[]
        for index,f in files:
            path=Path(f["path"])
            if path in paths:
                continue
            try:
                if check_for_open(self,row,index):
                    paths.append(path)
                else:
                    return
            except (ValueError,OSError):
                self.notice("资料已移动或不可读。请先更换文件，或从“资料问答”单独添加。",True)
                return
        if paths:
            from manual_qa_data import MAX_FILES
            if len(paths)>MAX_FILES:
                self.notice(f"每次最多查 {MAX_FILES} 份 PDF。请从“资料问答”单独添加。",True)
                return
            self.app.ask_manual(paths,page=files[0][1]["page"])

    def check_item(self):
        if self.row():
            return self.verify([self.row()])

    def check_all(self):
        if self.visible:
            self.verify(self.visible)

    def verify(self,rows):
        if self.future:
            return
        tasks=[(self.result_key(r,n),v) for r in rows for n,v in enumerate(r["links"])]
        if not tasks:
            self.notice("当前列表还没有关联资料。")
            return
        def work(stop):
            cache={}
            result={}
            for key,item in tasks:
                if stop.is_set():
                    raise InterruptedError
                path=item["path"]
                if path not in cache:
                    try:
                        stamp=file_id(path)
                        digest=data.fingerprint(path,stop)["digest"]
                        if stamp!=file_id(path):
                            raise ValueError
                        cache[path]=(digest,stamp)
                    except FileNotFoundError:
                        cache[path]=("找不到",None)
                    except InterruptedError:
                        raise
                    except (ValueError,OSError):
                        cache[path]=("不可读",file_id(path))
                digest,stamp=cache[path]
                state=digest if len(digest)!=64 else "内容一致" if item["digest"]==digest else "已变化"
                result[key]=(state,stamp)
            return result
        def done(results):
            self.results.update(results)
            bad=[k for k,(state,_) in results.items() if state!="内容一致"]
            first=bad[0][0] if bad else self.selected
            self.refilter(first)
            if bad and self.selected==first:
                self.link_table.selection_set(str(bad[0][2]))
                self.link_table.see(str(bad[0][2]))
            self.notice(f"已核对 {len(results)} 条资料链接，内容一致 {len(results)-len(bad)} 条，需处理 {len(bad)} 条。"
                        +("橙色条目需重新核对或更换文件。" if bad else ""),bool(bad))
        self.run(f"按文件内容核对 {len(tasks)} 条链接…",work,done)

    def export_csv(self):
        if self.future or not self.visible:
            return
        try:
            path=write_table(self,"元件清单",data.csv_rows(self.visible))
            if path:
                self.notice(f"已导出筛选中的 {len(self.visible)} 条记录。清单包含文件名，不包含本机绝对路径。")
        except FileExistsError:
            self.notice("请使用未被占用的新文件名。",True)
        except (OSError,ValueError,csv.Error) as exc:
            self.notice(str(exc),True)

    def template(self):
        if self.future:
            return
        try:
            if write_table(self,"元件清单模板",data.TEMPLATE):
                self.notice("模板含两条练习记录。用表格软件填写，另存为 CSV 后点“导入清单”。")
        except FileExistsError:
            self.notice("请使用未被占用的新文件名。",True)
        except (OSError,ValueError,csv.Error) as exc:
            self.notice(str(exc),True)

    def import_csv(self):
        if self.future:
            return
        name=filedialog.askopenfilename(parent=self,title="导入清单    ·    表头至少要有名称、数量",filetypes=[("清单","*.csv *.CSV")])
        if not name:
            return
        try:
            additions=data.import_csv(name)
            all_rows=list(self.items.values())
            keys={(r["group"].casefold(),r["name"].casefold(),r["model"].casefold()) for r in all_rows}
            fresh=[]
            for r in additions:
                ident=(r["group"].casefold(),r["name"].casefold(),r["model"].casefold())
                if ident not in keys:
                    keys.add(ident)
                    fresh.append(r)
            if not fresh:
                self.notice("没有新条目。项目、名称和型号相同的行会跳过，原有数量保留。")
                return
            example="\n".join(clean(r["name"]+"   "+r["model"]+"   × "+str(r["qty"]),42) for r in fresh[:4])
            if not messagebox.askyesno("导入元件",f"新增 {len(fresh)} 条，跳过同项目、名称和型号重复的 {len(additions)-len(fresh)} 条。"
                    f"\n只导入字段，不打开文件或导入关联。\n\n{example}\n\n确认导入？",parent=self,default="no"):
                return
            pending=[(data.new_id(),None,r) for r in fresh]
            data.commit(pending)
            self.refresh(pending[0][0],clear=True)
            self.notice(f"已导入 {len(fresh)} 条元件记录。")
        except (OSError,ValueError,csv.Error) as exc:
            self.notice(str(exc),True)


def file_id(path):
    try:
        st=data.file_info(Path(path))
        return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    except (OSError,ValueError):
        return None


def check_for_open(panel,row,i):
    state=panel.link_status(row,i)
    if state in ("找不到","不可读"):
        raise ValueError("无法打开资料。请用“更换文件”重新指定原件。")
    return state in ("内容一致","未见变化") or messagebox.askyesno(
        "资料版本","文件已发生变化。请核对版本与页码，继续打开？\n"+Path(row["links"][i]["path"]).name,
        parent=panel,default="no")
