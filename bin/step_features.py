"""本地 STEP 特征编辑器。修改一批操作后，始终从本批开始前的实体重新计算。"""

import json
import math
from dataclasses import replace
from copy import deepcopy
import tkinter as tk
from tkinter import ttk

from design_record import vector
from part import Part
from feature_tools import AXES, Preview, repeat
from feature_profiles import EXTRA, PROFILES, SIZES, summary, validate
from feature_elements import ELEMENTS, SIZE, ElementPicker, Placement, validate as validate_elements
from feature_sketch import HoleWizard, ProfileEditor, set_text

KINDS = {"hole":"圆孔", "slot":"长圆槽", "boss":"圆柱凸台", "pocket":"矩形凹槽", "pad":"矩形凸台",
         "fillet":"外缘圆角","chamfer":"外缘倒角","shell":"抽壳", **ELEMENTS, **EXTRA}
FINISH={"fillet":"radius","chamfer":"distance","shell":"thickness"}
SIDES = {"+Z":"顶面", "-Z":"底面", "+X":"右面", "-X":"左面", "-Y":"前面", "+Y":"后面"}
FIELDS = {"x":"中心 X", "y":"中心 Y", "z":"中心 Z", "depth":"深度或高度", "plane":"基准面坐标",
          "counterbore":"沉孔直径", "counter_depth":"沉孔深度", "diameter":"直径", "width":"宽度",
          "height":"长度", "corner":"圆角 R", "length":"槽总长", "angle":"槽角度 °",
          "radius":"圆角半径 R","distance":"等距倒角","thickness":"壁厚",
          "tip":"末端高度", "start":"起始角 °", "sink_angle":"锥面夹角 °", "sink_diameter":"沉头大径"}
SHAPE = {"hole":["diameter","counterbore","counter_depth"], "slot":["diameter","length","angle"],
         "boss":["diameter"],"pocket":["width","height","corner"],"pad":["width","height","corner"]}


def describe(op):
    face=op.get("face","+Z")
    side=SIDES[face]
    if "plane" in op:
        side+=f" {face[1]}={op['plane']:g}"
    if op["type"] in ELEMENTS:
        validate_elements(op)
        k=op["type"]
        size=SIZE[k]
        val=op[size]
        count=f"{len(op['edges'])} 条边" if "edges" in op else f"{len(op['faces'])} 个面"
        return (KINDS[k],side if k=="draft" else "直接点选",count,
                f"{val:g}°" if k=="draft" else f"推拉 {val:g}" if k=="face_pull" else f"{FIELDS[size]} {val:g}","—")
    if op["type"] in EXTRA:
        size, depth = summary(op)
        xy="  ".join(f"{k.upper()}={op[k]:g}" for k in AXES[face[1]])
        return (KINDS[op["type"]],side,xy,size,depth)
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


def parse_op(kind,face,fields,profiles=None):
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
        if key in (*FINISH.values(),"diameter","width","height","length") and num<=1e-6 and kind!="face_pull":
            raise ValueError(FIELDS[key]+"必须大于 0。")
        if key in ("counterbore","counter_depth","corner","depth") and num<0:
            raise ValueError(FIELDS[key]+"不能小于 0。")
        data[key]=num
    if kind in ELEMENTS:
        if kind!="draft":
            del data["face"]
        data.update(deepcopy(profiles or {}))
        validate_elements(data)
        return data
    if kind in EXTRA:
        if profiles:
            data.update(deepcopy(profiles))
        validate(data)
        return data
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
        self.operations=deepcopy(operations)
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
        for key,label,width in (("index","顺序",55),("kind","特征",102),("face","基准",110),
                                ("xy","中心",145),("size","尺寸",183),("depth","深度 / 高",95)):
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
        self.place_center()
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
        active=i is not None and i<len(self.operations) and self.operations[i]["type"] not in (*FINISH,*ELEMENTS)
        self.repeat_btn.state(["!disabled" if active else "disabled"])

    def snapshot(self):
        return self.stock,deepcopy(self.operations),self.selected() or 0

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
        self.form = FeatureEntry(self, i, original, new, bool(seed))
        return self.form

    def place_center(self):
        fit_dialog(self,self.app)


def fit_dialog(window, parent):
    """Keep action buttons on the screen even if the active window is near an edge."""
    window.update_idletasks()
    width = min(window.winfo_reqwidth(),window.winfo_screenwidth()-34)
    height = min(window.winfo_reqheight(),window.winfo_screenheight()-75)
    x = max(0,min(parent.winfo_rootx()+(parent.winfo_width()-width)//2,window.winfo_screenwidth()-width-8))
    y = max(0,min(parent.winfo_rooty()+(parent.winfo_height()-height)//2,window.winfo_screenheight()-height-56))
    window.geometry(f"{width}x{height}+{x}+{y}")


class FeatureEntry(tk.Toplevel):
    def __init__(self, dialog, index, original, new, seeded):
        super().__init__(dialog)
        self.title("添加特征" if new else "修改特征")
        self.transient(dialog)
        self.grab_set()
        self.dialog, self.index, self.original = dialog,index,original
        self.seeded = seeded
        self.kind = tk.StringVar(self,KINDS[original.get("type","hole")])
        self.side = tk.StringVar(self,SIDES[original.get("face","+Z")])
        self.entries = dialog.entries = {}
        dialog.fields_selector = {}
        self.previous_face = self.previous_kind = self.sketch = self.picker = None
        self.picks = {g:deepcopy(original[g]) for g in ("faces","edges") if g in original}
        self.profiles = {}
        self.saved = {}
        self.quick_buttons = {}
        self.tip = tk.StringVar(self)
        self.s = dialog.app.scale_ui
        box = self.box = ttk.Frame(self, padding=12)
        box.pack(fill="both",expand=True)
        box.columnconfigure(1,weight=1)
        box.rowconfigure(1,weight=1)
        bar = ttk.Frame(box)
        bar.grid(row=0,column=0,sticky="ew",pady=(0,8))
        self.wizard_btn = ttk.Button(bar,text="孔向导",width=-3,command=self.wizard)
        self.wizard_btn.pack(side="left")
        for key,text in (("extrude","拉伸"),("revolve","旋转"),("loft","放样"),("sweep","扫描"),("edge_fillet","选边面")):
            button = ttk.Button(bar,text=text,width=-2,command=lambda k=key:self.switch(k))
            button.pack(side="left",padx=(3,0))
            self.quick_buttons[key]=button
        self.left = form = ttk.Frame(box)
        form.grid(row=1,column=0,sticky="nsew")
        form.columnconfigure(1,weight=1)
        for row,(label,field,choices) in enumerate([("特征",self.kind,KINDS),("方向",self.side,SIDES)]):
            ttk.Label(form,text=label).grid(row=row,column=0,sticky="w",pady=4)
            cb=ttk.Combobox(form,textvariable=field,values=tuple(choices.values()),width=16,state="readonly",height=16)
            cb.grid(row=row,column=1,sticky="ew",padx=(16,0),pady=4)
            cb.bind("<<ComboboxSelected>>",lambda _:self.fields())
            dialog.fields_selector[label]=cb
        self.side_label=form.grid_slaves(row=1,column=0)[0]
        self.sizes=ttk.Frame(form)
        self.sizes.grid(row=2,columnspan=2,sticky="ew")
        self.sizes.columnconfigure(1,weight=1)
        self.message = tk.Label(form,textvariable=self.tip,wraplength=round(292*self.s),fg="#526783",
                                bg="white",height=3,anchor="nw",justify="left")
        self.message.grid(row=3,columnspan=2,pady=(8,0),sticky="ew")
        self.toggle_kind=ttk.Button(form,width=-6,command=self.change_mode)
        self.toggle_kind.grid(row=4,columnspan=2,sticky="ew",pady=(4,0))
        buttons=ttk.Frame(box)
        buttons.grid(row=2,column=0,columnspan=2,sticky="ew",pady=(8,0))
        ttk.Button(buttons,text="取消",width=-4,command=self.close).pack(side="left")
        self.apply = ttk.Button(buttons,text="应用",width=-6,command=self.accept,style="Primary.TButton")
        self.apply.pack(side="right")
        self.preview = ttk.Button(buttons,text="三维预览",width=-6,command=self.preview_update)
        self.preview.pack(side="right",padx=6)
        self.locate_btn=ttk.Button(buttons,text="模型上定位",width=-5,command=self.locate)
        self.locate_btn.pack(side="left",padx=5)
        self.bind("<Escape>",lambda _:self.close())
        self.bind("<Return>",lambda _:self.accept())
        self.bind("<Control-p>",lambda _:self.preview_update())
        self.bind("<Control-z>",lambda _:self.sketch.undo() if self.sketch else self.picker.undo() if self.picker else None)
        self.bind("<Control-y>",lambda _:self.sketch.redo() if self.sketch else None)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.fields()

    def choice(self):
        return (next(k for k,v in KINDS.items() if v==self.kind.get()),
                next(k for k,v in SIDES.items() if v==self.side.get()))

    def switch(self, kind):
        self.kind.set(KINDS[kind])
        self.fields()

    def change_mode(self):
        k,_=self.choice()
        if k in PROFILES:
            self.switch(k.removesuffix("_cut") if k.endswith("_cut") else k+"_cut")

    def fields(self):
        k,face=self.choice()
        mode=k.split("_")[0]
        original_kind=self.original.get("type","hole")
        if self.sketch:
            try:
                self.sketch.commit_fields()
            except ValueError as exc:
                self.kind.set(KINDS[self.previous_kind])
                self.side.set(SIDES[self.previous_face])
                self.alert(exc)
                return
        vals={key:e.get() for key,e in self.entries.items()}
        if self.previous_kind:
            self.saved[self.previous_kind]=vals
        if self.picker and k not in ELEMENTS:
            self.picker.destroy()
            self.picker=None
        if self.sketch:
            self.profiles[self.sketch.mode]=deepcopy(self.sketch.profiles)
            self.sketch.destroy()
            self.sketch=None
        for child in self.sizes.winfo_children():
            child.destroy()
        self.entries.clear()
        positive=k in ("boss","pad","extrude","loft","loft_cut","rib")
        defaults=dict(diameter=3 if mode=="sweep" else 6,width=20,height=14,length=28,radius=2,distance=1,
                      thickness=2,depth=5 if positive else 0,corner=3 if mode=="sweep" else 0,
                      angle=360 if mode=="revolve" else 0,sink_angle=90,sink_diameter=12)
        for idx,axis in enumerate("xyz"):
            defaults[axis]=round((self.dialog.metrics["min"][idx]+self.dialog.metrics["max"][idx])/2,6)
        if k=="rib":
            defaults.update(depth=10,length=20,thickness=3,tip=0)
        axis=face[1]
        uv=AXES[axis]
        if k in (*ELEMENTS,*FINISH):
            self.locate_btn.pack_forget()
        elif not self.locate_btn.winfo_manager():
            self.locate_btn.pack(side="left",padx=5)
        self.side_label.configure(text="拔模方向" if k=="draft" else "方向")
        for widget in (self.side_label,self.dialog.fields_selector["方向"]):
            if k in ELEMENTS and k!="draft":
                widget.grid_remove()
            else:
                widget.grid()
        if k in ELEMENTS:
            keys=[SIZE[k]]
            if k=="draft":
                defaults["angle"]=3
                keys.append("plane")
        elif k in FINISH:
            keys=[FINISH[k],"plane"]
        elif k in EXTRA:
            keys=[*uv,*SIZES[mode],"plane"]
        else:
            keys=[*uv,*SHAPE[k],"depth","plane"]
        for row,key in enumerate(keys):
            label=FIELDS[key]
            if k=="rib" and key!="plane":
                label=("起点 "+key.upper()) if key in uv else {
                    "length":"筋板长度","thickness":"筋板厚度","depth":"起点高度","tip":"末端高度","angle":"延伸角 °"}[key]
            elif k=="face_pull":
                label="推拉距离"
            elif key=="diameter" and k=="slot":
                label="槽宽"
            elif key=="diameter" and mode=="sweep":
                label="截面直径"
            elif key=="corner" and mode=="sweep":
                label="弯曲半径"
            elif key=="plane":
                label=("中性面 " if k=="draft" else "基准面 ")+axis
            elif k=="draft" and key=="angle":
                label="拔模角 °"
            elif key=="depth":
                label="凸台高度" if positive and not k.endswith("_cut") else "切除深度"
            elif key=="angle" and mode in SIZES:
                label={"revolve":"旋转量 °","sweep":"路径方位 °"}.get(mode,"平面转角 °")
            elif key in uv and k in PROFILES:
                label=("轴心 " if mode=="revolve" else "原点 ")+key.upper()
            ttk.Label(self.sizes,text=label).grid(row=row,column=0,pady=3,sticky="w")
            e=ttk.Entry(self.sizes,width=13)
            e.grid(row=row,column=1,padx=(16,0),pady=3,sticky="ew")
            if key=="plane":
                if self.previous_face and self.previous_face!=face:
                    value=""
                elif k=="draft" or self.previous_kind=="draft":
                    value=self.saved.get(k,{}).get(key,self.original.get(key,"") if k==original_kind else "")
                else:
                    value=vals.get("plane",self.original.get("plane","") if original_kind!="draft" else "")
            elif key in uv:
                value=vals.get(key,self.saved.get(k,{}).get(key,self.original.get(key,defaults[key])))
            elif key in self.saved.get(k,{}):
                value=self.saved[k][key]
            elif k==original_kind or (k in PROFILES and mode==original_kind.split("_")[0]):
                value=self.original.get(key,defaults.get(key,0))
            elif k in PROFILES and self.previous_kind in PROFILES and mode==self.previous_kind.split("_")[0]:
                value=vals.get(key,defaults.get(key,0))
                if key=="depth" and positive and value in ("0","0.0"):
                    value=defaults["depth"]
            elif key=="diameter" and mode!="sweep" and self.previous_kind in ("hole","slot","countersink","boss"):
                value=vals.get(key,defaults[key])
            else:
                value=defaults.get(key,0)
            e.insert(0,value)
            self.entries[key]=e
        self.previous_face, self.previous_kind=face,k
        plane=self.dialog.metrics["max" if face[0]=="+" else "min"]["XYZ".index(axis)]
        hint=f"基准面留空时从 {axis}={plane:g} 开始。"
        self.toggle_kind.grid_remove()
        if k in ELEMENTS:
            if self.picker:
                self.picker.stage(k)
            else:
                self.picker=ElementPicker(self.box,self,k,self.picks)
                self.picker.grid(row=0,rowspan=2,column=1,sticky="nsew",padx=(16,0))
            group=ttk.Frame(self.sizes)
            group.grid(row=len(keys),columnspan=2,pady=(12,0),sticky="ew")
            group.columnconfigure((0,1),weight=1)
            for index,(key,label) in enumerate(ELEMENTS.items()):
                btn=ttk.Button(group,text=label,width=-5,command=lambda v=key:self.switch(v))
                btn.grid(row=index//2,column=index%2,padx=2,pady=2,sticky="ew")
                if key==k:
                    btn.state(["disabled"])
                self.quick_buttons["pick_"+key]=btn
            hint={"face_pull":"点选一个平面，可选斜面。正数沿面法线拉出，负数切入。沿原面轮廓保留孔洞。",
                  "face_shell":"点选要去掉的面，向内抽壳。可多选。建议先抽壳，再开孔。",
                  "draft":"点选平行于拔模方向的侧壁。中性面留空取反向一端，正角沿拔模方向收窄，负角放宽。"
                  }.get(k,"点选一条或多条边，橙色表示已选。相切边可能一起变化。点三维预览核对。")
        elif k in PROFILES:
            cut=k.endswith("_cut")
            self.toggle_kind.configure(text="改为增加材料" if cut else "改为切除材料")
            self.toggle_kind.grid()
            sections=self.profiles.get(mode)
            if not sections and mode==original_kind.split("_")[0]:
                sections={key:self.original[key] for key in ("points","top_points") if key in self.original}
            self.sketch=ProfileEditor(self.box,k,uv,self.entries,sections,self.s)
            self.sketch.grid(row=0,rowspan=2,column=1,sticky="nsew",padx=(16,0))
            hint+={
                "extrude":"输入轮廓点或拖动顶点。"+("深度 0 表示贯穿。" if cut else "沿法线向外拉伸。"),
                "revolve":"横轴填半径，纵轴为"+("切入" if cut else "向外")+"距离。底边贴近基准面，360° 旋转整圈。",
                "loft":"连接两截面。两边顶点数相同，按同一方向排列。"+("深度须小于板厚。" if cut else ""),
                "sweep":"由原点沿法线"+("向内" if cut else "向外")+"，方向角从 "+uv[0].upper()+" 转向 "+uv[1].upper()+"。弯曲半径按中心线量。",
            }[mode]
        elif k in FINISH:
            hint="留空取当前实体在该方向最外侧的唯一平面。"
            hint+=("移除整面并向内抽壳。建议先抽壳再加孔槽。" if k=="shell" else
                   "作用于整圈外缘，保留孔口。请先预览。")
        elif k=="rib":
            hint=f"筋板沿中心线从高端延伸。0° 指向 +{uv[0].upper()}，90° 指向 +{uv[1].upper()}。末端填 0 为三角筋，填起点高度为直筋。"
        elif k=="countersink":
            hint="留空自动找该孔口平面。夹角为锥面两侧总角度。深度填 0 贯穿，可用孔向导计算。"
        else:
            hint+="凸台向外延伸。" if k in ("pad","boss") else "深度 0 贯穿。"
            if k=="hole":
                hint+="普通孔的两个沉孔参数填 0。点孔向导可按实物尺寸配孔。"
            if k in ("pad","pocket","slot"):
                hint+="平面坐标轴为 "+uv.upper()+"。"
        if self.seeded and k not in ELEMENTS and face==self.original["face"]:
            hint="已带入选面和坐标。"+hint
        if self.original.get("suppressed"):
            hint="该项已停用，预览时暂时启用。"+hint
        self.message.configure(fg="#526783")
        self.hint=hint
        self.tip.set(hint)
        for e in self.entries.values():
            e.bind("<KeyRelease>",lambda _:self.clear_alert(),add="+")
        fit_dialog(self,self.dialog.app)

    def close(self):
        self.destroy()
        self.dialog.grab_set()

    def clear_alert(self):
        if self.message.cget("fg")=="#a3431d":
            self.message.configure(fg="#526783")
            self.tip.set(self.hint)

    def locate(self):
        if self.sketch:
            try:
                self.sketch.commit_fields()
            except ValueError as exc:
                self.alert(exc)
                return
        def place(face,plane,coords):
            if face!=self.previous_face:
                self.side.set(SIDES[face])
                self.fields()
            for k,v in {**coords,"plane":plane}.items():
                set_text(self.entries[k],v)
            self.clear_alert()
            self.tip.set("已从模型带入位置和基准面。可再改坐标，然后点三维预览。")
        popup=Placement(self,SIDES,place)
        fit_dialog(popup,self.dialog.app)
        return popup

    def wizard(self):
        k,_=self.choice()
        values={"type":k}
        if k in ("hole","countersink"):
            for key,entry in self.entries.items():
                try:
                    number=float(entry.get())
                except ValueError:
                    continue
                if math.isfinite(number) and 0<=number<=1e6:
                    values[key]=number

        def apply(data):
            self.switch(data["type"])
            for key in ("diameter","depth","counterbore","counter_depth","sink_diameter","sink_angle"):
                if key in self.entries:
                    set_text(self.entries[key],data.get(key,0))
            self.tip.set("已带入孔向导尺寸。请确认基准面和孔位，再点三维预览。")
        popup=HoleWizard(self,values,apply,self.s)
        fit_dialog(popup,self.dialog.app)
        return popup

    def value(self):
        self.clear_alert()
        if self.sketch:
            self.sketch.commit_fields()
        data=parse_op(*self.choice(),{k:e.get() for k,e in self.entries.items()},
                      self.sketch.profiles if self.sketch else self.picker.value() if self.picker else None)
        return data

    def alert(self, exc):
        self.message.configure(fg="#a3431d")
        self.tip.set(str(exc))

    def preview_update(self):
        try:
            op=self.value()
        except ValueError as exc:
            self.alert(exc)
            return
        items=[*self.dialog.operations]
        items[self.index:self.index+1]=[op]
        self.check=Preview(self.dialog,parent=self,operations=items,index=self.index)
        return self.check

    def accept(self):
        try:
            op=self.value()
        except ValueError as exc:
            self.alert(exc)
            return
        if self.original.get("suppressed"):
            op["suppressed"]=True
        d=self.dialog
        d.before_change()
        d.operations[self.index:self.index+1]=[op]
        d.refresh(self.index)
        d.hint.set("特征已加入列表。可继续添加、预览，或重建并另存。")
        self.close()
