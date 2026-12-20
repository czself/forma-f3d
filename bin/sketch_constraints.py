"""板件草图约束的选择、尺寸编辑与即时预览。"""
from dataclasses import replace
import tkinter as tk
from tkinter import ttk

from properties_panel import center_window
from sketch_relations import LABELS,ONE,PAIR,SAME,EDGES,VALUES,suggested,bind,describe


class Constraints(tk.Toplevel):
    def __init__(self,panel):
        super().__init__(panel.app)
        self.panel=panel
        self.initial=panel.part,panel.selected
        self.transient(panel.app)
        self.title("草图约束")
        center_window(self,panel.app,816,550)
        self.note=tk.StringVar(value="按住 Ctrl 依次选孔，第一个孔作为基准。改动会预览在草图上。")
        self.kind=tk.StringVar()
        self.value=tk.StringVar()
        self.pick_text=tk.StringVar()
        self.editing=None
        self.order=list(panel.selected)
        body=ttk.Frame(self,padding=(14,12))
        body.pack(fill="both",expand=True)
        top=ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top,text="草图约束",style="Heading.TLabel").pack(side="left")
        ttk.Button(top,text="完成",style="Primary.TButton",command=self.accept).pack(side="right")
        ttk.Button(top,text="取消",command=self.cancel).pack(side="right",padx=6)
        ttk.Label(body,textvariable=self.note,foreground="#1c518f",wraplength=round(728*panel.app.scale_ui)).pack(
                  fill="x",pady=(6,8))
        holder=ttk.Frame(body)
        holder.pack(fill="both",expand=True)
        left=ttk.Frame(holder)
        left.pack(side="left",fill="both",expand=True,padx=(0,12))
        right=ttk.Frame(holder)
        right.pack(side="right",fill="both",expand=True)
        ttk.Label(left,text="1    选择孔或槽    ·    mm").pack(anchor="w",pady=5)
        ttk.Label(right,text="2    设置关系").pack(anchor="w",pady=5)
        self.holes=self.table(left,[("编号",52),("X",76),("Y",76),("孔径 / 槽宽",102)],"extended")
        self.holes.bind("<<TreeviewSelect>>",self.selected)
        ttk.Label(left,textvariable=self.pick_text,foreground="#215687",width=10).pack(fill="x",pady=6)
        row=ttk.Frame(right)
        row.pack(fill="x")
        self.types=ttk.Combobox(row,textvariable=self.kind,state="readonly",width=14)
        self.types.pack(side="left",expand=True,fill="x")
        self.types.bind("<<ComboboxSelected>>",lambda _:self.update_kind())
        self.amount=ttk.Entry(row,textvariable=self.value,width=9)
        self.amount.pack(side="left",padx=(7,2))
        self.amount.bind("<Return>",lambda _:self.apply())
        ttk.Label(row,text="mm").pack(side="left")
        row=ttk.Frame(right)
        row.pack(fill="x",pady=5)
        self.add=ttk.Button(row,text="添加约束",command=self.apply)
        self.add.pack(side="left",expand=True,fill="x")
        self.new_button=ttk.Button(row,text="另加一条",command=self.new)
        self.new_button.pack(side="left",padx=(4,0))
        self.delete=ttk.Button(row,text="解除",width=-4,command=self.remove)
        self.delete.pack(side="right",padx=(4,0))
        self.hint=tk.StringVar()
        ttk.Label(right,textvariable=self.hint,foreground="#526781",wraplength=round(340*panel.app.scale_ui),
                  width=10).pack(fill="x",pady=(0,5))
        ttk.Label(right,text="已有约束    ·    单击查看，Delete 解除").pack(anchor="w",pady=4)
        self.rules=self.table(right,[("关系",201),("孔槽编号",132)],"browse")
        self.rules.bind("<<TreeviewSelect>>",self.choose_rule)
        self.rules.bind("<Delete>",lambda _:self.remove())
        self.protocol("WM_DELETE_WINDOW",self.cancel)
        self.bind("<Escape>",lambda _:self.cancel())
        self.bind("<Control-Return>",lambda _:self.accept())
        self.rebuild()
        self.grab_set()

    def table(self,parent,columns,mode):
        block=ttk.Frame(parent)
        block.pack(fill="both",expand=True)
        t=ttk.Treeview(block,columns=[k for k,w in columns],show="headings",height=5,selectmode=mode)
        for k,w in columns:
            t.heading(k,text=k)
            t.column(k,width=round(w*self.panel.app.scale_ui),anchor="center")
        bar=ttk.Scrollbar(block,command=t.yview)
        bar.pack(side="right",fill="y")
        t.configure(yscrollcommand=bar.set)
        t.pack(side="left",fill="both",expand=True)
        return t

    def rebuild(self):
        p=self.panel.part
        self.holes.delete(*self.holes.get_children())
        for i,h in enumerate(p.holes):
            self.holes.insert("","end",iid=str(i),values=(i+1,f"{h.x:g}",f"{h.y:g}",f"{h.diameter:g}"))
        self.holes.selection_set(*map(str,self.order))
        if self.order:
            self.holes.see(str(self.order[0]))
        self.rules.delete(*self.rules.get_children())
        for i,c in enumerate(p.constraints):
            self.rules.insert("","end",iid=str(i),values=(describe(c),self.names(c["ids"])))
        if self.editing is not None:
            row=str(self.editing)
            self.rules.selection_set(row)
            self.rules.see(row)
        self.configure_fields()

    @staticmethod
    def names(ids):
        return "、".join(str(i+1) for i in ids)

    def selected(self,_=None):
        ids=list(map(int,self.holes.selection()))
        if set(ids)==set(self.order):
            return
        self.order=[i for i in self.order if i in ids]+[i for i in ids if i not in self.order]
        self.new()

    def new(self):
        self.editing=None
        self.rules.selection_remove(*self.rules.selection())
        self.configure_fields()

    def choose_rule(self,_=None):
        ids=self.rules.selection()
        if not ids:
            return
        self.editing=int(ids[0])
        c=self.panel.part.constraints[self.editing]
        self.order=list(c["ids"])
        self.holes.selection_set(*map(str,self.order))
        self.holes.see(str(self.order[0]))
        self.configure_fields()

    def configure_fields(self):
        part=self.panel.part
        count=len(self.order)
        self.panel.select_many(self.order)
        self.pick_text.set("已选 "+self.names(self.order) if count else "请单击左侧孔槽编号。")
        if count==0:
            kinds=[]
        elif count==1:
            kinds=[k for k in ("left","right","bottom","top","fixed","size","center_x","center_y")
                   if k in ONE and (k not in EDGES or part.profile=="rectangle")]
        else:
            kinds=(["dx","dy","mirror_x","mirror_y"] if count==2 else ["distribute_x","distribute_y"])+list(SAME)
            if not all(part.holes[i].length for i in self.order):
                kinds.remove("parallel")
        c=part.constraints[self.editing] if self.editing is not None else None
        if c:
            kinds=[c["kind"]]
        self.options={LABELS[k]:k for k in kinds}
        self.types.configure(values=list(self.options))
        self.types.state(["disabled" if c or not kinds else "!disabled"])
        if self.kind.get() not in self.options:
            self.kind.set(next(iter(self.options),""))
        self.add.configure(text="修改尺寸" if c else "添加约束")
        self.delete.state(["!disabled" if c else "disabled"])
        self.new_button.state(["!disabled" if c else "disabled"])
        self.update_kind()

    def update_kind(self):
        k=self.options.get(self.kind.get())
        self.amount.state(["!disabled" if k in VALUES else "disabled"])
        c=self.panel.part.constraints[self.editing] if self.editing is not None else None
        self.add.state(["!disabled" if k and (not c or k in VALUES) else "disabled"])
        num=c.get("value") if c else suggested(self.panel.part,k,self.order) if k in VALUES else None
        self.value.set("" if num is None else f"{num:.10g}")
        if k in EDGES:
            hint="孔槽中心到对应板边的距离。板宽改变时自动跟随板边。"
        elif k in ("dx","dy"):
            hint="填第二个中心减第一个中心的坐标，可为负数。"
        elif k in ("mirror_x","mirror_y"):
            hint="以草图中心线为对称轴，联动两个中心的位置。"
        elif k and k.startswith("distribute"):
            hint="按原坐标排序，改变两端位置时中间孔保持均布。"
        elif k=="fixed" or k=="size":
            hint="锁定后如需自由拖动或修改，请先解除关系。"
        else:
            hint="关系随工程保存。切换操作前先点添加或修改。"
        self.hint.set(hint)

    def apply(self):
        k=self.options.get(self.kind.get())
        if not k or self.add.instate(["disabled"]):
            return
        try:
            value=float(self.value.get()) if k in VALUES else None
            part=bind(self.panel.part,k,self.order,value,self.editing)
        except (ValueError,OverflowError) as exc:
            self.note.set("请输入有效的毫米数。" if "float" in str(exc) else str(exc))
            return
        self.panel.part=part
        self.note.set(f"已预览「{self.kind.get()}」。点「完成」写入草图。")
        self.editing=None
        self.rebuild()

    def remove(self):
        if self.editing is None:
            return
        part=self.panel.part
        self.panel.part=replace(part,constraints=[c for i,c in enumerate(part.constraints) if i!=self.editing])
        self.editing=None
        self.note.set("已解除。保留当前几何和尺寸。")
        self.rebuild()

    def cancel(self):
        self.panel.part,self.panel.selected=self.initial
        self.panel.refresh()
        self.destroy()

    def accept(self):
        part=self.panel.part
        self.panel.part,self.panel.selected=self.initial
        if self.panel.commit(part,selection=self.order):
            self.destroy()
