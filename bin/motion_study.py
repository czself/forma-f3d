"""按指定刚体路径预览和检查 STEP 装配；不改写原装配或配合。"""
from pathlib import Path
import json
import math
import tempfile
import time
import tkinter as tk
from tkinter import ttk, filedialog

from geometry_job import Job
from mesh_channel import MeshChannel
from pair_data import checked
from properties_panel import center_window,tree,write_table
from sheet_metal import copy_result

TOOL=Path(__file__).resolve().with_name("step-tool")
AXES={"X":[1,0,0],"Y":[0,1,0],"Z":[0,0,1]}


def transform(spec,t):
    """The same world-axis rotation followed by translation as native motion::transform."""
    v=spec["axis"]
    length=math.hypot(*v)
    x,y,z=[a/length for a in v]
    c=math.cos(math.radians(spec["angle"])*t)
    s=math.sin(math.radians(spec["angle"])*t)
    d=1-c
    matrix=[[c+x*x*d,x*y*d-z*s,x*z*d+y*s],
            [x*y*d+z*s,c+y*y*d,y*z*d-x*s],
            [x*z*d-y*s,y*z*d+x*s,c+z*z*d]]
    p=spec["pivot"]
    for i,row in enumerate(matrix):
        row.append(t*spec["offset"][i]+p[i]-sum(a*b for a,b in zip(row,p)))
    return matrix


def result_label(frame):
    if frame.get("overlap",0)>0:
        return "干涉"
    if frame.get("hits"):
        return "接触" if frame["distance"]==0 else "近距"
    return "未算完" if frame["failed"] else "超出阈值"


class Study(MeshChannel,tk.Toplevel):
    def __init__(self,panel):
        super().__init__(panel.app)
        self.app=panel.app
        self.parent=panel
        self.transient(self.app)
        self.title("运动检查    ·    STEP 装配")
        center_window(self,self.app,1140,730)
        self.minsize(min(900,self.winfo_screenwidth()-38),min(580,self.winfo_screenheight()-90))
        self.init_channel()
        self.path=panel.root/"pick.glb"
        self.root=panel.root
        self.job=Job(self,self.done,self.fail_job)
        self.stamp=panel.stamp
        self.snap=self.after_play=self.drag_timer=self.output=None
        self.rows=[]
        self.ids=sorted(panel.bodies)
        moving=sorted(panel.selection())
        if not moving or len(moving)==len(self.ids):
            moving=[self.ids[-1]]
        self.moving=set(moving)
        self.settings={}
        self.axis=tk.StringVar(value="Z")
        self.ratio=tk.DoubleVar(value=0.)
        self.track=tk.StringVar()
        self.note=tk.StringVar(value="蓝色为运动件，其他零件固定。可在三维图中点选，按 Ctrl 多选。")
        self.info=tk.StringVar()
        self.build()
        self.center()
        self.describe()
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.update_idletasks()
        self.grab_set()
        self.launch("step_pick_worker.py")

    def build(self):
        box=ttk.Frame(self,padding=12)
        box.pack(fill="both",expand=True)
        top=ttk.Frame(box)
        top.pack(fill="x",pady=(0,8))
        ttk.Label(top,text="运动检查",style="Heading.TLabel").pack(side="left",padx=(0,20))
        for name,fn in [("检查全程",self.run),("问 AI",self.ask),("导出结果",self.export),("导出此姿态 STEP",self.pose),("取消计算",self.cancel)]:
            b=ttk.Button(top,text=name,command=fn,width=-6,style="Primary.TButton" if name=="检查全程" else "TButton")
            b.pack(side="left",padx=2)
            if name=="问 AI":
                self.ask_button=b
            if name=="导出结果":
                self.export_button=b
            if name=="取消计算":
                self.cancel_button=b
        ttk.Button(top,text="关闭",command=self.close,width=-5).pack(side="right")
        ttk.Label(box,textvariable=self.note,foreground="#113969",width=8).pack(side="bottom",fill="x",pady=(7,0))
        left=ttk.Frame(box,width=round(332*self.app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,10))
        left.pack_propagate(False)
        ttk.Label(left,textvariable=self.info,foreground="#075aa8",width=8).pack(fill="x",pady=4)
        names=tk.Listbox(left,selectmode="extended",height=4,exportselection=False,highlightthickness=1,
                         borderwidth=0,bg="#f4f8fd",fg="#102f55",selectbackground="#1464b9")
        for i in self.ids:
            names.insert("end",f"  {i}    {self.parent.names[i]}")
            if i in self.moving:
                names.selection_set(i-1)
        names.see(min(self.moving)-1)
        names.bind("<<ListboxSelect>>",self.change_selection)
        self.names=names
        names.pack(fill="both",expand=True,pady=(2,7))

        def triple(label,keys,defaults):
            row=ttk.Frame(left)
            row.pack(fill="x",pady=4)
            ttk.Label(row,text=label).pack(side="left")
            for k,default in zip(keys,defaults):
                var=self.settings[k]=tk.StringVar(value=str(default))
                entry=ttk.Entry(row,textvariable=var,width=5)
                entry.pack(side="left",fill="x",expand=True,padx=(5,0))
                entry.bind("<Return>",lambda _:self.preview(True))
                var.trace_add("write",self.changed)

        triple("位移 XYZ",("x","y","z"),(0,0,10))
        axis=ttk.Frame(left)
        axis.pack(fill="x",pady=4)
        ttk.Label(axis,text="绕轴旋转").pack(side="left")
        for label in AXES:
            ttk.Radiobutton(axis,text=label,value=label,variable=self.axis,command=self.changed).pack(side="left",padx=3)
        self.settings["angle"]=tk.StringVar(value="0")
        self.settings["angle"].trace_add("write",self.changed)
        ttk.Entry(axis,width=5,textvariable=self.settings["angle"]).pack(side="left",fill="x",expand=True)
        ttk.Label(axis,text=" °").pack(side="left")
        triple("轴心 XYZ",("cx","cy","cz"),(0,0,0))
        centers=ttk.Frame(left)
        centers.pack(fill="x",pady=3)
        for title,fn in (("所选中心",self.center),("世界原点",lambda:self.center(True)),("清零位移",self.zero)):
            ttk.Button(centers,text=title,width=-4,command=fn).pack(side="left",fill="x",expand=True,padx=(0,3))
        triple("采样数 / 间隙 mm",("samples","gap"),(13,1))
        ttk.Label(left,text="先旋转再平移。按指定位置采样，两个采样点之间的碰撞可能漏检。",wraplength=round(302*self.app.scale_ui),
                  foreground="#4a607b").pack(fill="x",pady=(4,6))
        ttk.Label(left,text="点结果行查看该位置    ·    橙色为重点检查对",foreground="#245787").pack(anchor="w",pady=3)
        self.table=tree(left,[("p","行程",65),("s","状态",78),("pair","编号",71),("gap","间隙 mm",82)],self.app.scale_ui)
        self.table.tag_configure("hit",foreground="#b93216")
        self.table.tag_configure("near",foreground="#955900")
        self.table.bind("<<TreeviewSelect>>",self.select_result)
        right=ttk.Frame(box)
        right.pack(side="left",fill="both",expand=True)
        bar=ttk.Frame(right)
        bar.pack(fill="x",pady=(0,6))
        for label,view in (("轴测","iso"),("正视","front"),("俯视","top"),("右视","right"),("正交","ortho")):
            ttk.Button(bar,text=label,width=-4,command=lambda name=view:self.send("view",name)).pack(side="left",padx=2)
        self.fade=tk.BooleanVar()
        ttk.Checkbutton(bar,text="淡化固定件",variable=self.fade,command=lambda:self.preview(False)).pack(side="right")
        controls=ttk.Frame(right)
        controls.pack(side="bottom",fill="x",pady=(6,0))
        for label,fn in (("起点",lambda:self.goto(0)),("播放",self.play),("终点",lambda:self.goto(1))):
            b=ttk.Button(controls,text=label,width=-4,command=fn)
            b.pack(side="left",padx=2)
            if label=="播放":
                self.play_button=b
        ttk.Label(controls,textvariable=self.track,width=9,anchor="e").pack(side="right")
        self.scale=ttk.Scale(controls,variable=self.ratio,from_=0,to=1,command=self.drag)
        self.scale.pack(side="left",fill="x",expand=True,padx=5)
        self.canvas=tk.Frame(right,bg="#e7edf5")
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",self.resize)
        self.controls()

    def controls(self):
        self.cancel_button.state(["!disabled" if self.job.proc else "disabled"])
        self.export_button.state(["!disabled" if self.rows else "disabled"])
        self.ask_button.state(["!disabled" if self.rows and not self.job.proc else "disabled"])

    def center(self,origin=False):
        parts=[self.parent.bodies[i] for i in self.moving]
        if not parts:
            return
        for i,k in enumerate(("cx","cy","cz")):
            n=(min(b["min"][i] for b in parts)+max(b["max"][i] for b in parts))/2
            self.settings[k].set("0" if origin else f"{n:.8g}")

    def zero(self):
        for k in "xyz":
            self.settings[k].set("0")

    def describe(self):
        self.info.set(f"运动件 {len(self.moving)}    ·    固定件 {len(self.ids)-len(self.moving)}    ·    含隐藏件")

    def change_selection(self,event=None):
        chosen={i+1 for i in self.names.curselection()}
        if chosen==self.moving:
            return
        self.moving=chosen
        self.center()
        self.describe()
        self.changed()
        self.preview(False)

    def spec(self):
        if not self.moving or len(self.moving)==len(self.ids):
            raise ValueError("请选择至少一个运动件，并保留至少一个固定件。")
        try:
            values={key:float(field.get()) for key,field in self.settings.items()}
        except ValueError:
            raise ValueError("请将位移、角度、采样数和间隙填为数字。") from None
        if any(not math.isfinite(x) or abs(x)>1e6 for x in values.values()):
            raise ValueError("输入的数字超出范围。")
        if not 2<=values["samples"]<=121 or not values["samples"].is_integer() or not 0<=values["gap"]<=1e4:
            raise ValueError("采样数为 2 至 121 的整数，间隙阈值为 0 至 10000 mm。")
        return dict(moving=sorted(self.moving),fixed=sorted(set(self.ids)-self.moving),
                    axis=AXES[self.axis.get()],angle=values["angle"],pivot=[values[k] for k in ("cx","cy","cz")],
                    offset=[values[k] for k in "xyz"],samples=int(values["samples"]),gap=values["gap"])

    def changed(self,*_):
        self.pause()
        self.cancel()
        if self.rows:
            self.rows=[]
            self.table.delete(*self.table.get_children())
        self.controls()
        if self.drag_timer:
            self.after_cancel(self.drag_timer)
        self.drag_timer=self.after(120,self.delayed)

    def delayed(self):
        self.drag_timer=None
        self.preview(False)

    def preview(self,fit=False,highlight=None,frame_only=False):
        t=self.ratio.get()
        self.track.set(f"{t*100:.1f}%")
        if not self.window:
            return
        try:
            spec=self.spec()
        except ValueError as exc:
            self.note.set(str(exc))
            return
        ids=[i-1 for i in spec["moving"]]
        if not frame_only:
            self.send("state",[i-1 for i in self.ids],ids,0,self.fade.get(),False,False)
        self.send("motion",ids,transform(spec,t),[i-1 for i in (highlight or [])],fit)

    def goto(self,t):
        self.pause()
        self.ratio.set(t)
        self.preview(True)

    def drag(self,_):
        self.pause()
        self.table.selection_remove(self.table.selection())
        self.preview(frame_only=True)
        self.note.set("位置预览。按「检查全程」计算离散采样位置的实体间隙与干涉。")

    def pause(self):
        if self.after_play:
            self.after_cancel(self.after_play)
            self.after_play=None
            self.play_button.configure(text="播放")

    def play(self):
        if self.after_play:
            self.pause()
            return
        try:
            self.spec()
        except ValueError as exc:
            self.note.set(str(exc))
            return
        start=time.monotonic()-(0 if self.ratio.get()>=1 else self.ratio.get()*4)
        self.play_button.configure(text="暂停")
        def tick():
            t=min(1.,(time.monotonic()-start)/4)
            self.ratio.set(t)
            if not self.pending or t==1:
                self.preview(frame_only=True)
            if t<1:
                self.after_play=self.after(40,tick)
            else:
                self.pause()
        tick()

    def received(self,event):
        if event.get("ready"):
            self.window=int(event["window"])
            self.resize()
            self.preview(True)
        elif "picked" in event and event["picked"] is not None:
            i=int(event["picked"])
            if event.get("add"):
                if self.names.selection_includes(i):
                    self.names.selection_clear(i)
                else:
                    self.names.selection_set(i)
            else:
                self.names.selection_clear(0,"end")
                self.names.selection_set(i)
            self.names.see(i)
            self.change_selection()
        elif event.get("updated"):
            self.version+=1
        elif event.get("error"):
            self.fail(event["error"])
        elif event.get("key")=="Escape":
            self.close()

    def fail(self,message):
        self.pause()
        self.stop()
        self.note.set(message)

    def fail_job(self,message):
        self.note.set(message)
        self.controls()

    def cancel(self):
        if self.job.proc:
            self.job.stop()
            self.output=None
            self.fail_job("已取消计算。")

    def run(self,target=None):
        if self.job.proc:
            return
        self.pause()
        try:
            spec=self.spec()
            step=checked(self.stamp)
            command=[TOOL,"motion",step]
            self.output=None
            if target:
                spec["fraction"]=self.ratio.get()
                name=self.root/("position-"+str(time.monotonic_ns())+".step")
                self.output=name,Path(target)
                command.append(name)
            self.job.run(command,spec,timeout=80)
            self.controls()
            self.note.set("正在导出当前姿态…" if target else "正在逐个采样位置检查实体。可点「取消计算」。")
        except (ValueError,OSError) as exc:
            self.fail_job(str(exc))

    def done(self,text):
        checked(self.stamp)
        response=json.loads(text)
        if self.output:
            self.controls()
            source,target=self.output
            self.output=None
            try:
                copy_result(source,target)
                self.note.set(f"已保存行程 {response['fraction']*100:.2f}% 的完整 STEP，原文件保持不变。")
            finally:
                source.unlink(missing_ok=True)
            return
        self.rows=response["frames"]
        self.table.delete(*self.table.get_children())
        for i,row in enumerate(self.rows):
            label=result_label(row)
            distance=row.get("distance","—")
            tags=("hit",) if row.get("overlap",0) or row["failed"] else ("near",) if row["hits"] else ()
            self.table.insert("","end",iid=str(i),tags=tags,values=(f"{row['fraction']*100:.1f}%",
                           label," / ".join(map(str,row.get("pair",[]))),distance))
        hits=sum(1 for r in self.rows if r.get("overlap",0)>0)
        near=sum(1 for r in self.rows if r["hits"])
        failed=sum(r["failed"] for r in self.rows)
        self.note.set(f"采样 {len(self.rows)} 处，{near} 处进入阈值，含 {hits} 处干涉。{failed} 对未完成。点一行复查对应姿态。")
        self.controls()

    def select_result(self,event=None):
        sel=self.table.selection()
        if not sel or not self.rows:
            return
        self.pause()
        row=self.rows[int(sel[0])]
        self.ratio.set(row["fraction"])
        self.preview(True,row.get("pair"))
        if row["hits"]:
            msg=f"进入阈值 {row['hits']} 对。重点对 {row['pair'][0]} / {row['pair'][1]}，间隙 {row['distance']:g} mm，干涉 {row['overlap']:g} mm³。"
        else:
            msg="已算出的各对间隙均大于指定阈值。"
        self.note.set(msg+f"    未完成 {row['failed']} 对。")

    def ask(self):
        from model_questions import Questions
        if not self.rows or self.job.proc:
            return
        self.pause()
        confirmed=self.rows
        def fresh():
            return self.rows is confirmed and bool(self.rows) and checked(self.stamp)
        try:
            if not fresh():
                return
            spec=self.spec()
        except (ValueError,OSError) as exc:
            self.note.set(str(exc))
            return
        def vector(v):
            return "，".join(f"{x:g}" for x in v)
        near=[r for r in self.rows if r["hits"]]
        hits=[r for r in self.rows if r.get("overlap",0)>0]
        failed=sum(r["failed"] for r in self.rows)
        records=[f"刚体运动。平移 XYZ ({vector(spec['offset'])}) mm。"
                 f"绕 {self.axis.get()} 方向转动 {spec['angle']:g}°，轴上一点 ({vector(spec['pivot'])}) mm。"
                 f"间隙阈值 {spec['gap']:g} mm。只检查离散采样点。",
                 f"采样 {len(self.rows)} 处，{len(near)} 处进入阈值，其中 {len(hits)} 处干涉。"
                 f"未完成 {failed} 对检查。不代表采样点之间也已检查。"]
        def describe(row):
            if row["hits"]:
                relation=f"进入阈值 {row['hits']} 对，重点实体编号 {row['pair'][0]} 和 {row['pair'][1]}，"+\
                         f"间隙 {row['distance']:g} mm，重叠体积 {row['overlap']:g} mm³"
            else:
                relation="已完成检查的各对间隙均大于阈值"
            return f"行程 {row['fraction']*100:.3g}%，{relation}。未完成 {row['failed']} 对。"
        sel=self.table.selection()
        if sel:
            records.append("所选位置。"+describe(self.rows[int(sel[0])]))
        if near:
            records.append("首个进入阈值的采样点。"+describe(near[0]))
        if hits:
            records.append("首个干涉采样点。"+describe(hits[0]))
            records.append("最大干涉采样点。"+describe(max(hits,key=lambda r:r["overlap"])))
        return Questions(self,"运动检查",records,fresh,"哪些采样点需要优先核对？请区分接触、干涉和未完成的检查。")

    def export(self):
        if not self.rows:
            return
        try:
            checked(self.stamp)
            spec=self.spec()
            rows=[["行程 %","状态","进入阈值对数","重点运动件","重点固定件","该对间隙 mm","该对干涉 mm³","未完成对数",
                   "阈值 mm","运动件编号","轴","轴心 mm","总转角 °","总平移 mm"]]
            for r in self.rows:
                rows.append([round(r["fraction"]*100,5),result_label(r),r["hits"],*r.get("pair",["",""]),
                             r.get("distance",""),r.get("overlap",""),r["failed"],spec["gap"],
                             " ".join(map(str,spec["moving"])),self.axis.get(),str(spec["pivot"]),spec["angle"],str(spec["offset"])])
            if write_table(self,"运动检查",rows):
                self.note.set("已保存各采样位置的检查结果。")
        except (ValueError,OSError) as exc:
            self.note.set(str(exc))

    def pose(self):
        target=filedialog.asksaveasfilename(parent=self,title="导出当前姿态",initialfile="当前位置.step",
            defaultextension=".step",filetypes=[("STEP 模型","*.step")])
        if target:
            self.run(target)

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.parent.study=None
        if self.drag_timer:
            self.after_cancel(self.drag_timer)
        self.pause()
        self.job.stop()
        self.stop()
        self.destroy()
