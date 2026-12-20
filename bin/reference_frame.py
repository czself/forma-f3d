"""从装配实例和已量取的三维点读取安装位置。内部列向量，平移用毫米。"""

import json
import math
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk, filedialog

import numpy as np

from properties_panel import center_window, tree


def instance_pose(values):
    """Scene writes column-major glTF node transforms with metre translations."""
    matrix=np.array(values,dtype=float).reshape(4,4).T
    r=matrix[:3,:3]
    if (not np.isfinite(matrix).all() or not np.allclose(matrix[3],(0,0,0,1),rtol=0,atol=1e-7)
            or not np.allclose(r.T@r,np.eye(3),rtol=0,atol=1e-5) or np.linalg.det(r)<0):
        raise ValueError("含镜像、缩放或非刚体变换，无法确定安装朝向。请用三个测量点建系。")
    u,_,vh=np.linalg.svd(r)
    matrix[:3,:3]=u@vh
    matrix[:3,3]*=1000
    return matrix


def three_points(o,x_side,y_side):
    o,x_side,y_side=np.asarray([o,x_side,y_side],dtype=float)
    x=x_side-o
    y=y_side-o
    length=np.linalg.norm(x)
    if min(length,np.linalg.norm(y))<1e-6:
        raise ValueError("选点重合。请分别选原点、X 正方向上的点和 Y 正侧的点。")
    x/=length
    z=np.cross(x,y)
    if np.linalg.norm(z)<1e-5*np.linalg.norm(y):
        raise ValueError("三个点几乎在同一直线上，请换一个离 X 轴较远的 Y 侧点。")
    z/=np.linalg.norm(z)
    result=np.eye(4)
    result[:3,:3]=np.column_stack((x,np.cross(z,x),z))
    result[:3,3]=o
    return result


def xyzw(r):
    # Four times the outer product q qᵀ. Choose the most stable column, even at π.
    a,b,c=r[0]
    d,e,f=r[1]
    g,h,i=r[2]
    q4=np.array([[1+a-e-i,b+d,c+g,h-f],
                 [b+d,1-a+e-i,f+h,c-g],
                 [c+g,f+h,1-a-e+i,d-b],
                 [h-f,c-g,d-b,1+a+e+i]])
    q=q4[:,np.argmax(q4.diagonal())]
    q/=np.linalg.norm(q)
    return -q if q[3]<0 else q


def pose_record(parent,child):
    """Return T_AB such that p_A = R_AB p_B + t_AB."""
    t=np.eye(4)
    r=t[:3,:3]=parent[:3,:3].T@child[:3,:3]
    pos=t[:3,3]=parent[:3,:3].T@(child[:3,3]-parent[:3,3])
    horizontal=math.hypot(r[0,0],r[1,0])
    pitch=math.atan2(-r[2,0],horizontal)
    if horizontal>1e-9:
        roll=math.atan2(r[2,1],r[2,2])
        yaw=math.atan2(r[1,0],r[0,0])
    else:
        roll=0.
        yaw=math.atan2(-r[0,1],r[1,1])
    return dict(translation_mm=pos.tolist(),translation_m=(pos/1000).tolist(),
                distance_mm=float(np.linalg.norm(pos)),rotation_xyzw=xyzw(r).tolist(),
                rpy_rad=[roll,pitch,yaw],rpy_singular=horizontal<=1e-9,matrix_mm=t.tolist())


def numbers(values):
    return " ".join(f"{v:.12g}" if abs(v)>1e-13 else "0" for v in values)


def urdf(data):
    return f'<origin xyz="{numbers(data["translation_m"])}" rpy="{numbers(data["rpy_rad"])}"/>'


def display(value):
    return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value)>=.00005 else "0"


def open_coordinates(app,panel=None,measurement=None):
    if measurement and not measurement.fresh():
        return
    return FrameDialog(app,panel,measurement)


class FrameDialog(tk.Toplevel):
    def __init__(self,app,panel=None,measurement=None):
        super().__init__(app)
        self.app=app
        self.panel=panel
        self.measurement=measurement
        self.title("安装坐标   ·   看图建模")
        self.transient(app)
        center_window(self,app,976,642)
        self.bind("<Escape>",lambda _:self.destroy())
        self.bind("<Control-f>",lambda _:self.search.focus_set())
        self.grab_set()
        self.data=None
        self.labels={"world":"原图坐标系"}
        self.poses={"world":np.eye(4)}
        self.points={}
        self.custom=0
        self.kinds={"world":"原图"}
        self.a="world"
        self.b=None
        self.meta={}
        self.note=tk.StringVar()
        self.query=tk.StringVar()
        self.summary=tk.StringVar()
        self.pair=[tk.StringVar(),tk.StringVar()]
        self.hint=tk.StringVar()
        self.details=tk.StringVar()
        self.selected=[]
        if panel is not None:
            self.meta=app.sw_files.get(panel.path,(None,{}))[1]
            index=panel.index
            self.selected=sorted(panel.selected&index.drawable)
            for k in self.selected+sorted(index.drawable-panel.selected):
                entry=index.nodes[k]
                self.labels[k]=" / ".join(entry.path)
                self.kinds[k]=("所选" if k in panel.selected else "部件") + (" · 补显" if entry.recovered else "")
            if len(self.selected)==2:
                self.a,self.b=self.selected
            elif len(self.selected)==1:
                self.b=self.selected[0]
        if measurement:
            h=measurement.history
            for i,pair in enumerate([*h.rows,[h.draft]],1):
                for letter,item in zip("AB",pair):
                    if not item:
                        continue
                    key=f"{i}{letter}"
                    self.points[key]=item["point"]
                    self.poses[key]=np.eye(4)
                    self.poses[key][:3,3]=item["point"]
                    self.labels[key]=key+"   ("+",  ".join(map(display,item["point"]))+") mm"
                    self.kinds[key]="测量点"
            if self.points and self.b is None:
                self.b=next(reversed(self.points))
        self.build()
        self.refresh()
        self.update_values()
        self.search.focus_set()

    def build(self):
        main=ttk.Frame(self,padding=(14,11))
        main.pack(fill="both",expand=True)
        ttk.Label(main,text="安装坐标     目标 B 相对基准 A 的位置和朝向",style="Heading.TLabel").pack(anchor="w")
        title="选中左侧一项，设为基准或目标。双击可直接更换目标。"
        if self.panel:
            title+="  采用原装配位置，爆炸视图不影响读数。"
        ttk.Label(main,text=title,foreground="#536882").pack(anchor="w",pady=(4,9))
        footer=ttk.Frame(main)
        footer.pack(side="bottom",fill="x",pady=(8,0))
        ttk.Button(footer,text="关闭",width=-5,command=self.destroy).pack(side="right")
        ttk.Label(footer,textvariable=self.note,width=8,foreground="#185fa7").pack(side="left",expand=True,fill="x")
        self.outputs=[]
        for label,action in [("导出 JSON",self.save),("复制 URDF",lambda:self.copy(True)),("复制 JSON",self.copy)]:
            btn=ttk.Button(footer,text=label,width=-7,command=action)
            btn.pack(side="right",padx=(0,5))
            self.outputs.append(btn)
        self.point_row(main)
        body=ttk.Frame(main)
        body.pack(fill="both",expand=True)
        body.columnconfigure(0,weight=4,uniform="pane")
        body.columnconfigure(1,weight=6,uniform="pane")
        body.rowconfigure(0,weight=1)
        left=ttk.Frame(body)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,13))
        right=ttk.Frame(body)
        right.grid(row=0,column=1,sticky="nsew")
        bar=ttk.Frame(left)
        bar.pack(fill="x",pady=(0,6))
        ttk.Label(bar,text="查找").pack(side="left",padx=(0,5))
        self.search=ttk.Entry(bar,textvariable=self.query,width=8)
        self.search.pack(side="left",expand=True,fill="x")
        ttk.Button(bar,text="清空",width=-4,command=lambda:self.query.set("")).pack(side="left",padx=(4,0))
        self.query.trace_add("write",self.refresh)
        self.search.bind("<Return>",lambda _:self.assign("b"))
        actions=ttk.Frame(left)
        actions.pack(side="bottom",fill="x",pady=(5,0))
        for text,cmd in (("设为基准 A",lambda:self.assign("a")),("设为目标 B",lambda:self.assign("b")),("互换",self.swap)):
            ttk.Button(actions,text=text,width=-4,command=cmd).pack(side="left",expand=True,fill="x")
        ttk.Label(left,textvariable=self.details,width=8,foreground="#465f7f").pack(side="bottom",fill="x",pady=(4,0))
        self.list=tree(left,[("kind","类型",85),("name","零件实例 / 测量点",237)],self.app.scale_ui)
        self.list.configure(selectmode="browse")
        self.list.bind("<<TreeviewSelect>>",self.identify)
        self.list.bind("<Double-1>",lambda e:self.assign("b") if self.list.identify_row(e.y) else None)
        self.list.bind("<Return>",lambda _:self.assign("b"))
        for i,label in enumerate(("基准 A","目标 B")):
            line=ttk.Frame(right)
            line.pack(fill="x",pady=(2,3))
            ttk.Label(line,text=label,foreground=("#345572","#0b68c8")[i]).pack(side="left")
            field=ttk.Entry(line,width=5,textvariable=self.pair[i],state="readonly")
            field.pack(side="left",padx=(8,0),fill="x",expand=True)
            self.pair[i].trace_add("write",lambda *_,w=field:w.after_idle(lambda:w.xview_moveto(1)))
        ttk.Label(right,textvariable=self.summary,style="Heading.TLabel",foreground="#115ea6",
                  width=10).pack(fill="x",pady=(9,3))
        self.values=[]
        table=ttk.Frame(right)
        table.pack(fill="x")
        for j,caption in enumerate(("方向","位置  mm","位置  m","绕轴角  °")):
            table.columnconfigure(j,weight=1 if j else 0)
            tk.Label(table,text=caption,bg="#e1ebf6",fg="#345572",padx=6,pady=4).grid(row=0,column=j,sticky="ew")
        for i,(axis,color) in enumerate(zip("XYZ",("#c23b39","#148353","#1769c2")),1):
            tk.Label(table,text=axis,fg=color,bg="#f5f8fb",pady=3).grid(row=i,column=0,sticky="ew")
            row=[]
            for j in range(1,4):
                value=tk.StringVar()
                row.append(value)
                tk.Label(table,textvariable=value,fg="#162f48",bg="#f5f8fb",pady=3).grid(row=i,column=j,sticky="ew")
            self.values.append(row)
        self.rotation=tk.StringVar()
        ttk.Label(right,textvariable=self.rotation,width=8).pack(fill="x",pady=(7,2))
        note=ttk.Label(right,textvariable=self.hint,foreground="#794e13",justify="left",width=8)
        note.pack(side="bottom",fill="x",pady=(4,0))
        note.bind("<Configure>",lambda e:note.configure(wraplength=max(100,e.width-6)))
        self.diagram=tk.Canvas(right,bg="#f5f8fb",height=58,width=100,highlightthickness=0)
        self.diagram.pack(fill="both",expand=True,pady=(4,0))
        self.diagram.bind("<Configure>",self.draw)

    def point_row(self,main):
        box=ttk.LabelFrame(main,text="用三点建立坐标系",padding=(8,5))
        box.pack(side="bottom",fill="x",pady=(8,0))
        tip="依次点原点、X 正方向、Y 正侧。第三点可以单独保留。"
        if len(self.points)<3:
            if self.measurement:
                tip=f"已取 {len(self.points)} 点。关闭此窗后在模型上继续选点。"+tip
            else:
                tip="回到模型，点「近似测距」。"+tip
            ttk.Label(box,text=tip,foreground="#536882").pack(anchor="w")
            return
        self.pickers=[]
        keys=list(self.points)
        for i,title in enumerate(("原点 O","X 正方向","Y 正侧")):
            ttk.Label(box,text=title).pack(side="left",padx=(6 if i else 0,4))
            picker=ttk.Combobox(box,values=keys,state="readonly",width=5)
            picker.current(len(keys)-3+i)
            picker.pack(side="left")
            self.pickers.append(picker)
        ttk.Button(box,text="建为基准 A",width=-7,command=lambda:self.create("a")).pack(side="left",padx=(12,4))
        ttk.Button(box,text="建为目标 B",width=-7,command=lambda:self.create("b")).pack(side="left")
        ttk.Label(box,text="Z 轴按右手定则",foreground="#536882").pack(side="right",padx=5)

    def create(self,role):
        keys=[p.get() for p in self.pickers]
        try:
            value=three_points(*(self.points[k] for k in keys))
        except ValueError as exc:
            self.note.set(str(exc))
            return
        self.custom+=1
        key=f"frame{self.custom}"
        self.poses[key]=value
        self.labels[key]=f"三点坐标系 {self.custom}   O / X / Y  ·  "+" / ".join(keys)
        self.kinds[key]="三点"
        setattr(self,role,key)
        self.query.set("")
        self.select(key)
        self.update_values()

    def select(self,key):
        if key in self.shown:
            self.list.selection_set(self.shown[key])
            self.list.see(self.shown[key])

    def refresh(self,*_):
        words=self.query.get().casefold().split()
        self.list.delete(*self.list.get_children())
        self.shown={}
        self.row_key={}
        self.details.set("")
        for k in ["world",*[f"frame{i}" for i in range(self.custom,0,-1)],*self.points,
                  *(k for k in self.labels if isinstance(k,int))]:
            label=self.labels[k]
            match=self.kinds[k]+" "+(self.panel.index.names[k] if isinstance(k,int) else label.casefold())
            if not all(w in match for w in words):
                continue
            if isinstance(k,int):
                label=self.panel.index.nodes[k].path[-1]
            row=self.list.insert("","end",values=(self.kinds[k],label))
            self.shown[k]=row
            self.row_key[row]=k
        if self.shown:
            self.select(self.b if self.b in self.shown else next(iter(self.shown)))

    def chosen(self):
        rows=self.list.selection()
        return self.row_key.get(rows[0]) if rows else None

    def identify(self,_):
        k=self.chosen()
        if k is not None:
            label=self.labels[k]
            if isinstance(k,int):
                cfg=self.panel.index.nodes[k].config
                if cfg:
                    label+=f"  ·  {cfg}"
            self.details.set(label)

    def assign(self,role):
        k=self.chosen()
        if k is None:
            self.note.set("请先在列表中选一项。")
            return
        setattr(self,role,k)
        self.update_values()

    def swap(self):
        if self.b is None:
            self.note.set("请先选择一个目标。")
            return
        self.a,self.b=self.b,self.a
        self.select(self.b)
        self.update_values()

    def pose(self,k):
        if k not in self.poses:
            self.poses[k]=instance_pose(self.panel.index.doc["nodes"][k]["matrix"])
        return self.poses[k]

    def description(self,k):
        data=dict(label=self.labels[k],kind="零件" if isinstance(k,int) else self.kinds[k])
        if isinstance(k,int):
            n=self.panel.index.nodes[k]
            data.update(configuration=n.config,recovered=n.recovered,partial=n.partial)
        if k in self.points:
            data["axes"]="parallel_to_drawing"
        return data

    def update_values(self):
        self.note.set("")
        self.data=None
        for k,v in zip((self.a,self.b),self.pair):
            v.set(self.labels.get(k,"从左侧选一项，点「设为目标 B」"))
        notes=[]
        use_points=any(k in self.points or self.kinds.get(k)=="三点" for k in (self.a,self.b))
        if self.meta.get("stale"):
            notes.append("历史视图，原件已有变化。")
        if any(isinstance(k,int) and k in self.panel.index.recovered for k in (self.a,self.b)):
            notes.append("含补显件，请核对原图。")
        if use_points and self.panel:
            notes.append("网格取点为近似值。")
        if any(k in self.points for k in (self.a,self.b)):
            notes.append("单个测量点只确定位置，轴与原图平行。")
        if not self.panel and not self.points:
            notes.append("先在三维上取点，再打开安装坐标。")
        else:
            notes.append("按 CAD 原点计算，实机光心、轴心和朝向需标定。")
        self.hint.set("".join(notes))
        if self.b is None or self.a==self.b:
            self.summary.set("请选择两个不同的坐标系" if self.b is not None else "请先选择目标 B")
        else:
            try:
                pose=pose_record(self.pose(self.a),self.pose(self.b))
                self.data=dict(parent=self.description(self.a),child=self.description(self.b),
                               convention="p_A = R_AB @ p_B + t_AB, R_AB = Rz(yaw) Ry(pitch) Rx(roll)",
                               source="CAD",note=self.hint.get(),**pose)
                self.summary.set("两原点距离   "+display(pose["distance_mm"])+" mm")
                if pose["rpy_singular"]:
                    self.note.set("俯仰为 ±90°，横滚按 0° 表示。请以四元数为准。")
            except ValueError as exc:
                self.summary.set("无法计算安装朝向")
                self.note.set(str(exc))
        for i,row in enumerate(self.values):
            xyz=["—"]*3
            if self.data:
                xyz=[display(pose["translation_mm"][i]),f'{pose["translation_m"][i]:.7f}'.rstrip("0").rstrip("."),
                     display(math.degrees(pose["rpy_rad"][i]))]
            for label,text in zip(row,xyz):
                label.set("0" if text=="-0" else text)
        self.rotation.set("四元数  x y z w     "+("    ".join(map(display,pose["rotation_xyzw"])) if self.data else "—"))
        for btn in self.outputs:
            btn.state(["!disabled" if self.data else "disabled"])
        self.draw()

    def draw(self,_=None):
        canvas=self.diagram
        canvas.delete("all")
        w,h=canvas.winfo_width(),canvas.winfo_height()
        if not self.data or h<57 or w<150:
            return
        r=np.array(self.data["matrix_mm"])[:3,:3]
        # Both triads share the same isometric projection. Only directions are shown.
        projection=np.array([[math.sqrt(.5),-math.sqrt(.5),0],[1/math.sqrt(6),1/math.sqrt(6),-math.sqrt(2/3)]])
        size=min((h-26)*.47,(w-55)*.19)
        for cx,label,rot in ((w*.25,"A",np.eye(3)),(w*.75,"B",r)):
            center=np.array([cx,h/2])
            canvas.create_text(cx-w*.20,14,text=label,fill="#365577")
            for name,color,axis in zip("XYZ",("#c23b39","#148353","#1769c2"),rot.T):
                ray=projection@axis
                if np.linalg.norm(ray)<.04:
                    mark="⊙" if axis.sum()>0 else "⊗"
                    canvas.create_text(cx+10,h/2,text=mark+name,fill=color,anchor="w")
                    continue
                canvas.create_line(*center,*(center+ray*size),fill=color,arrow="last",width=2)
                canvas.create_text(*(center+ray*(size+10)),text=name,fill=color)

    def encoded(self):
        return json.dumps(self.data,ensure_ascii=False,indent=2,allow_nan=False)

    def copy(self,xml=False):
        if not self.data:
            return
        self.clipboard_clear()
        self.clipboard_append(urdf(self.data) if xml else self.encoded())
        self.note.set("已复制 URDF origin，位置为米，角度为弧度。" if xml else "已复制 JSON，包含毫米和米两组位置。")

    def save(self):
        if not self.data:
            return
        target=filedialog.asksaveasfilename(parent=self,title="保存安装坐标，请使用新文件名",
             defaultextension=".json",filetypes=[("JSON","*.json")],initialfile="安装坐标.json",confirmoverwrite=False)
        if not target:
            return
        from convert_model import publish
        path=Path(target)
        try:
            if path.suffix.casefold()!=".json":
                raise ValueError("请使用 .json 文件名。")
            with tempfile.TemporaryDirectory(dir=path.parent,prefix=".forma-frame-") as folder:
                staged=Path(folder)/"pose.json"
                staged.write_text(self.encoded()+"\n",encoding="utf-8")
                publish(staged,path)
            self.note.set("已保存到 "+path.name)
        except (OSError,ValueError) as exc:
            self.note.set("保存失败。"+str(exc)[:120])
