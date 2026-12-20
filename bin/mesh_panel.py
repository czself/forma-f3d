"""装配树和点选。所有临时显示操作仅修改视图，保存原装配文件不受影响。"""

import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import ttk,filedialog

from mesh_scene import Index,file_index
from mesh_channel import MeshChannel

NAVY="#152e4d"
MUTED="#526783"


class MeshPanel(MeshChannel,ttk.Frame):
    def __init__(self,app,path,source):
        index=Index(path)
        self.standalone=source.suffix.casefold()==".glb"
        originals={} if self.standalone else file_index(source)
        super().__init__(app.side,padding=(10,9))
        self.index=index
        self.originals=originals
        self.app,self.path,self.source=app,path,source
        self.scratch=tempfile.TemporaryDirectory(prefix="forma-assembly-view-")
        self.root=Path(self.scratch.name)
        self.canvas=tk.Frame(app.stage,bg="#e7edf5")
        self.msg=tk.Label(self.canvas,bg="#e7edf5",fg=MUTED,text="正在准备装配树和三维点选…",font=("Sans",12))
        self.msg.place(relx=.5,rely=.5,anchor="center")
        self.init_channel()
        self.filter_id=None
        self.visible=set(index.drawable)
        self.selected=set()
        self.ghost=self.edge=self.measuring=False
        self.dims=None
        from geometry_job import Job
        self.gap_job=Job(self,self.gap_done,self.gap_failed)
        self.amount=0.
        self.cut_axis=None
        self.stack=[]
        self._rows={}
        self._by_key={}
        self._last_selection=()
        self._dirty=False
        self._drag_timer=None
        self.build()

    def build(self):
        app=self.app
        self.title=tk.StringVar()
        self.tip=tk.StringVar(value="单击模型选中，双击只看该件。Ctrl 可多选。")
        self.search=tk.StringVar()
        self.scope=tk.StringVar(value="全部")
        self.info=tk.StringVar(value="可选择装配分组或单个零件。")
        top=ttk.Frame(self)
        top.pack(fill="x",pady=(0,6))
        ttk.Label(top,textvariable=self.title,style="Heading.TLabel").pack(side="left")
        ttk.Button(top,text="返回",width=-4,command=self.close).pack(side="right")
        lookup=ttk.Frame(self)
        lookup.pack(fill="x",pady=(0,5))
        self.filter=ttk.Combobox(lookup,values=("全部","显示中","已隐藏","原图隐藏","无网格","网格不全","补显件"),state="readonly",
                                 width=7,textvariable=self.scope)
        self.filter.pack(side="right",padx=(5,0))
        self.entry=ttk.Entry(lookup,textvariable=self.search)
        self.entry.pack(side="left",expand=True,fill="x")
        self.entry.bind("<Return>",self.choose_first)
        self.search.trace_add("write",self.search_changed)
        self.scope.trace_add("write",self.search_changed)
        ttk.Label(self,text="按文件、实例或配置搜索   ·   双击单独看",foreground=MUTED).pack(anchor="w",pady=(0,5))
        footer=ttk.Frame(self)
        footer.pack(side="bottom",fill="x")
        wrap=round(302*app.scale_ui)
        tk.Label(footer,textvariable=self.info,fg=NAVY,bg="#f0f5fc",justify="left",anchor="w",
                 padx=7,pady=4,wraplength=wrap-18,height=2).pack(fill="x",pady=(6,3))
        details=ttk.Button(top,text="元件资料",width=-4,command=lambda:app.show_library(part=True),state="disabled")
        details.pack(side="right",padx=4)
        self.buttons={"元件资料":details}
        tools=ttk.Frame(footer)
        tools.pack(fill="x")
        for row,entries in enumerate([
            [("单独看",self.isolate),("隐藏",self.hide),("显示",self.reveal),("恢复",self.reset)],
            [("同名件",self.select_same),("定位",self.zoom),("另开",self.open_selection),("更多",self.menu)],
            [("原文件",self.open_source),("导出所选",self.export),("清单 CSV",self.bom),("AI 看所选",self.ask_selection)]
        ]):
            stride=12//len(entries)
            for col,(label,command) in enumerate(entries):
                btn=ttk.Button(tools,text=label,width=-2,command=command,
                               style="Mesh.Primary.TButton" if label in ("单独看","AI 看所选") else "Mesh.TButton")
                btn.grid(row=row,column=col*stride,columnspan=stride,padx=2,pady=2,sticky="ew")
                self.buttons[label]=btn
        for i in range(12):
            tools.columnconfigure(i,weight=1,uniform="cell")
        style=ttk.Style(self)
        style.configure("Mesh.TButton",padding=(3,5))
        style.configure("Mesh.Primary.TButton",padding=(4,5))
        self.slider=ttk.Frame(footer)
        self.slide_title=tk.StringVar()
        self.step=tk.DoubleVar(value=0)
        self.scale=ttk.Scale(self.slider,variable=self.step,from_=0,to=100,command=self.drag)
        ttk.Label(self.slider,textvariable=self.slide_title,foreground="#1262bf",width=10).pack(side="left")
        self.scale.pack(side="left",fill="x",expand=True)
        self.reverse=ttk.Button(self.slider,text="反向",width=-3,command=self.flip)
        self.reverse.pack(side="right")
        self.inverted=False
        self.notice=tk.Label(footer,textvariable=self.tip,anchor="w",justify="left",wraplength=wrap,
                             height=2,fg=MUTED,bg="white")
        self.notice.pack(fill="x",pady=(4,0))
        grid=ttk.Frame(self)
        grid.pack(fill="both",expand=True)
        tree=self.tree=ttk.Treeview(grid,columns=("state",),show="tree headings",selectmode="extended",height=5)
        tree.heading("#0",text="装配和零件")
        tree.heading("state",text="状态")
        tree.column("#0",width=round(225*app.scale_ui),minwidth=125)
        tree.column("state",width=round(60*app.scale_ui),minwidth=46,anchor="center",stretch=False)
        bar=ttk.Scrollbar(grid,orient="vertical",command=tree.yview)
        hbar=ttk.Scrollbar(grid,orient="horizontal",command=tree.xview)
        bar.grid(row=0,column=1,sticky="ns")
        hbar.grid(row=1,column=0,sticky="ew")
        grid.columnconfigure(0,weight=1)
        grid.rowconfigure(0,weight=1)
        tree.grid(row=0,column=0,sticky="nsew")
        tree.configure(yscrollcommand=bar.set,xscrollcommand=hbar.set)
        tree.tag_configure("hidden",foreground="#8291a5")
        tree.tag_configure("missing",foreground="#a65121")
        tree.tag_configure("group",foreground="#175aab")
        tree.bind("<<TreeviewSelect>>",self.changed)
        tree.bind("<Double-Button-1>",self.double)
        tree.bind("<Return>",lambda _:self.isolate())
        tree.bind("<Control-Return>",self.open_selection)
        tree.bind("<Button-3>",self.menu)
        tree.bind("<Delete>",lambda _:self.hide())
        tree.bind("i",lambda _:self.isolate())
        tree.bind("h",lambda _:self.hide())
        tree.bind("f",lambda _:self.zoom())
        tree.bind("<Control-f>",lambda _:self.entry.focus_set())
        self.canvas.bind("<Configure>",self.resize)
        self.populate()

    def start(self):
        a=self.app
        self.init_views(self.source,"mesh")
        actions=[("返回三维",self.close),("框选部件",self.box_select),("全部显示",self.reset),("命名视图",self.views.open),("按原图显示",self.original),
                 ("撤销显示",self.undo),("爆炸视图",self.explode),("装配编号图",self.numbered),("安装坐标",self.coordinates),("淡化其他",self.fade),
                 ("近似测距",self.measure),("剖切",self.section),("边线",self.edges)]
        from sw_inspector import inspect_document
        if self.standalone:
            if len(self.index.drawable)>=2:
                actions.append(("两件间距",self.gap))
        else:
            actions.append(("设计树",lambda:inspect_document(a,self.source)))
        if self.source.suffix.casefold()==".sldasm":
            actions.extend([("装配明细",lambda:inspect_document(a,self.source,"bom")),
                            ("两件间距",self.gap)])
        actions.extend((t,lambda name=v:self.send("view",name)) for t,v in [
            ("正视","front"),("右视","right"),("俯视","top"),("轴测","iso"),("正交","ortho"),("复位","iso"),
            ("后视","back"),("左视","left"),("仰视","bottom")])
        actions.extend([("问当前视图",lambda:self.capture("ask")),("存图",lambda:self.capture("save")),
                        ("全屏",a.fullscreen)])
        a.switch("view",self.canvas,actions)
        a.mesh_panel=self
        data=a.sw_files.get(self.path,(None,{}))[1]
        suffix=("历史三维 " if data.get("stale") else "留存三维 ")+data["retained"]+"   ·   " if data.get("retained") else ""
        a.title(f"{self.source.name}   ·   {suffix}部件   ·   Forma + F3D")
        a.side.configure(width=round(330*a.scale_ui))
        a.side.pack(side="left",fill="y",before=a.stage)
        self.pack(fill="both",expand=True)
        a.update_idletasks()
        a.status.set("正在准备三维点选，原文件保持不变。")
        self.launch()

    def search_changed(self,*_):
        if self.filter_id:
            self.after_cancel(self.filter_id)
        self.filter_id=self.after(130,self.populate)

    def populate(self):
        if self.filter_id:
            self.after_cancel(self.filter_id)
            self.filter_id=None
        tree=self.tree
        filters={"显示中":self.visible,"已隐藏":self.index.drawable-self.visible,
                 "原图隐藏":{k for k,n in self.index.nodes.items() if n.hidden},
                 "无网格":self.index.unavailable,"网格不全":self.index.partial,"补显件":self.index.recovered}
        subset=filters.get(self.scope.get())
        query=self.search.get()
        matches=self.index.find(query,subset)
        flat=bool(query.strip() or subset is not None)
        expanded={v for k,v in self._rows.items() if not isinstance(v,int) and tree.item(k,"open")}
        tree.delete(*tree.get_children())
        self._rows.clear()
        self._by_key.clear()
        rows={}
        width=0
        for k in sorted(matches, key=lambda i:self.index.nodes[i].path):
            item=self.index.nodes[k]
            parent=""
            if not flat:
                for depth in range(1,len(item.path)):
                    p=item.path[:depth]
                    if p not in rows:
                        ident="g"+str(len(rows))
                        rows[p]=ident
                        self._rows[ident]=p
                        tree.insert(parent,"end",iid=ident,text=p[-1],open=p in expanded,tags=("group",))
                        width=max(width,len(p[-1])*11+depth*18)
                    parent=rows[p]
            iid="n"+str(k)
            self._rows[iid]=k
            self._by_key[k]=iid
            label=item.path[-1]
            width=max(width,len(label)*11+len(item.path)*18)
            tree.insert(parent,"end",iid=iid,text=label)
        tree.column("#0",width=round(max(220,min(620,width))*self.app.scale_ui))
        self.update_list()
        self.set_selection(self.selected&matches,move=False)

    def choose_first(self,_=None):
        self.populate()
        if self._by_key:
            self.set_selection({next(iter(self._by_key))})
            self.tree.focus_set()
        else:
            self.tip.set("未找到匹配项，请换个关键词。")
        return "break"

    def update_list(self):
        self.title.set(f"部件  {len(self.visible)} / {len(self.index.drawable)}")
        for iid,entry in self._rows.items():
            if isinstance(entry,int):
                show=entry in self.visible
                missing=entry in self.index.unavailable
                partial=entry in self.index.partial
                label="无网格" if missing else "隐藏" if not show else "不全" if partial else "补显" if entry in self.index.recovered else "显示"
                tags=("missing",) if missing or partial else () if show else ("hidden",)
            else:
                members=self.index.branches[entry]
                label=str(sum(k in self.visible for k in members))+" / "+str(len(members))
                tags=("group",)
            self.tree.item(iid,values=(label,),tags=tags)

    def choose_row(self,iid):
        if iid:
            self.tree.selection_set(iid)
            self.changed()

    def double(self,event):
        row=self.tree.identify_row(event.y)
        if row and "indicator" not in self.tree.identify_element(event.x,event.y):
            self.choose_row(row)
            self.isolate()
        return "break"

    def changed(self,_=None):
        rows=self.tree.selection()
        if self._last_selection==rows:
            return
        self._last_selection=rows
        all_ids=set()
        for iid in rows:
            item=self._rows.get(iid)
            if isinstance(item,int):
                all_ids.add(item)
            elif item is not None:
                all_ids.update(self.index.branches[item])
        self.selected=all_ids
        self.describe()
        self.defer()

    def describe(self):
        s=self.selected
        if len(s)==1:
            node=self.index.nodes[next(iter(s))]
            status="原图隐藏" if node.hidden else "原图显示"
            source={"retained":"上次引用","part":"原零件","solid":"实体","subassembly":"子装配"}.get(node.recovered)
            if source:
                status+=" · "+source+"补显"
            if node.partial:
                status+=" · 网格不全"
            config=(" · "+node.config[:18]) if node.config else ""
            self.info.set(f"{node.name[:32]}\n{status}{config}")
            self.tip.set("双击单独看，点「另开」可与总装并排查看。" if node.available else
                         "此实例没有可读网格。仍可尝试打开原文件。")
            if node.partial:
                self.tip.set("此处网格不完整，外形可能失真。请检查原零件或 STEP。")
        elif s:
            self.info.set(f"已选 {len(s)} 个实例    当前可见 {len(s&self.visible)} 个\n"
                          f"对应 {len({self.index.nodes[k].name for k in s})} 个零件文件")
            if len(s)==2 and s<=self.visible:
                self.tip.set("点「两件间距」可在原装配位置估算两个网格的最近距离。")
        else:
            self.info.set(f"在图中单击或从树中选择\n{len(self._by_key)} 个实例    可按住 Ctrl 多选")
        for name in ("单独看","隐藏","显示","定位","导出所选","AI 看所选"):
            self.buttons[name].state(["!disabled" if s&self.index.drawable else "disabled"])
        self.buttons["元件资料"].state(["!disabled" if len(s)==1 and not self.standalone else "disabled"])
        self.buttons["另开"].state(["!disabled" if s and s<=self.index.drawable else "disabled"])
        for name in ("同名件","原文件"):
            enable=len(s)==1 if name=="同名件" else bool(self.source_file())
            self.buttons[name].state(["!disabled" if enable else "disabled"])

    def set_selection(self,ids,move=True):
        if ids and not ids.issubset(self._by_key):
            self.search.set("")
            self.scope.set("全部")
            self.selected=set()
            self.populate()
        self.selected=ids&set(self._by_key)
        rows=tuple(self._by_key[k] for k in sorted(self.selected))
        self.tree.selection_set(rows)
        self._last_selection=self.tree.selection()
        if rows and move:
            self.tree.see(rows[0])
            self.tree.focus(rows[0])
        self.describe()
        self.defer()

    def defer(self):
        if not self._dirty and not self.closed:
            self._dirty=True
            self.idle_id=self.after_idle(self.flush)

    def flush(self):
        self.idle_id=None
        self._dirty=False
        if not self.closed and self.window:
            self.push(False)

    def source_file(self):
        rows=self.tree.selection()
        if len(rows)!=1 or rows[0] not in self._rows:
            return None
        item=self._rows[rows[0]]
        return self.index.original(item,self.originals,self.source.parent)

    def open_source(self):
        path=self.source_file()
        if path:
            self.app.browser.open_new(path)
        else:
            self.tip.set("原件不存在或有同名冲突。请选择单个文件。")

    def open_selection(self,event=None):
        ids=set(self.selected)
        if not ids or not ids<=self.index.drawable:
            self.tip.set("请选有显示网格的部件。可以按 Ctrl 多选。")
            return "break"
        label=Path(self.index.nodes[next(iter(ids))].name).stem if len(ids)==1 else f"{len(ids)}件"
        name="所选部件-"+label[:44]+".glb"
        try:
            # 子窗口继承一份只读文件描述符，可独立于原装配关闭或切换。
            script=Path(__file__).resolve().with_name("forma-f3d-studio.py")
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                model=Path(temp)/"selection.glb"
                self.index.subset(ids,model,keep_tree=True,include_missing=False)
                with model.open("rb") as stream:
                    child=subprocess.Popen([sys.executable,script,"--mesh-stdin",name],stdin=stream,
                                           start_new_session=True)
            self.app.browser._watch(child,"部件独立窗口")
            self.tip.set(f"已另开 {len(ids)} 个部件。可近似测量、查看图册或另存 GLB。")
        except (OSError,ValueError,KeyError,IndexError,struct.error) as exc:
            self.tip.set(f"未能打开所选网格。{exc}")
        return "break"

    def select_same(self):
        if len(self.selected)==1:
            k=next(iter(self.selected))
            self.set_selection(set(self.index.part_files[self.index.nodes[k].name.casefold()]))

    def menu(self,event=None,at=None):
        if event:
            row=self.tree.identify_row(event.y)
            if row and row not in self.tree.selection():
                self.choose_row(row)
        p=self.source_file()
        if getattr(self,"popup",None):
            self.popup.destroy()
        self.popup=menu=tk.Menu(self,tearoff=False,font=("Sans",10))
        for title,cb in (("单独看",self.isolate),("定位所选",self.zoom),("淡化其他",self.fade),("隐藏所选",self.hide),("显示所选",self.reveal),
                         ("选择同名零件",self.select_same),("恢复整机",self.reset)):
            enabled=bool(self.selected) or title=="恢复整机"
            if title=="选择同名零件":
                enabled=len(self.selected)==1
            menu.add_command(label=title,command=cb,state="normal" if enabled else "disabled")
        menu.add_separator()
        from sw_inspector import inspect_document
        menu.add_command(label="新窗口看所选网格",command=self.open_selection,accelerator="Ctrl + 回车",
                         state="normal" if self.selected and self.selected<=self.index.drawable else "disabled")
        menu.add_command(label="安装坐标…",command=self.coordinates)
        menu.add_command(label="查看原件设计树",command=lambda:inspect_document(self.app,p),state="normal" if p else "disabled")
        for name,cb in (("单独打开原文件",self.app.browser.open_new),("打开所在文件夹",self.app.browser.open_folder),
                        ("另存原文件副本",self.app.browser.save_copy),("复制文件路径",self.app.browser.copy_path)):
            menu.add_command(label=name,command=lambda f=cb:f(p),state="normal" if p else "disabled")
        menu.add_separator()
        menu.add_command(label="两件间距",command=self.gap,
                         state="normal" if len(self.selected)==2 and self.selected<=self.visible else "disabled")
        menu.add_command(label="框选部件",command=self.box_select,accelerator="Shift + 拖动")
        menu.add_command(label="元件资料",command=lambda:self.app.show_library(part=True),
                         state="normal" if len(self.selected)==1 and not self.standalone else "disabled")
        menu.add_command(label="命名视图",accelerator="F8",command=self.views.open)
        menu.add_command(label="导出所选 GLB",command=self.export,state="normal" if self.selected else "disabled")
        menu.add_command(label="AI 读当前画面",command=lambda:self.capture("ask"))
        btn=self.buttons["更多"]
        x,y=(event.x_root,event.y_root) if event else (btn.winfo_rootx(),btn.winfo_rooty()+btn.winfo_height())
        try:
            menu.tk_popup(*(at or (x,y)))
        finally:
            menu.grab_release()
        return "break"

    def view_geometry(self):
        return ([(n.key,n.path,n.files,n.bounds,n.config,n.hidden,n.available)
                 for n in self.index.nodes.values()],self.index.drawable,self.index.nodes)

    def view_fields(self):
        self.flush_pending_drag()
        return dict(visible=sorted(self.visible),selected=sorted(self.selected),amount=self.amount,
                    edge=self.edge,ghost=self.ghost,axis=self.cut_axis,
                    ratio=self.step.get()/100 if self.cut_axis else .5,
                    reverse=bool(self.cut_axis and self.inverted))

    def flush_pending_drag(self):
        if self._drag_timer:
            self.after_cancel(self._drag_timer)
            self.flush_drag()

    def restore_fields(self,state):
        self.flush_pending_drag()
        self.edge=state["edge"]
        self.ghost=state["ghost"]
        if self.filter_id or self.search.get() or self.scope.get()!="全部":
            self.search.set("")
            self.scope.set("全部")
            self.populate()
        self.set_selection(set(state["selected"]))
        self.view(state["visible"],state["amount"])
        if state["axis"]:
            self.cut_axis=state["axis"]
            self.inverted=state["reverse"]
            self.slide_title.set("剖切 "+self.cut_axis)
            self.step.set(100*state["ratio"])
            self.slider.pack(fill="x",before=self.notice,pady=(4,0))
            self.reverse.pack(side="right")
            self.send("cut",self.cut_axis,state["ratio"],self.inverted)

    def checkpoint(self):
        item=(frozenset(self.visible),self.amount)
        if not self.stack or self.stack[-1]!=item:
            self.stack.append(item)
            self.stack=self.stack[-16:]

    def view(self,ids,amount=0.,remember=True):
        ids=set(ids)&self.index.drawable
        if not ids:
            self.tip.set("至少保留一个有网格的实例。")
            return False
        if remember and (self.visible!=ids or self.amount!=amount):
            self.checkpoint()
        self.visible=ids
        self.amount=amount
        self.cut_axis=None
        self.send("cut",None)
        self.set_measure(False)
        self.slider.pack_forget()
        if amount:
            self.reverse.pack_forget()
            self.slide_title.set("分开程度")
            self.step.set(100*amount)
            self.slider.pack(fill="x",before=self.notice,pady=(4,0))
        if self.scope.get() in ("显示中","已隐藏"):
            self.populate()
        self.update_list()
        self.describe()
        self.push(True)
        self.tip.set(f"显示 {len(ids)} 个实例。按 Esc 或点“恢复”返回整机。")
        return True

    def push(self,fit):
        if self.window:
            self.send("state",sorted(self.visible),sorted(self.selected),self.amount,self.ghost,self.edge,fit)

    def isolate(self):
        return self.view(self.selected)

    def hide(self):
        return self.view(self.visible-self.selected,self.amount)

    def reveal(self):
        return self.view(self.visible|self.selected,self.amount)

    def original(self):
        self.set_selection(set())
        self.view(self.index.stored)

    def reset(self):
        self.set_selection(set())
        self.ghost=False
        self.view(self.index.drawable)

    def undo(self):
        if self.stack:
            ids,amount=self.stack.pop()
            self.view(ids,amount,False)
        else:
            self.tip.set("没有更早的显示状态。")

    def explode(self):
        self.checkpoint()
        self.set_measure(False)
        self.cut_axis=None
        self.send("cut",None)
        self.reverse.pack_forget()
        self.slide_title.set("分开程度")
        self.amount=0. if self.amount else .55
        self.step.set(100*self.amount)
        if self.amount:
            self.slider.pack(fill="x",before=self.notice,pady=(4,0))
            self.tip.set("拖动滑块调整分开程度。仅改变画面，导出使用原位置。")
        else:
            self.slider.pack_forget()
            self.tip.set("已复原位置。")
        self.push(True)

    def fade(self):
        if not self.selected:
            self.tip.set("请选择要保留高亮的零件。")
            return
        self.ghost=not self.ghost
        self.push(False)

    def edges(self):
        self.edge=not self.edge
        self.push(False)

    def zoom(self):
        if not self.selected&self.visible:
            self.reveal()
        self.send("fit")

    def drag(self,_):
        if self._drag_timer:
            self.after_cancel(self._drag_timer)
        self._drag_timer=self.after(65,self.flush_drag)

    def flush_drag(self):
        self._drag_timer=None
        if self.closed or not self.slider.winfo_manager():
            return
        value=self.step.get()/100
        if self.cut_axis:
            self.send("cut",self.cut_axis,value,self.inverted)
        else:
            self.amount=value
            self.push(True)

    def section(self):
        if self.amount:
            self.view(self.visible)
        self.set_measure(False)
        axis={None:"X","X":"Y","Y":"Z","Z":None}[self.cut_axis]
        self.cut_axis=axis
        self.inverted=False
        if axis:
            self.slide_title.set("剖切 "+axis)
            self.step.set(50.)
            self.slider.pack(fill="x",before=self.notice,pady=(4,0))
            self.reverse.pack(side="right")
            self.tip.set("再次点“剖切”换轴。依次为 X、Y、Z、关闭。")
        else:
            self.slider.pack_forget()
        self.send("cut",axis,.5,False)

    def flip(self):
        if self.cut_axis:
            self.inverted=not self.inverted
            if self._drag_timer:
                self.after_cancel(self._drag_timer)
            self.flush_drag()

    def gap(self):
        if self.gap_job.proc:
            self.gap_job.stop()
            self.gap_failed("已取消两件间距计算。")
            return
        if len(self.selected)!=2 or self.selected-self.visible:
            return self.gap_failed("按住 Ctrl 选两个可见零件，再点「两件间距」。")
        if self.amount or self.cut_axis:
            self.view(self.visible)
        self.gap_ids=tuple(sorted(self.selected))
        self.gap_failed("正在查找两个零件的最近表面…  再点「两件间距」可取消。")
        try:
            self.gap_job.run([Path(__file__).with_name("step-tool"),"mesh-clearance",self.path],
                             self.index.gap_input(self.gap_ids),timeout=35)
        except (OSError,ValueError) as exc:
            self.gap_failed(str(exc))

    def gap_failed(self,text):
        self.tip.set(text)
        self.app.status.set(text)

    def gap_done(self,response):
        if (self.closed or tuple(sorted(self.selected))!=self.gap_ids or self.amount or self.cut_axis
                or self.selected-self.visible or self.app.reader):
            return
        data=json.loads(response)
        distance=data["distance"]
        a,b=data["points"]
        if not 0<=distance<=1e9 or abs(math.dist(a,b)-distance)>1e-5:
            raise ValueError("间距结果无效。")
        if distance<1e-6:
            self.gap_failed("两件网格接触或相交，表面间距约 0 mm。需转为实体才能判断干涉体积。")
            return
        if not self.measuring:
            self.set_measure(True)
        d=self.dims
        if not d.fresh():
            return
        from dimensions import LIMIT
        if len(d.history.rows)>=LIMIT:
            self.gap_failed("测量记录已满，请先删除一条。")
            return
        d.history.select()
        for point in (a,b):
            d.history.pick({"point":point,"kind":"surface"})
        d.update_reading()
        note="两件网格最近距离，不判断实体包含和干涉体积。"
        d.note.set(note)
        self.app.status.set(f"表面最近距离 ≈ {distance:.5g} mm    "+note)

    def set_measure(self,enable):
        previous=self.measuring
        self.measuring=enable
        if enable:
            if self.dims is None:
                from mesh_dimensions import MeshDimensions
                self.dims=MeshDimensions(self)
            self.dims.begin()
        else:
            if self.dims and previous:
                self.dims.end()
            self.send("measure",False)
            self.app.status.set("单击选中    双击单独看    左键拖动旋转    滚轮缩放    H 隐藏    Esc 恢复")

    def capture(self,action):
        if self.measuring and action=="save" and self.dims.history.rows:
            return self.dims.save_png()
        return super().capture(action)

    def coordinates(self):
        from reference_frame import open_coordinates
        return open_coordinates(self.app,self,self.dims if self.measuring else None)

    def measure(self):
        if self.amount:
            self.view(self.visible)
        self.set_measure(not self.measuring)
        self.tip.set("在可见表面点两次，读数为网格近似值。再次点按钮结束。" if self.measuring else "已退出测距。")

    def received(self,data):
        if data.get("ready"):
            self.window=int(data["window"])
            self.msg.place_forget()
            self.resize()
            self.push(True)
            self.set_measure(self.measuring)
            if getattr(self,"focus_after_open",False):
                self.zoom()
            if self.cut_axis:
                self.flush_drag()
        elif data.get("error"):
            self.fail(data["error"])
        elif data.get("updated"):
            self.version+=1
        elif "picked" in data and not self.app.reader:
            k=data["picked"]
            if k is None:
                self.set_selection(set())
            elif k in self.visible:
                self.set_selection(self.selected^{k} if data.get("add") else {k})
                if data.get("isolate") and not data.get("add"):
                    self.isolate()
        elif "key" in data:
            if data["key"]=="Escape":
                self.app.escape()
            elif self.measuring and not self.app.reader:
                key=data["key"].lower()
                if key=="f12":
                    self.capture("save")
                elif key in ("z","y","delete"):
                    self.dims.change({"z":"undo","y":"redo","delete":"delete"}[key])
            elif not self.app.reader:
                fn={"h":self.hide,"i":self.isolate,"f":self.zoom,"delete":self.hide,
                    "z":self.undo,"f12":lambda:self.capture("save")}.get(data["key"].lower())
                if fn:
                    fn()
        elif "meshPoint" in data and self.measuring:
            self.dims.pick(data["meshPoint"])
        elif "dimshot" in data and self.dims:
            self.dims.captured(data)
        elif "capture" in data:
            self.captured(data["capture"],data.get("ok"))

    def ask_selection(self):
        if not self.window or self.waiting or self.app.task:
            self.tip.set("请等三维视图准备好再取图。")
            return
        if self.selected-self.index.drawable:
            self.tip.set("选区含无网格的实例，请选取有显示数据的部件。")
            return
        if self.isolate():
            self.capture("selected")

    def output(self,kind,ext,writer):
        name=filedialog.asksaveasfilename(parent=self.app,title=kind+"，请选择新文件",
                       initialfile=f"{self.source.stem}-{kind}{ext}",defaultextension=ext,
                       filetypes=[(kind,"*"+ext)],confirmoverwrite=False)
        if not name:
            return
        target=Path(name)
        if target.suffix.lower()!=ext:
            self.app.error("文件名需要以 "+ext+" 结尾。")
            return
        try:
            # Complete the file in a private directory on the same filesystem.
            # Linking to the final path is exclusive even if it changes during writing.
            with tempfile.TemporaryDirectory(dir=target.parent,prefix=".forma-") as folder:
                tmp=Path(folder)/("output"+ext)
                msg=writer(tmp)
                os.link(tmp,target)
        except FileExistsError:
            self.app.error("同名文件已经存在，请换一个文件名。")
        except (OSError,KeyError,TypeError,IndexError,ValueError,OverflowError,struct.error) as exc:
            self.app.error(f"无法导出{kind}。\n{exc}")
        else:
            self.app.status.set(f"{msg}    {target}")

    def export(self):
        ids=self.selected & self.index.drawable
        if not ids or self.selected-ids:
            self.tip.set("请选择有网格的实例。缺少显示数据的实例无法导出。")
            return
        def write(path):
            self.index.subset(ids,path)
            return f"已按原位置导出 {len(ids)} 个实例的 GLB 显示网格"
        self.output("所选部件",".glb",write)

    def bom(self):
        def write(path):
            n=self.index.write_bom(path,self.visible)
            return f"已导出 {n} 行装配清单，含未显示的实例"
        self.output("装配清单",".csv",write)

    def escape(self):
        if self.measuring:
            self.set_measure(False)
            self.tip.set("已结束测距。")
        elif self.cut_axis or self.amount or self.selected or self.visible!=self.index.drawable or self.ghost:
            self.reset()
        else:
            self.app.attributes("-fullscreen",False)

    def fail(self,message):
        self.stop()
        self.msg.configure(text=message)
        self.msg.place(relx=.5,rely=.5,anchor="center")
        self.app.status.set(message)
        self.tip.set("可继续用装配树查找原件、导出网格和清单。")

    def close(self,restore=True):
        if self.closed:
            return
        self.closed=True
        self.gap_job.stop()
        if self.app.reader and getattr(self.app.reader,"mesh_panel",None) is self:
            self.app.reader.close(restore=False)
        self.stop()
        if self.dims:
            self.dims.close()
            self.dims=None
        self.canvas.destroy()
        self.destroy()
        self.scratch.cleanup()
        if self.app.mesh_panel is self:
            self.app.mesh_panel=None
        if restore:
            self.app.show_model(self.path,"view")

