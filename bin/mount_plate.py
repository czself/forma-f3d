"""由 STEP 孔壁或测量记录的圆心创建安装板。保留实际孔位，方向与尺寸可核对。"""
import math
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from pathlib import Path

from part import Part,Hole
from properties_panel import center_window,write_table,tree
from sketch import Sketch


def dot(a,b):
    return math.fsum(x*y for x,y in zip(a,b))


def unit(a):
    length=math.hypot(*a)
    if not length>1e-9:
        raise ValueError("请选不同孔位，检查孔的轴向。")
    return [x/length for x in a]


def normal(item):
    a=item["axis"]
    if isinstance(a,str):
        if a not in ("X","Y","Z"):
            raise ValueError("只能从已知方向的完整圆孔取孔位。")
        return [float(k==a) for k in "XYZ"]
    return unit(a)


def plane_centers(rows,align,flip):
    """Project along a shared axis, keeping one centre per bore, not one per cylindrical patch."""
    if not rows:
        raise ValueError("请先选择至少一个孔位。")
    n=normal(rows[0])
    if max(n,key=abs)<0:
        n=[-x for x in n]
    if any(abs(dot(n,normal(item)))<1-1.e-7 for item in rows):
        raise ValueError("孔轴不平行，请只选同一方向的安装孔。")
    origin=rows[0]["point"]
    points=[[x-y for x,y in zip(item["point"],origin)] for item in rows]
    ref=[0,1,0] if abs(n[0])>.9 else [1,0,0]
    if align:
        for p in points[1:]:
            if math.hypot(*(x-dot(p,n)*z for x,z in zip(p,n)))>1e-5:
                ref=p
                break
    u=unit([x-dot(ref,n)*z for x,z in zip(ref,n)])
    v=[n[1]*u[2]-n[2]*u[1],n[2]*u[0]-n[0]*u[2],n[0]*u[1]-n[1]*u[0]]
    if flip:
        v=[-x for x in v]
    positions={}
    levels=[]
    for p,item in zip(points,rows):
        xy=dot(p,u),dot(p,v)
        key=next((pt for pt in positions if math.dist(pt,xy)<1.e-5),xy)
        positions[key]=min(positions.get(key,math.inf),item["diameter"])
        levels.append(dot(p,n))
    return positions,max(levels)-min(levels),u,v


def make(rows,*,margin,depth,diameter=None,align=False,flip=False,locked=True,precision=6):
    positions,spread,u,v=plane_centers(rows,align,flip)
    if not (0<margin<=10000 and 0<depth<=10000 and (diameter is None or 0<diameter<=10000)):
        raise ValueError("中心边距、厚度和孔径都需填写正数，孔径可留空沿用。")
    x,y=zip(*positions)
    def local(a,axis):
        return round(a-(max(axis)+min(axis))*.5,precision)
    holes=[Hole(local(px,x),local(py,y),diameter or round(d,precision)) for (px,py),d in positions.items()]
    if len(holes)>256:
        raise ValueError("一次最多生成 256 个安装孔。")
    if margin<=max(h.radius for h in holes):
        raise ValueError("请增大中心边距，孔边不能碰到板外沿。")
    rules=[dict(kind="fixed",ids=[i],x=h.x,y=h.y) for i,h in enumerate(holes)] if locked else []
    plate=Part(width=2*(margin+max(abs(h.x) for h in holes)),
               height=2*(margin+max(abs(h.y) for h in holes)),depth=depth,
               corner=0,edge=0,holes=holes,constraints=rules)
    plate.validate()
    return plate,spread,u,v


def records(history):
    return [p for pair in [*history.rows,[history.draft]] for p in pair if p and p.get("kind")=="center"]


def from_measurement(owner):
    if not owner.fresh():
        return
    points=records(owner.history)
    if not points:
        owner.app.status.set("请先选「圆心」，点取安装孔。多组测量记录可一起带入。")
        return
    return PlateWindow(owner.app,points,mesh=owner.history.mesh,measurement=owner)


class PlateWindow(tk.Toplevel):
    def __init__(self,app,rows,mesh=False,properties=None,measurement=None):
        super().__init__(properties or app)
        self.app=app
        self.properties=properties
        self.measurement=measurement
        self.rows=rows
        self.mesh=mesh
        self.title("按孔位做安装板")
        self.transient(properties or app)
        center_window(self,app,975,642)
        self.protocol("WM_DELETE_WINDOW",self.cancel)
        self.bind("<Escape>",lambda _:self.cancel())
        self.index=None
        self.part=None
        self.note=tk.StringVar()
        self.axes=tk.StringVar()
        self.dims=tk.StringVar()
        self.align=tk.BooleanVar(value=False)
        self.flip=tk.BooleanVar(value=False)
        self.locked=tk.BooleanVar(value=True)
        self.margin=tk.StringVar(value=f"{max(8,math.ceil(max(r['diameter'] for r in rows)/2)+3):g}")
        self.depth=tk.StringVar(value="3")
        self.diameter=tk.StringVar()
        box=ttk.Frame(self,padding=14)
        box.pack(fill="both",expand=True)
        top=ttk.Frame(box)
        top.pack(fill="x",pady=(0,8))
        ttk.Label(top,text="按孔位做安装板",style="Heading.TLabel").pack(side="left",padx=(0,10))
        ttk.Label(top,text="网格估算    ·    请核对原始尺寸" if mesh else "STEP 圆心    ·    单位 mm",
                  foreground="#995409" if mesh else "#436482").pack(side="left")
        ttk.Button(top,text="取消",command=self.cancel,width=-5).pack(side="right")
        bottom=ttk.Frame(box)
        bottom.pack(side="bottom",fill="x",pady=(9,0))
        self.buttons=[]
        for name,callback in [("打开草图",self.accept),("交给 AI 修改",lambda:self.accept(True)),
                              ("保存零件",self.save),("孔位 CSV",self.csv)]:
            btn=ttk.Button(bottom,text=name,command=callback,style="Primary.TButton" if name=="打开草图" else "TButton")
            btn.pack(side="right",padx=(6,0))
            self.buttons.append(btn)
        ttk.Label(bottom,textvariable=self.dims,foreground="#0b57ac",width=10).pack(side="left",fill="x",expand=True)
        ttk.Label(box,textvariable=self.note,foreground="#83560c",width=10,
                  wraplength=round(890*app.scale_ui)).pack(side="bottom",fill="x",pady=(7,0))
        left=ttk.Frame(box,width=round(359*app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,12))
        left.pack_propagate(False)
        for label,var in [("板厚",self.depth),("最外排孔心到板边",self.margin),("统一孔径，留空沿用",self.diameter)]:
            row=ttk.Frame(left)
            row.pack(fill="x",pady=2)
            ttk.Label(row,text=label).pack(side="left")
            ttk.Entry(row,width=10,textvariable=var).pack(side="right")
            var.trace_add("write",self.refresh)
        for label,var in [("首两孔连线作为水平方向",self.align),("上下翻转孔位",self.flip),("锁定孔心，改板长宽时保留孔距",self.locked)]:
            ttk.Checkbutton(left,text=label,variable=var,command=self.refresh).pack(anchor="w",pady=2)
        bar=ttk.Frame(left)
        bar.pack(fill="x",pady=(6,4))
        ttk.Label(bar,text="原图圆心    按 Ctrl 多选").pack(side="left")
        ttk.Button(bar,text="全选",width=-4,command=self.all).pack(side="right")
        self.table=tree(left,[("i","编号",43),("d","直径",64),("x","X",76),("y","Y",76),("z","Z",76)],app.scale_ui)
        for i,p in enumerate(rows):
            self.table.insert("","end",iid=str(i),values=(i+1,*[f"{x:.6g}" for x in [p["diameter"],*p["point"]]]))
        self.table.bind("<<TreeviewSelect>>",self.refresh)
        right=ttk.Frame(box)
        right.pack(fill="both",expand=True)
        ttk.Label(right,textvariable=self.axes,width=12,foreground="#3f5f81").pack(side="bottom",fill="x",pady=(7,0))
        self.preview=Sketch(right,self)
        self.preview.pack(fill="both",expand=True)
        self.preview.bind("<Configure>",self.refresh)
        self.all()
        self.refresh()
        self.grab_set()

    def all(self):
        self.table.selection_set(self.table.get_children())

    def refresh(self,*_):
        chosen=[self.rows[int(i)] for i in self.table.selection()]
        try:
            d=self.diameter.get().strip()
            p,z,u,v=make(chosen,margin=float(self.margin.get()),depth=float(self.depth.get()),
                         diameter=float(d) if d else None,align=self.align.get(),flip=self.flip.get(),
                         locked=self.locked.get(),precision=3 if self.mesh else 6)
        except (ValueError,OverflowError) as exc:
            self.part=None
            self.preview.delete("all")
            self.note.set(str(exc) if str(exc) and not str(exc).isascii() else "请检查所选孔和数字尺寸。")
            self.axes.set("")
            self.dims.set("")
        else:
            self.part=p
            self.preview.draw()
            self.dims.set(f"{p.width:.6g} × {p.height:.6g} × {p.depth:g} mm    {len(p.holes)} 孔")
            def vector(a):
                return "("+", ".join(f"{x:.3g}" if abs(x)>.0005 else "0" for x in a)+")"
            self.axes.set("板 X "+vector(u)+"    板 Y "+vector(v))
            note=f"沿孔轴投影为通孔。原圆心高差 {z:.5g} mm。"
            if len(p.holes)<len(chosen):
                note+=f"已合并 {len(chosen)-len(p.holes)} 个同轴位置，默认用较小直径。"
            self.note.set(note+"请核对孔径、安装方向和间隙。")
        for btn in self.buttons:
            btn.state(["!disabled" if self.part else "disabled"])

    def save(self):
        from file_actions import save_data
        dest=filedialog.asksaveasfilename(parent=self,title="保存安装板",initialfile="安装板.fpart",
              defaultextension=".fpart",filetypes=[("可编辑零件","*.fpart")])
        if dest:
            try:
                save_data(Path(dest),(".fpart",),data=self.part.dumps())
                self.note.set("已保存 "+str(dest))
            except (OSError,ValueError) as exc:
                self.note.set(str(exc))

    def csv(self):
        def rows():
            yield ["孔号","相对板中心 X(mm)","相对板中心 Y(mm)","直径(mm)","数据来源"]
            for i,h in enumerate(self.part.holes,1):
                yield [i,h.x,h.y,h.diameter,"网格估算" if self.mesh else "STEP 圆心"]
        try:
            dest=write_table(self,"安装板孔位",rows())
            if dest:
                self.note.set("已保存 "+str(dest))
        except (OSError,ValueError) as exc:
            self.note.set(str(exc))

    def accept(self,ai=False):
        app=self.app
        if not self.part or app.task or (self.measurement and not self.measurement.fresh()):
            return
        if ai and not app.can_replace():
            return
        design=app.design
        if design.modified() or design.part!=design.saved:
            if not messagebox.askyesno("打开安装板","零件设计里有未保存的修改，仍要载入安装板吗？",parent=self):
                return
        self.destroy()
        if self.properties:
            self.properties.destroy()
        app.edit_sources.pop("part",None)
        if design.commit(self.part):
            origin="按网格估算孔位生成，请核对尺寸。" if self.mesh else "已按选中孔位生成草图。"
            if ai:
                app.compose_part_ai()
                app.prompt.insert("1.0","保留现有安装孔的中心距和孔径，"+("孔位为网格估算，" if self.mesh else ""))
                app.prompt.focus_set()
            app.status.set(origin+("请补充要求后再生成。" if ai else "点「重建三维」查看实体，Ctrl + S 保存。"))

    def cancel(self):
        self.destroy()
        if self.properties and self.properties.winfo_exists():
            self.properties.grab_set()
