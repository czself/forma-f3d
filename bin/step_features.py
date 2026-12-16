"""本地 STEP 特征编辑器。修改一批操作后，始终从本批开始前的实体重新计算。"""

import json
import math
from dataclasses import replace
import tkinter as tk
from tkinter import ttk

from design_record import vector
from part import Part
from feature_tools import AXES, Preview, repeat

KINDS = {"hole":"圆孔", "slot":"长圆槽", "boss":"圆柱凸台", "pocket":"矩形凹槽", "pad":"矩形凸台",
         "fillet":"外缘圆角","chamfer":"外缘倒角","shell":"抽壳"}
FINISH={"fillet":"radius","chamfer":"distance","shell":"thickness"}
SIDES = {"+Z":"顶面", "-Z":"底面", "+X":"右面", "-X":"左面", "-Y":"前面", "+Y":"后面"}
FIELDS = {"x":"中心 X", "y":"中心 Y", "z":"中心 Z", "depth":"深度或高度", "plane":"基准面坐标",
          "counterbore":"沉孔直径", "counter_depth":"沉孔深度", "diameter":"直径", "width":"宽度",
          "height":"长度", "corner":"圆角 R", "length":"槽总长", "angle":"槽角度 °",
          "radius":"圆角半径 R","distance":"等距倒角","thickness":"壁厚"}
SHAPE = {"hole":["diameter","counterbore","counter_depth"], "slot":["diameter","length","angle"],
         "boss":["diameter"],"pocket":["width","height","corner"],"pad":["width","height","corner"]}


def describe(op):
    face=op.get("face","+Z")
    side=SIDES[face]
    if "plane" in op:
        side+=f" {face[1]}={op['plane']:g}"
    if op["type"] in FINISH:
        key=FINISH[op["type"]]
        value=op[key]
        if type(value) not in (int,float) or not 1e-6<value<=1e6:
            raise ValueError("外缘或抽壳尺寸有误。")
        return (KINDS[op["type"]],side,"整个端面" if key=="thickness" else "外轮廓",f"{FIELDS[key]} {value:g}","—")
    xy="  ".join(f"{k.upper()}={op[k]:g}" for k in AXES[face[1]])
    kind=op["type"]
    if kind=="slot":
        size=f"{op['length']:g} × {op['diameter']:g}    {op.get('angle',0):g}°"
    elif kind in ("pocket","pad"):
        size=f"{op['width']:g} × {op['height']:g}   R{op.get('corner',0):g}"
    else:
        size=f"Ø{op['diameter']:g}"
        if op.get("counterbore"):
            size+=f"  沉 Ø{op['counterbore']:g} 深{op['counter_depth']:g}"
    return (KINDS[kind],side,xy,size,op["depth"] or "贯穿")


def parse_op(kind,face,fields):
    data={"type":kind,"face":face}
    for key,value in fields.items():
        if key=="plane" and not value.strip():
            continue
        try:
            num=float(value.strip())
        except ValueError:
            raise ValueError(FIELDS[key]+"请填写数字。") from None
        if not math.isfinite(num) or abs(num)>1e6:
            raise ValueError("请输入有效范围内的有限数字。")
        if key in (*FINISH.values(),"diameter","width","height","length") and num<=1e-6:
            raise ValueError(FIELDS[key]+"必须大于 0。")
        if key in ("counterbore","counter_depth","corner","depth") and num<0:
            raise ValueError(FIELDS[key]+"不能小于 0。")
        data[key]=num
    if kind in ("pad","boss") and not data["depth"]:
        raise ValueError("凸台高度必须大于 0。")
    if kind=="slot" and data["length"]<=data["diameter"]:
        raise ValueError("槽总长必须大于槽宽。")
    if kind=="hole":
        if data["counterbore"] or data["counter_depth"]:
            if (data["counterbore"]<=data["diameter"] or data["counter_depth"]<=0 or
                    (data["depth"] and data["counter_depth"]>=data["depth"])):
                raise ValueError("沉孔要大于直孔，深度大于 0 且小于孔深。")
        else:
            del data["counterbore"],data["counter_depth"]
    return data


class StepFeatures(tk.Toplevel):
    def __init__(self,app,base,operations,metrics,stock=None,seed=None,*,on_rebuild=None,parent=None):
        if (not isinstance(metrics, dict) or not vector(metrics.get("min")) or not vector(metrics.get("max"))
                or not isinstance(operations, list) or len(operations)>64):
            raise ValueError("特征记录或原件范围有误。")
        for op in operations:
            if not isinstance(op,dict) or type(op.get("suppressed",False)) is not bool:
                raise ValueError("特征记录有误。")
            describe(op)
        self.stock=Part.loads(json.dumps(stock,allow_nan=False)) if stock is not None else None
        super().__init__(parent or app)
        self.on_rebuild=on_rebuild
        self.app=app
        self.base=base
        self.operations=[dict(op) for op in operations]
        self.previous=[]
        self.following=[]
        self.metrics=metrics
        self.title("STEP 特征")
        self.transient(parent or app)
        self.grab_set()
        frame=ttk.Frame(self,padding=14)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="STEP 特征   /   mm",style="Heading.TLabel").pack(anchor="w")
        self.hint=tk.StringVar(value="双击可改尺寸。按列表顺序在本机重建，另存为新版本。" if base
                                else "旧版本未保留原始实体，只能查看操作。可在当前零件上继续添加。")
        ttk.Label(frame,textvariable=self.hint,foreground="#526783").pack(anchor="w",pady=(5,10))
        if self.stock:
            line=ttk.Frame(frame)
            line.pack(fill="x",pady=(0,10))
            self.stock_text=tk.StringVar()
            ttk.Label(line,textvariable=self.stock_text,foreground="#1463ce").pack(side="left")
            if base:
                ttk.Button(line,text="改基体尺寸",width=-5,command=self.edit_stock).pack(side="right")
            self.update_stock()
        if base:
            bar=ttk.Frame(frame)
            bar.pack(fill="x",pady=(0,8))
            self.undo_btn=ttk.Button(bar,text="撤销",width=-4,command=self.undo)
            self.undo_btn.pack(side="left")
            self.redo_btn=ttk.Button(bar,text="重做",width=-4,command=self.redo)
            self.redo_btn.pack(side="left",padx=5)
            self.repeat_btn=ttk.Button(bar,text="阵列 / 镜像",width=-6,command=lambda:repeat(self))
            self.repeat_btn.pack(side="left")
            self.preview_btn=ttk.Button(bar,text="预览",width=-5,command=lambda:Preview(self))
            self.preview_btn.pack(side="right")
            self.bind("<Control-z>",lambda _:self.undo())
            self.bind("<Control-y>",lambda _:self.redo())
        rows=ttk.Frame(frame)
        rows.pack(fill="both",expand=True)
        self.tree=table=ttk.Treeview(rows,columns=("index","kind","face","xy","size","depth"),
                                    show="headings",height=8,selectmode="browse")
        for key,label,width in (("index","顺序",55),("kind","特征",90),("face","基准",110),
                                ("xy","中心",145),("size","尺寸",170),("depth","深度 / 高",95)):
            table.heading(key,text=label)
            table.column(key,width=round(width*app.scale_ui),minwidth=38)
        table.tag_configure("off",foreground="#8293a6")
        scroll=ttk.Scrollbar(rows,command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        table.pack(fill="both",expand=True)
        row=ttk.Frame(frame)
        row.pack(fill="x",pady=(10,2))
        ttk.Button(row,text="关闭",width=-4,command=self.destroy).pack(side="right",padx=(5,0))
        if base:
            for label,cmd in [("添加",lambda:self.edit(new=True)),("改尺寸",self.edit),("停用 / 恢复",self.toggle),
                              ("上移",lambda:self.move(-1)),("下移",lambda:self.move(1)),("删除",self.remove)]:
                ttk.Button(row,text=label,width=-3,command=cmd).pack(side="left",padx=2)
            self.apply_button=ttk.Button(row,text="放回装配预览" if on_rebuild else "重建并另存",style="Primary.TButton",width=-6,command=self.commit)
            self.apply_button.pack(side="right")
            table.bind("<Double-1>",lambda _:self.edit())
            table.bind("<Return>",lambda _:self.edit())
            table.bind("<Delete>",lambda _:self.remove())
            table.bind("<<TreeviewSelect>>",self.update_repeat)
        self.bind("<Escape>",lambda _:self.destroy())
        self.refresh(0)
        if on_rebuild:
            self.title("编辑所选实体")
            self.hint.set("仅修改所选实体。完成后点“放回装配预览”，检查整体再另存。")
        if base and not operations:
            self.after_idle(lambda:self.edit(new=True,seed=seed))

    def refresh(self,index):
        self.tree.delete(*self.tree.get_children())
        for i,op in enumerate(self.operations):
            values=describe(op)
            off=op.get("suppressed",False)
            self.tree.insert("","end",iid=str(i),values=(("停 "+str(i+1)) if off else str(i+1),*values),
                             tags=("off",) if off else ())
        if self.operations:
            item=str(min(index,len(self.operations)-1))
            self.tree.selection_set(item)
            self.tree.see(item)
        if self.base:
            for button,active in ((self.apply_button,self.operations),(self.preview_btn,self.operations),
                                  (self.repeat_btn,self.operations),(self.undo_btn,self.previous),(self.redo_btn,self.following)):
                button.state(["!disabled" if active else "disabled"])

        if self.base:
            self.update_repeat()

    def update_repeat(self,event=None):
        i=self.selected()
        active=i is not None and i<len(self.operations) and self.operations[i]["type"] not in FINISH
        self.repeat_btn.state(["!disabled" if active else "disabled"])

    def snapshot(self):
        return self.stock,[op.copy() for op in self.operations],self.selected() or 0

    def before_change(self):
        self.previous.append(self.snapshot())
        self.previous=self.previous[-50:]
        self.following.clear()

    def restore(self,record):
        self.stock,self.operations,i=record
        if self.stock:
            self.update_stock()
        self.refresh(i)
        self.hint.set("仅修改本次编辑。可预览后重建并另存。")

    def undo(self):
        if self.previous:
            self.following.append(self.snapshot())
            self.restore(self.previous.pop())

    def redo(self):
        if self.following:
            self.previous.append(self.snapshot())
            self.restore(self.following.pop())

    def selected(self):
        items=self.tree.selection()
        return int(items[0]) if items else None

    def toggle(self):
        i=self.selected()
        if i is not None:
            self.before_change()
            op=self.operations[i]
            op["suppressed"]=not op.get("suppressed",False)
            self.refresh(i)

    def move(self,d):
        i=self.selected()
        if i is not None and 0<=i+d<len(self.operations):
            self.before_change()
            self.operations.insert(i+d,self.operations.pop(i))
            self.refresh(i+d)

    def remove(self):
        i=self.selected()
        if i is not None:
            self.before_change()
            del self.operations[i]
            self.refresh(i)
            if not self.operations:
                self.hint.set("可添加新特征。想保留原件，可将特征停用后重建。")

    def update_stock(self):
        p=self.stock
        shape=f"圆盘  Ø{p.width:g}" if p.profile=="circle" else f"矩形板  {p.width:g} × {p.height:g}"
        note=f"    预制孔槽 {len(p.holes)} 处" if p.holes else ""
        self.stock_text.set(f"{shape}    厚 {p.depth:g}    圆角 R{p.corner:g}    顶边倒角 {p.edge:g}{note}")
        w=p.width/2
        h=w if p.profile=="circle" else p.height/2
        self.metrics={"min":[-w,-h,0],"max":[w,h,p.depth],"size":[2*w,2*h,p.depth]}

    def edit_stock(self):
        dialog=tk.Toplevel(self)
        dialog.title("改基体尺寸")
        dialog.transient(self)
        dialog.grab_set()
        form=ttk.Frame(dialog,padding=16)
        form.pack(fill="both",expand=True)
        fields=[("width","直径")] if self.stock.profile=="circle" else [
            ("width","长度 X"),("height","宽度 Y"),("corner","圆角半径")]
        fields.extend([("depth","厚度 Z"),("edge","顶边倒角")])
        entries={}
        for row,(key,label) in enumerate(fields):
            ttk.Label(form,text=label+"   mm").grid(row=row,column=0,sticky="w",pady=5)
            entry=ttk.Entry(form,width=17)
            entry.insert(0,format(getattr(self.stock,key),".15g"))
            entry.grid(row=row,column=1,sticky="ew",padx=(14,0))
            entries[key]=entry
        tip=tk.StringVar(value="底面中心保持不动。原有特征的坐标按毫米保留，侧孔等位置请按需要再改。")
        ttk.Label(form,textvariable=tip,foreground="#526783",wraplength=round(304*self.app.scale_ui)
                  ).grid(row=len(fields),columnspan=2,sticky="w",pady=10)
        row=ttk.Frame(form)
        row.grid(row=len(fields)+1,columnspan=2,sticky="ew")
        def close():
            dialog.destroy()
            self.grab_set()
        def apply():
            try:
                numbers={k:float(v.get()) for k,v in entries.items()}
            except ValueError:
                tip.set("尺寸请填写数字，单位为毫米。")
                return
            if self.stock.profile=="circle":
                numbers["height"]=numbers["width"]
            changed=replace(self.stock,**numbers)
            try:
                changed.validate()
            except ValueError as exc:
                tip.set(str(exc))
                return
            self.before_change()
            self.stock=changed
            self.update_stock()
            self.refresh(self.selected() or 0)
            self.hint.set("基体尺寸已修改，点“重建并另存”检查和生成新版本。")
            close()
        ttk.Button(row,text="确定",style="Primary.TButton",command=apply).pack(side="right")
        ttk.Button(row,text="取消",command=close).pack(side="right",padx=8)
        dialog.protocol("WM_DELETE_WINDOW",close)
        dialog.bind("<Escape>",lambda _:close())
        dialog.bind("<Return>",lambda _:apply())
        entries["depth"].focus_set()
        entries["depth"].selection_range(0,"end")
        return dialog,entries

    def commit(self):
        if self.operations and not self.app.task:
            if self.on_rebuild:
                if not any(not op.get("suppressed") for op in self.operations):
                    self.hint.set("请至少保留一个启用的特征。")
                    return
                self.destroy()
                self.on_rebuild(self.operations)
                return
            self.app.build(operations=self.operations,context=(".step",self.base),stock=self.stock)
            if self.app.task:
                self.destroy()
        elif self.app.task:
            self.hint.set("当前有其他任务，请稍候。")

    def edit(self,new=False,seed=None):
        i=self.selected()
        if new:
            if len(self.operations)>=64:
                self.hint.set("每版最多 64 个特征。")
                return
            i=len(self.operations)
            original=dict(seed or {})
        elif i is None:
            return
        else:
            original=self.operations[i]
        self.form=window=tk.Toplevel(self)
        window.title("添加特征" if new else "修改特征")
        window.transient(self)
        window.grab_set()
        form=ttk.Frame(window,padding=16)
        form.pack(fill="both",expand=True)
        form.columnconfigure(1,weight=1)
        kind=tk.StringVar(value=KINDS[original.get("type","hole")])
        self.fields_selector={}
        side=tk.StringVar(value=SIDES[original.get("face","+Z")])
        for row,(label,field,choices) in enumerate([("特征",kind,KINDS),("方向",side,SIDES)]):
            ttk.Label(form,text=label).grid(row=row,column=0,sticky="w",pady=5)
            cb=ttk.Combobox(form,textvariable=field,values=tuple(choices.values()),width=18,state="readonly")
            cb.grid(row=row,column=1,sticky="ew",padx=(16,0),pady=4)
            cb.bind("<<ComboboxSelected>>",lambda _:fields())
            self.fields_selector[label]=cb
        sizes=ttk.Frame(form)
        sizes.grid(row=2,columnspan=2,sticky="ew")
        sizes.columnconfigure(1,weight=1)
        tip=tk.StringVar()
        ttk.Label(form,textvariable=tip,wraplength=round(325*self.app.scale_ui),
                  foreground="#526783").grid(row=3,columnspan=2,pady=8,sticky="w")
        buttons=ttk.Frame(form)
        buttons.grid(row=4,columnspan=2,sticky="ew")
        entries={}
        self.entries=entries
        previous=None
        last_kind=None
        def choice():
            return next(k for k,v in KINDS.items() if v==kind.get()),next(k for k,v in SIDES.items() if v==side.get())
        def fields():
            nonlocal previous,last_kind
            k,face=choice()
            vals={key:entry.get() for key,entry in entries.items()}
            if last_kind and last_kind!=k and k in ("pad","boss") and vals.get("depth") in ("0","0.0"):
                vals["depth"]="5"
            last_kind=k
            for child in sizes.winfo_children():
                child.destroy()
            entries.clear()
            defaults=dict(diameter=6,width=20,height=14,length=28,radius=2,distance=1,thickness=2,depth=5 if k in ("pad","boss") else 0)
            for idx,axis in enumerate("xyz"):
                defaults[axis]=round((self.metrics["min"][idx]+self.metrics["max"][idx])/2,6)
            axis=face[1]
            uv=AXES[axis]
            keys=[FINISH[k],"plane"] if k in FINISH else [*uv,*SHAPE[k],"depth","plane"]
            for row,key in enumerate(keys):
                label=FIELDS[key]
                if key=="diameter" and k=="slot":
                    label="槽宽"
                elif key=="plane":
                    label="基准面 "+axis
                elif key=="depth":
                    label="凸台高度" if k in ("pad","boss") else "切除深度"
                ttk.Label(sizes,text=label).grid(row=row,column=0,pady=3,sticky="w")
                entry=ttk.Entry(sizes,width=15)
                entry.grid(row=row,column=1,padx=(16,0),pady=3,sticky="ew")
                entry.insert(0,("" if previous and previous!=face else vals.get("plane",original.get("plane","")))
                             if key=="plane" else vals.get(key,original.get(key,defaults.get(key,0))))
                entries[key]=entry
            previous=face
            plane=self.metrics["max" if face[0]=="+" else "min"]["XYZ".index(axis)]
            hint=f"基准面留空时从 {axis}={plane:g} 开始。"
            if k in ("pad","boss"):
                hint+="凸台向外延伸。"
            else:
                hint+="深度 0 贯穿。"
            if k=="hole":
                hint+="普通孔的两个沉孔参数填 0。"
            if k in ("pad","pocket","slot"):
                hint+="平面坐标轴为 "+uv.upper()+"。"
            if k in FINISH:
                hint="留空取当前实体在该方向最外侧的唯一平面。"
                hint+=("移除整面并向内抽壳。建议先抽壳再加孔槽。" if k=="shell" else
                       "作用于整圈外缘，保留孔口。请先预览。")
            if seed and face==seed["face"]:
                hint="已带入点选的平面和位置，坐标可修改。"+hint
            tip.set(hint)
        def close():
            window.destroy()
            self.grab_set()
        def apply():
            try:
                op=parse_op(*choice(),{key:entry.get() for key,entry in entries.items()})
            except ValueError as exc:
                tip.set(str(exc))
                return
            if original.get("suppressed"):
                op["suppressed"]=True
            self.before_change()
            self.operations[i:i+1]=[op]
            self.refresh(i)
            close()
        fields()
        ttk.Button(buttons,text="取消",command=close).pack(side="left")
        window.apply=ttk.Button(buttons,text="应用",command=apply,style="Primary.TButton")
        window.apply.pack(side="right")
        window.bind("<Escape>",lambda _:close())
        window.bind("<Return>",lambda _:apply())
        window.protocol("WM_DELETE_WINDOW",close)
        return window
