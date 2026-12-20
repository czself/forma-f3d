"""装配设计中的预览、替换和原件明细。独立脚本与对话框均不调用模型。"""
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

import layout_extra as extra
import layout_model as model
import layout_source as source_files
import mate_rules
from properties_panel import center_window, tree, write_table
from viewport import Viewport

MUTED="#516781"
INK="#154477"


class Dialog(tk.Toplevel):
    def __init__(self,owner,title,width,height):
        super().__init__(owner)
        self.owner=owner
        self.scale=owner.app.scale_ui
        self.transient(owner)
        self.title(title+"    ·    装配设计")
        center_window(self,owner.app,width,height)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.note=tk.StringVar(self)
        self.panel=ttk.Frame(self,padding=(14,12))
        self.panel.pack(fill="both",expand=True)

    def take_focus(self):
        self.update_idletasks()
        self.grab_set()
        self.focus_set()

    def close(self):
        self.grab_release()
        self.owner.modal=None
        self.destroy()
        self.owner.grab_set()


class InventoryDialog(Dialog):
    """按工程原件分组，并能展开定位到某个实例。"""
    def __init__(self,owner):
        super().__init__(owner,"原件明细表",866,552)
        self.minsize(min(round(650*self.scale),self.winfo_screenwidth()-42),
                     min(round(410*self.scale),self.winfo_screenheight()-92))
        self.groups=extra.inventory(owner.parts,owner.report)
        top=ttk.Frame(self.panel)
        top.pack(fill="x",pady=(0,5))
        ttk.Label(top,text="原件明细表",style="Heading.TLabel").pack(side="left")
        ttk.Label(top,text=f"{len(self.groups)} 种原件    {len(owner.parts)} 个实例    {owner.report['bodies']} 个实体",
                  foreground=INK).pack(side="left",padx=(16,0))
        self.export_button=ttk.Button(top,text="导出 CSV",command=self.export,style="Primary.TButton")
        self.export_button.pack(side="right")
        ttk.Label(self.panel,text="按工程中的原件编号合并。复制和阵列共享原件，分别导入的文件单独计数。",
                  foreground=MUTED).pack(anchor="w",pady=(0,12))
        bottom=ttk.Frame(self.panel)
        bottom.pack(side="bottom",fill="x",pady=(10,0))
        ttk.Button(bottom,text="关闭",width=-4,command=self.close).pack(side="right")
        self.solo=ttk.Button(bottom,text="单独看",width=-6,command=lambda:self.locate(True))
        self.solo.pack(side="right",padx=6)
        self.jump=ttk.Button(bottom,text="定位到装配",width=-8,command=self.locate)
        self.jump.pack(side="right")
        ttk.Label(bottom,textvariable=self.note,width=1,foreground=INK).pack(side="left",fill="x",expand=True)
        self.note.set("在上方选一行，下方双击实例可以定位。")
        ttk.Label(self.panel,text="按原件汇总",foreground=INK).pack(anchor="w",pady=(0,4))
        self.summary=tree(self.panel,[("asset","原件编号",81),("name","代表名称",110),("count","数量",54),
                                      ("per","每件实体",80),("all","实体总数",80),("ids","对应实例编号",196)],self.scale)
        self.summary.configure(selectmode="browse",height=2)
        self.title_detail=tk.StringVar(self)
        ttk.Label(self.panel,textvariable=self.title_detail,foreground=INK).pack(anchor="w",pady=(10,5))
        self.details=tree(self.panel,[("number","编号",52),("name","实例名称",122),
                                     ("dims","放置后外形 · mm",182),("center","外形中心 X / Y / Z · mm",240)],self.scale)
        self.details.configure(selectmode="browse",height=4)
        current=owner.parts[owner.selected]["asset"]
        for row in list(extra.bill_rows(self.groups))[1:]:
            self.summary.insert("","end",iid=str(row[0]),values=row[:6])
        self.summary.selection_set(str(current))
        self.summary.see(str(current))
        self.summary.bind("<<TreeviewSelect>>",self.members)
        self.details.bind("<Double-1>",lambda e:self.locate() if self.details.identify_row(e.y) else None)
        self.details.bind("<Return>",lambda _:self.locate())
        self.members()
        self.take_focus()

    def members(self,_event=None):
        picked=self.summary.selection()
        if not picked:
            return
        ids=next(row["ids"] for row in self.groups if row["asset"]==int(picked[0]))
        self.title_detail.set(f"原件 {picked[0]}    ·    {len(ids)} 个实例")
        self.details.delete(*self.details.get_children())
        for i in ids:
            info=self.owner.report["components"][i-1]
            centre="   /   ".join(f"{v:.5g}" for v in extra.center(info))
            self.details.insert("","end",iid=str(i),values=(i,self.owner.parts[i-1]["name"],
                                                             self.owner.size(info["size"]),centre))
        active=self.owner.selected+1
        key=str(active if active in ids else ids[0])
        self.details.selection_set(key)
        self.details.see(key)

    def locate(self,solo=False):
        selected=self.details.selection()
        if selected:
            self.close()
            self.owner.locate(int(selected[0])-1,solo=solo)

    def export(self):
        try:
            out=write_table(self,"装配原件明细",extra.bill_rows(self.groups))
            if out:
                self.note.set("已保存    "+out.name)
                self.owner.note.set("明细表已保存到 "+str(out))
        except (ValueError,OSError) as error:
            self.note.set("未能保存。"+str(error))


class ChangeDialog(Dialog):
    """预览和装配共用几何内核。确认时直接接收已回读的临时 STEP。"""
    def __init__(self,owner,*,replace=False):
        title="替换原件" if replace else "复制阵列"
        super().__init__(owner,title,1010,574)
        self.minsize(min(round(760*self.scale),self.winfo_screenwidth()-42),
                     min(round(520*self.scale),self.winfo_screenheight()-92))
        self.replace=replace
        self.selection=owner.selected
        self.source=owner.parts[self.selection]
        self.proposed=self.path=self.report=None
        self.busy=False
        self.watch_id=None
        self.inputs=[]
        self.filename=None
        self.head=ttk.Frame(self.panel)
        self.head.pack(fill="x",pady=(0,9))
        ttk.Label(self.head,text=title,style="Heading.TLabel").pack(side="left")
        ttk.Label(self.head,text=f"{self.selection+1} 号    ·    {self.source['name']}    ·    原件 {self.source['asset']}",
                  width=1,foreground=INK).pack(side="left",fill="x",expand=True,padx=14)
        footer=ttk.Frame(self.panel)
        footer.pack(side="bottom",fill="x",pady=(10,0))
        self.end=ttk.Button(footer,text="取消",command=self.close,width=-5)
        self.end.pack(side="right")
        self.accept=ttk.Button(footer,text="确认替换" if replace else "确认阵列",command=self.commit,
                               state="disabled",width=-9,style="Primary.TButton")
        self.accept.pack(side="right",padx=6)
        self.preview=ttk.Button(footer,text="预览",command=self.prepare,width=-6)
        self.preview.pack(side="right")
        ttk.Label(footer,textvariable=self.note,width=1,foreground=INK).pack(side="left",fill="x",expand=True)
        self.fields=ttk.Frame(self.panel)
        self.fields.pack(side="left",fill="y",padx=(0,15))
        right=ttk.Frame(self.panel)
        right.pack(side="right",fill="both",expand=True)
        line=ttk.Frame(right)
        line.pack(fill="x",pady=(0,6))
        self.summary=tk.StringVar(self,value="预览区")
        ttk.Label(line,textvariable=self.summary,width=1,foreground=INK).pack(side="left",fill="x",expand=True)
        self.fit=ttk.Button(line,text="适合窗口",width=-1,command=lambda:self.view.key("Return"))
        self.fit.pack(side="right")
        self.view=Viewport(right,self.failed_view,owner.folder)
        self.view.pack(fill="both",expand=True)
        self.blank=tk.Label(self.view,text="点下方“预览”查看新装配\n\n确认前，原装配保持不变。",
                            foreground=MUTED,bg="#e7edf5",justify="center")
        self.blank.place(relx=.5,rely=.5,anchor="center")
        variables=self.replacing() if replace else self.pattern()
        for var in variables:
            var.trace_add("write",self.changed)
        self.bind("<Return>",lambda _:self.prepare())
        self.note.set("预览后可拖动查看。确认时记为一次操作，可撤销。")
        self.take_focus()

    def failed_view(self,message):
        self.note.set(message)
        self.accept.state(["disabled"])

    def replacing(self):
        n=sum(p["asset"]==self.source["asset"] for p in self.owner.parts)
        self.all_same=tk.BooleanVar(self,False)
        self.rename=tk.BooleanVar(self,False)
        self.config_name=None
        self.chosen=tk.StringVar(self,"请选择零件或子装配")
        f=self.fields
        ttk.Label(f,text="替换范围",foreground=INK).pack(anchor="w",pady=(9,7))
        for value,text in ((False,f"仅替换第 {self.selection+1} 件"),(True,f"所有同源实例，共 {n} 件")):
            r=ttk.Radiobutton(f,text=text,variable=self.all_same,value=value)
            r.pack(anchor="w",pady=(0,6))
            self.inputs.append(r)
        ttk.Separator(f).pack(fill="x",pady=10)
        ttk.Label(f,text="新原件",foreground=INK).pack(anchor="w")
        ttk.Label(f,textvariable=self.chosen,foreground=MUTED,wraplength=round(282*self.scale)).pack(anchor="w",pady=7)
        self.choose_button=ttk.Button(f,text="选择零件或工程…",command=self.choose)
        self.choose_button.pack(anchor="w",pady=(0,8))
        self.inputs.append(self.choose_button)
        rename=ttk.Checkbutton(f,text="将实例名称改为新文件名",variable=self.rename)
        rename.pack(anchor="w",pady=3)
        self.inputs.append(rename)
        ttk.Separator(f).pack(fill="x",pady=10)
        ttk.Label(f,text="保留转角、偏移和对齐关系。若原点或外形\n变化，实际位置和关联件也可能随之移动。\n确认后可点“检查装配”查看干涉。",
                  foreground=MUTED,justify="left").pack(anchor="w")
        return [self.all_same,self.rename]

    def choose(self):
        chosen=filedialog.askopenfilename(parent=self,title="选择新原件",
            filetypes=source_files.FILTERS)
        if chosen:
            try:
                config=source_files.choose_config(self,Path(chosen))
            except (OSError,ValueError,OverflowError,RecursionError) as error:
                self.note.set(str(error)[:130])
                return
            if config is False:
                return
            self.changed()
            self.config_name=config
            self.filename=Path(chosen)
            name=self.filename.name+(" · "+config if config else "")
            self.chosen.set(name if len(name)<=35 else name[:17]+"…"+name[-17:])

    def vector(self,parent,initial):
        line=ttk.Frame(parent)
        line.pack(fill="x",pady=(4,8))
        variables=[]
        for axis,v in zip("XYZ",initial):
            ttk.Label(line,text=axis).pack(side="left")
            value=tk.StringVar(self,str(round(v,6)))
            field=ttk.Entry(line,textvariable=value,width=7)
            field.pack(side="left",fill="x",expand=True,padx=(4,7))
            variables.append(value)
            self.inputs.append(field)
        return variables

    def pattern(self):
        component=self.owner.report["components"][self.selection]
        f=self.fields
        self.kind=tk.StringVar(self,"linear")
        self.count=tk.StringVar(self,str(min(4,model.MAX_ITEMS+1-len(self.owner.parts))))
        self.follow=tk.BooleanVar(self,True)
        self.axis=tk.StringVar(self,"Z")
        self.arc=tk.StringVar(self,"360")
        row=ttk.Frame(f)
        row.pack(fill="x",pady=(8,14))
        for label,kind in (("线性阵列","linear"),("圆周阵列","circular")):
            button=ttk.Radiobutton(row,text=label,variable=self.kind,value=kind)
            button.pack(side="left",expand=True,anchor="w")
            self.inputs.append(button)
        total=ttk.Frame(f)
        total.pack(fill="x",pady=(0,12))
        ttk.Label(total,text="总数（含原实例）").pack(side="left")
        field=ttk.Spinbox(total,from_=2,to=model.MAX_ITEMS+1-len(self.owner.parts),textvariable=self.count,width=7)
        field.pack(side="right")
        self.inputs.append(field)
        ttk.Separator(f).pack(fill="x",pady=(0,9))
        self.options=ttk.Frame(f)
        self.options.pack(fill="x")
        self.linear=ttk.Frame(self.options)
        ttk.Label(self.linear,text="相邻步距 · mm",foreground=INK).pack(anchor="w")
        self.steps=self.vector(self.linear,[component["size"][0]+5,0,0])
        ttk.Label(self.linear,text="三个步距同时生效。负数沿反方向复制。",foreground=MUTED).pack(anchor="w")
        self.circle=ttk.Frame(self.options)
        row=ttk.Frame(self.circle)
        row.pack(fill="x",pady=(0,8))
        ttk.Label(row,text="旋转轴").pack(side="left")
        self.axis_picker=ttk.Combobox(row,values=list("XYZ"),textvariable=self.axis,width=3,state="readonly")
        self.axis_picker.pack(side="left",padx=(7,15))
        ttk.Label(row,text="覆盖角 °").pack(side="left")
        sweep=ttk.Entry(row,textvariable=self.arc,width=8)
        sweep.pack(side="right",padx=(4,7))
        self.inputs.extend([sweep,self.axis_picker])
        ttk.Label(self.circle,text="轴通过的点 · mm",foreground=INK).pack(anchor="w")
        c=extra.center(component)
        # A simple centred source often lies on the origin axis. Suggest a
        # nonzero radius while leaving an already eccentric placement intact.
        initial=[0,0,0] if abs(c[0])+abs(c[1])>1.e-6 else [-max(component["size"][:2]),0,0]
        self.origin=self.vector(self.circle,initial)
        follow=ttk.Checkbutton(self.circle,text="副本随圆周旋转方向",variable=self.follow)
        follow.pack(anchor="w")
        self.inputs.append(follow)
        ttk.Label(self.circle,text="360° 均分整圆，其他角度包含起止位置。\n负数反转方向。",foreground=MUTED).pack(anchor="w",pady=(5,0))
        ttk.Separator(f).pack(fill="x",pady=10)
        ttk.Label(f,text="副本共享原件。以本次放置结果复制位置，\n后续可以逐件移动，不建立阵列约束。",
                  foreground=MUTED,justify="left").pack(anchor="w")
        self.show_options()
        self.kind.trace_add("write",self.show_options)
        return [self.count,self.kind,self.follow,self.axis,self.arc,*self.steps,*self.origin]

    def show_options(self,*_):
        linear=self.kind.get()=="linear"
        self.linear.pack_forget()
        self.circle.pack_forget()
        (self.linear if linear else self.circle).pack(fill="x")

    def clear(self):
        self.accept.state(["disabled"])
        self.view.stop()
        self.blank.place(relx=.5,rely=.5,anchor="center")
        self.summary.set("预览区")
        if self.path:
            self.path.unlink(missing_ok=True)
        self.path=self.proposed=self.report=None
        self.owner.collect()

    def changed(self,*_):
        if self.busy:
            return
        if self.path:
            self.clear()
            self.note.set("输入已变化，请重新预览。")

    def set_busy(self,value):
        self.busy=value
        self.owner.update_state()
        for widget in [self.preview,*self.inputs]:
            widget.state(["disabled"] if value else ["!disabled"])
        self.end.configure(text="中止" if value else "取消")

    def prepare(self):
        owner=self.owner
        if self.busy or not owner.available():
            return
        self.clear()
        self.set_busy(True)
        self.note.set("正在生成预览并回读实体…")
        try:
            if self.replace:
                if not self.filename:
                    raise ValueError("请先选择替换用的零件或工程。")
                asset=extra.next_asset(owner.folder)
                proposed=extra.replace_asset(owner.parts,self.selection,asset,self.all_same.get(),
                                             source_files.instance_name(self.filename,self.config_name) if self.rename.get() else None)
                owner.load_sources([dict(path=str(self.filename.absolute()),asset=asset,configuration=self.config_name)],
                                   lambda:self.assemble(proposed))
            else:
                try:
                    count=int(self.count.get())
                    if self.kind.get()=="linear":
                        opts={"step":[float(v.get()) for v in self.steps]}
                    else:
                        opts={"origin":[float(v.get()) for v in self.origin],"axis":"XYZ".index(self.axis.get()),
                              "arc":float(self.arc.get()),"follow":self.follow.get()}
                except ValueError:
                    raise ValueError("请输入有效的总数和位置参数。") from None
                def draft(pivot=None):
                    self.assemble(extra.pattern(owner.parts,owner.report,self.selection,count,
                                                **opts,source_center=pivot))
                if opts.get("follow"):
                    path=model.asset_path(owner.folder,self.source["asset"])
                    owner.execute([model.TOOL,"inspect",path],None,"正在读取原件中心…",
                                  lambda s:draft(extra.center(json.loads(s)["metrics"])),seconds=65)
                else:
                    draft()
        except (ValueError,OSError) as error:
            self.set_busy(False)
            self.note.set(str(error))
            return
        self.monitor()

    def monitor(self):
        self.watch_id=None
        if self.owner.busy:
            self.watch_id=self.after(65,self.monitor)
            return
        if self.report is not None and self.view.process and not self.view.window:
            self.watch_id=self.after(65,self.monitor)
            return
        self.set_busy(False)
        if self.report is not None and self.view.window:
            self.accept.state(["!disabled"])
            self.owner.note.set("预览已完成。确认前，装配及原文件保持不变。")
        elif self.report is None:
            self.clear()
            self.note.set(self.owner.note.get() or "未生成预览。")

    def assemble(self,parts):
        owner=self.owner
        owner.seq+=1
        target=owner.folder/f"assembly-{owner.seq}.step"
        owner.pending=target
        poses=[{k:v for k,v in p.items() if k!="name"} for p in parts]
        def ready(text):
            report=json.loads(text)
            mate_rules.check_report(parts,report)
            if not target.is_file() or len(report["components"])!=len(parts) or report["bodies"]<1:
                raise ValueError("装配回读数量不符，请修改参数。")
            self.report,self.proposed,self.path=report,parts,target
            self.blank.place_forget()
            self.view.open(target)
            self.summary.set(f"预览    {len(parts)} 件    ·    {owner.size(report['size'])} mm")
            if self.replace:
                count=sum(a["asset"]!=b["asset"] for a,b in zip(owner.parts,parts))
                self.note.set(f"将替换 {count} 件。原件及磁盘文件不变。")
            else:
                self.note.set(f"将增加 {len(parts)-len(owner.parts)} 个副本，确认后可检查干涉。")
        owner.execute([model.TOOL,"assemble",target],poses,"正在装配并校验预览…",ready,seconds=150)

    def commit(self):
        owner=self.owner
        if self.busy or not self.report or not self.path or not self.path.is_file():
            return
        self.view.stop()
        selected=self.selection if self.replace else len(owner.parts)
        preview=self.path,self.report
        super().close()
        owner.rebuild(self.proposed,selected,action="replace" if self.replace else "array",preview=preview)

    def close(self):
        if self.busy:
            if self.owner.run:
                self.owner.cancel("已中止预览，原装配保持不变。")
            elif self.owner.busy:
                self.note.set("正在复制原件，完成后即可关闭。")
                return
        if self.watch_id:
            self.after_cancel(self.watch_id)
        self.clear()
        self.owner.note.set("已取消，装配及原文件保持不变。")
        super().close()
