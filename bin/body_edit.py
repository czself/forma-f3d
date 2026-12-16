"""Edit a single solid, check the reconstructed assembly and publish only a new STEP."""
from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from geometry_job import Job
from layout_model import export,copy_source
from mesh_channel import MeshChannel
from pair_data import checked,source_record
from properties_panel import center_window
from step_features import StepFeatures,describe

BIN=Path(__file__).resolve().parent
TOOL=BIN/"step-tool"
STEP=[("STEP 实体","*.step *.stp *.STEP *.STP")]
INK="#163958"
BLUE="#1262cb"
MUTED="#506b86"
ALIGN={"原坐标":None,"中心":"center","最小边":"min","最大边":"max"}


def changes(ops):
    if not isinstance(ops,list) or not 1<=len(ops)<=64:
        raise ValueError("需要 1 到 64 个特征。")
    active=[]
    for op in ops:
        if not isinstance(op,dict) or type(op.get("suppressed",False)) is not bool:
            raise ValueError("无效的特征。")
        if not op.get("suppressed"):
            describe(op)
            active.append({k:v for k,v in op.items() if k!="suppressed"})
    if not active:
        raise ValueError("请至少启用一个特征。")
    return active


def placement(values,mode,selected,replacement=None):
    if len(values)!=3 or mode not in ("move","replace"):
        raise ValueError("位置或操作有误。")
    spec=dict(mode=mode,id=selected,offset=[],rotation=[],align=[])
    for row in values:
        if len(row)!=3 or row[0] not in ALIGN:
            raise ValueError("请检查对齐方式。")
        side=ALIGN[row[0]]
        spec["align"].append(dict(index=1,own=side,other=side) if side else None)
        for field,value in zip(("offset","rotation"),row[1:]):
            try:
                num=float(value)
            except (TypeError,ValueError):
                raise ValueError("偏移和旋转请填写数字。") from None
            if not math.isfinite(num) or abs(num)>1.e6:
                raise ValueError("偏移或旋转超出范围。")
            spec[field].append(num)
    if mode=="replace":
        if not replacement:
            raise ValueError("请先选择替换文件。")
        spec["part"]=str(replacement)
    elif not any(spec["rotation"]+spec["offset"]):
        raise ValueError("要移动当前实体，请填写偏移或旋转。")
    return spec


def summary(report):
    lines=[f"已回读 {report['bodies']} 个实体，另 {report['neighbors']} 个的位置和体积通过核对。"]
    if report["overlaps"]:
        lines.append("与所选件重叠    "+"，".join(
            f"#{item['id']}  {item['volume']:.4g} mm³" for item in report["overlaps"][:4]))
        if len(report["overlaps"])>4:
            lines.append("共 "+str(len(report["overlaps"]))+" 处重叠。")
    elif not report["uncertain"]:
        lines.append("所选实体和其他实体未检出体积重叠。")
    if report["uncertain"]:
        lines.append(f"有 {report['uncertain']} 对未能确认，请单独核对。")
    return "    ".join(lines)


def sizes(body):
    return " × ".join(f"{v:.6g}" for v in body["size"])+" mm"


class LocalView(MeshChannel,tk.Frame):
    """The preview uses the same numbered solids as the table, with one highlighted."""
    def __init__(self,owner,source,folder,manifest):
        super().__init__(owner.display,bg="#e7edf5")
        self.owner=owner
        self.app=owner.app
        self.init_channel()
        self.canvas=self
        self.root=folder
        # A preview folder belongs to one immutable geometry. Reuse its tessellation on toggles.
        cached=folder/"pick.glb"
        self.path=cached if cached.is_file() else source
        self.ids=list(range(len(manifest)))
        self.target=owner.id-1
        self.message=tk.Label(self,bg="#e7edf5",fg=INK,text="正在准备实体预览…")
        self.message.place(relx=.5,rely=.5,anchor="center")
        (folder/"bodies.json").write_text(json.dumps(manifest,allow_nan=False))
        self.pack(fill="both",expand=True)
        self.bind("<Configure>",self.resize)
        self.update_idletasks()
        self.launch("step_pick_worker.py")

    def received(self,data):
        if data.get("ready"):
            self.window=int(data["window"])
            self.message.place_forget()
            self.resize()
            self.show(True)
        elif "error" in data:
            self.fail(data["error"])
        elif "updated" in data:
            self.version+=1

    def show(self,fit=False):
        ids=[self.target] if self.owner.solo.get() else self.ids
        self.send("state",ids,[self.target],0.,self.owner.fade.get(),False,fit)

    def fail(self,message):
        self.stop()
        self.message.configure(text="未能显示预览，请重新核对文件。\n可以调整方案后重试。",wraplength=370)
        self.message.place(relx=.5,rely=.5,anchor="center")

    def close(self):
        self.closed=True
        self.stop()
        self.destroy()


class BodyEdit(tk.Toplevel):
    def __init__(self,panel,i,selected):
        self.panel=panel
        self.app=app=panel.app
        self.id=i
        self.selected=selected
        self.step=panel.step
        checked(panel.stamp)
        super().__init__(app)
        self.transient(app)
        self.title(f"修改并放回    ·    实体 {i}")
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.cancel() if self.busy else self.close())
        self.bind("<Control-s>",lambda _:self.save())
        center_window(self,app,1110,712)
        self.minsize(min(app.winfo_screenwidth()-42,890),min(app.winfo_screenheight()-92,586))
        self.folder=Path(tempfile.mkdtemp(prefix="modify-",dir=panel.root))
        self.original=self.folder/"initial"
        self.original.mkdir()
        self.folder_new=self.model=self.report=self.job=None
        self.pending=self.view=self.editor=None
        self.busy=self.disposed=self.saved=False
        self.operations=[]
        self.source=None
        self.expected=None
        self.status=tk.StringVar(value="蓝色高亮为所选实体。所有修改从原件重新计算，另存前请核对。")
        self.before=panel.bodies[i]
        self.head=tk.StringVar(value="原装配")
        self.delta=tk.StringVar(value="原件    "+sizes(self.before))
        self.plan=tk.StringVar(value="未添加特征")
        self.solo=tk.BooleanVar()
        self.fade=tk.BooleanVar()
        self.show_old=tk.BooleanVar(value=True)
        self.controls=[]
        self._build()
        self.state_changed()
        self.grab_set()
        self.show()

    def button(self,parent,text,call,primary=False):
        b=ttk.Button(parent,text=text,command=call,width=-4,style="Primary.TButton" if primary else "TButton")
        self.controls.append(b)
        return b

    def _build(self):
        frame=ttk.Frame(self,padding=(14,12))
        frame.pack(fill="both",expand=True)
        title=ttk.Frame(frame)
        title.pack(fill="x",pady=(0,9))
        ttk.Label(title,text=f"修改并放回    /    实体 {self.id}",style="Heading.TLabel").pack(side="left")
        ttk.Label(title,text=f"    共 {len(self.panel.bodies)} 个实体",foreground=MUTED).pack(side="left")
        self.closebtn=ttk.Button(title,text="返回",width=-4,command=self.close)
        self.closebtn.pack(side="right")
        self.savebtn=self.button(title,"另存整份 STEP",self.save,True)
        self.savebtn.pack(side="right",padx=(8,7))
        self.solo_save=self.button(title,"另存单件",self.save_one)
        self.solo_save.pack(side="right")
        foot=ttk.Frame(frame)
        foot.pack(side="bottom",fill="x",pady=(9,0))
        self.message=tk.Label(foot,textvariable=self.status,bg="#eaf3ff",fg="#124684",width=1,height=2,
                              anchor="w",padx=10,pady=4,justify="left")
        self.message.pack(side="left",fill="x",expand=True)
        self.message.bind("<Configure>",lambda e:self.message.configure(wraplength=max(100,e.width-25)))
        self.stopbtn=ttk.Button(foot,text="取消任务",command=self.cancel,width=-5)
        self.stopbtn.pack(side="right",padx=(9,0))
        left=ttk.Frame(frame,width=round(337*self.app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,12))
        left.pack_propagate(False)
        card=tk.Frame(left,bg="#eef5ff",padx=12,pady=9)
        card.pack(fill="x",pady=(0,9))
        tk.Label(card,text="所选实体的外包尺寸",fg=MUTED,bg=card["bg"],font=("Sans",9)).pack(anchor="w")
        tk.Label(card,textvariable=self.delta,fg=INK,bg=card["bg"],font=("Sans",10,"bold"),justify="left",
                 anchor="w",height=2).pack(fill="x")
        self.tabs=ttk.Notebook(left)
        self.tabs.pack(fill="both",expand=True)
        edit=ttk.Frame(self.tabs,padding=(10,10))
        move=ttk.Frame(self.tabs,padding=(10,10))
        self.tabs.add(edit,text="修改特征")
        self.tabs.add(move,text="移动或替换")
        self.tabs.bind("<<NotebookTabChanged>>",self.recheck)
        self._editing(edit)
        self._placement(move)
        right=ttk.Frame(frame)
        right.pack(side="left",fill="both",expand=True)
        label=ttk.Frame(right)
        label.pack(fill="x",pady=(0,7))
        ttk.Label(label,textvariable=self.head,foreground=INK,font=("Sans",11,"bold")).pack(side="left")
        self.beforebtn=ttk.Checkbutton(label,text="看原装配",variable=self.show_old,command=self.show)
        self.beforebtn.pack(side="right")
        ttk.Checkbutton(label,text="只看所选",variable=self.solo,command=lambda:self.view.show(True)).pack(side="right",padx=10)
        ttk.Checkbutton(label,text="淡化其他",variable=self.fade,command=lambda:self.view.show()).pack(side="right")
        controls=ttk.Frame(right)
        controls.pack(side="bottom",fill="x",pady=(7,0))
        for label,key in [("轴测","iso"),("正视","front"),("俯视","top"),("右视","right")]:
            ttk.Button(controls,text=label,width=-4,command=lambda k=key:self.view.send("view",k)).pack(side="left",padx=(0,4))
        ttk.Button(controls,text="定位所选",width=-6,command=lambda:self.view.send("fit")).pack(side="left")
        ttk.Label(controls,text="左键旋转    滚轮缩放",foreground=MUTED,anchor="e").pack(side="right")
        self.display=tk.Frame(right,bg="#e7edf5")
        self.display.pack(fill="both",expand=True)

    def _editing(self,box):
        self.featurebtn=self.button(box,"手动编辑特征…",self.manual)
        self.featurebtn.pack(fill="x")
        ttk.Label(box,textvariable=self.plan,foreground=MUTED,width=1,anchor="w").pack(fill="x",pady=(4,9))
        ttk.Separator(box).pack(fill="x",pady=4)
        ttk.Label(box,text="让 AI 修改所选实体",font=("Sans",10,"bold"),foreground=INK).pack(anchor="w",pady=(4,0))
        ttk.Label(box,text=self.app.model_settings.label(),foreground=BLUE).pack(anchor="w",pady=(2,4))
        self.askbtn=self.button(box,"发送并生成预览",self.ask,True)
        self.askbtn.pack(side="bottom",fill="x")
        self.prompt=tk.Text(box,height=2,width=18,bg="#f7faff",fg=INK,wrap="char",font=("Sans",10),
                            padx=7,pady=6,relief="solid",borderwidth=1)
        self.prompt.pack(fill="both",expand=True,pady=(0,6))
        if self.panel.selection_note:
            self.prompt.insert("1.0",self.panel.selection_note)
        self.prompt.bind("<Control-Return>",lambda _:self.ask())
        ttk.Label(box,text="请写清位置、方向、尺寸。只发送这里的文字和所选实体的几何摘要。每次从原件开始。",justify="left",
                  wraplength=round(290*self.app.scale_ui),foreground=MUTED).pack(anchor="w",pady=(0,6))

    def _placement(self,box):
        self.name=tk.StringVar(value="当前实体")
        bottom=ttk.Frame(box)
        bottom.pack(side="bottom",fill="x",pady=(4,0))
        self.apply=self.button(bottom,"放回装配预览",self.position,True)
        self.apply.pack(side="right",fill="x",expand=True)
        self.resetbtn=self.button(bottom,"重置位置",self.reset)
        self.resetbtn.pack(side="left",padx=(0,5))
        self.choosebtn=self.button(box,"选择替换用的 STEP…",self.choose)
        self.choosebtn.pack(fill="x")
        row=ttk.Frame(box)
        row.pack(fill="x",pady=(5,7))
        ttk.Label(row,textvariable=self.name,width=1,anchor="w",foreground=BLUE).pack(side="left",expand=True,fill="x")
        self.clearbtn=self.button(row,"用原件",lambda:self.use(None))
        self.clearbtn.pack(side="right")
        grid=ttk.Frame(box)
        grid.pack(fill="x",pady=(0,3))
        grid.columnconfigure((2,3),weight=1)
        self.vars=[]
        self.inputs=[]
        for j,txt in enumerate(["轴","对齐","偏移 mm","旋转 °"]):
            ttk.Label(grid,text=txt,foreground=MUTED).grid(row=0,column=j,padx=3,sticky="w")
        for i,axis in enumerate("XYZ",1):
            ttk.Label(grid,text=axis).grid(row=i,column=0,padx=2)
            row=[]
            for j,default in enumerate(["原坐标","0","0"],1):
                var=tk.StringVar(value=default)
                if j==1:
                    widget=ttk.Combobox(grid,textvariable=var,values=list(ALIGN),state="readonly",width=6)
                else:
                    widget=ttk.Entry(grid,textvariable=var,width=6)
                widget.grid(row=i,column=j,sticky="ew",padx=3,pady=4)
                row.append(var)
                self.inputs.append((widget,"readonly" if j==1 else "normal"))
                var.trace_add("write",self.recheck)
            self.vars.append(row)
        ttk.Label(box,text="绕外包框中心按 X、Y、Z 顺序旋转，再与原件对齐，最后偏移。坐标沿用原装配。",foreground=MUTED,
                  wraplength=round(290*self.app.scale_ui),justify="left").pack(anchor="w",pady=6)

    def choose(self):
        path=filedialog.askopenfilename(parent=self,title="选择一个单实体 STEP",filetypes=STEP)
        if path:
            self.use(Path(path))

    def use(self,source):
        if self.busy:
            return
        try:
            if source:
                if source.suffix.lower() not in (".step",".stp") or source.samefile(self.step):
                    raise ValueError("请另选一个 STEP 或 STP 文件。")
                record=source_record(source)
            else:
                record=None
        except (ValueError,OSError) as exc:
            self.status.set(str(exc))
            return
        self.source=record
        self.name.set(source.name if source else "当前实体")
        self.reset()
        self.status.set("已选替换文件。默认按外包框中心对齐，请核对轴向后再预览。" if source else "现在可以移动或旋转原实体。")
        self.recheck()

    def reset(self):
        for side,offset,rotation in self.vars:
            side.set("中心" if self.source else "原坐标")
            offset.set("0")
            rotation.set("0")

    def position_values(self):
        return [[v.get().strip() for v in line] for line in self.vars]

    def fingerprint(self):
        return (self.source,self.position_values()) if self.tabs.index("current") else "features"

    def recheck(self,*_):
        if not hasattr(self,"beforebtn") or self.disposed:
            return
        if self.model and self.expected!=self.fingerprint():
            self.status.set("画面保留上次结果。请按当前设置重新预览，再另存。")
        self.state_changed()

    def state_changed(self):
        def enable(widget,flag,style="normal"):
            widget.configure(state=style if flag else "disabled")
        for b in self.controls:
            enable(b,not self.busy)
        for field,normal in self.inputs:
            enable(field,not self.busy,normal)
        for i in range(2):
            self.tabs.tab(i,state="disabled" if self.busy and self.tabs.index("current")!=i else "normal")
        enable(self.prompt,not self.busy)
        enable(self.stopbtn,self.busy)
        enable(self.clearbtn,not self.busy and bool(self.source))
        enable(self.beforebtn,self.model and not self.busy)
        ready=self.model and not self.busy and not self.show_old.get() and self.expected==self.fingerprint()
        enable(self.savebtn,ready)
        enable(self.solo_save,ready)

    def show(self):
        old=self.show_old.get() or not self.model
        if old:
            try:
                checked(self.panel.stamp)
            except (OSError,ValueError):
                self.show_old.set(self.model is None)
                self.status.set("原文件已变动，本次保持当前预览。请重新打开原装配。")
                return
        if self.view:
            self.view.close()
            self.view=None
        if old:
            manifest=[{"min":x["min"],"max":x["max"]} for x in self.panel.bodies.values()]
            source=self.step
            folder=self.original
        else:
            manifest=self.report["manifest"]
            source=self.model
            folder=self.folder_new
        self.head.set("原装配" if old else "修改后  ·  预览")
        self.state_changed()
        self.view=LocalView(self,source,folder,manifest)

    def manual(self):
        if self.busy or self.disposed:
            return
        self.editor=StepFeatures(self.app,self.selected,self.operations,self.before,parent=self,on_rebuild=self.rebuild)
        def finished(e):
            if e.widget is self.editor and not self.disposed:
                self.grab_set()
        self.editor.bind("<Destroy>",finished,add="+")

    def start_job(self,args,data,status,done,*,env=None,online=False):
        self.busy=True
        self.state_changed()
        self.status.set(status)
        self.message.configure(bg="#eaf3ff",fg="#124684")
        def receive(text):
            self.job=None
            self.busy=False
            try:
                checked(self.panel.stamp)
                done(text)
            finally:
                self.state_changed()
        self.job=Job(self,receive,self.failure)
        try:
            self.job.run(args,data,timeout=205 if online else 110,env=env,online=online)
        except (ValueError,OSError) as exc:
            self.failure(str(exc)[:110])

    def prepare(self):
        checked(self.panel.stamp)
        self.pending=Path(tempfile.mkdtemp(prefix="preview-",dir=self.folder))
        return self.pending

    def position(self):
        if self.busy:
            return
        try:
            folder=self.prepare()
            part=None
            if self.source:
                part=copy_source(folder,checked(self.source),1)
                checked(self.source)
            data=placement(self.position_values(),"replace" if part else "move",self.id,part)
            self.rebuild(None,data)
        except (OSError,ValueError) as exc:
            self.failure(str(exc))

    def ask(self):
        if self.busy:
            return "break"
        prompt=self.prompt.get("1.0","end-1c").strip()
        if not 1<=len(prompt)<=8000:
            self.status.set("请填写修改要求，最多 8000 字。")
            self.prompt.focus_set()
            return "break"
        try:
            env=self.app.model_settings.environment()
            folder=self.prepare()
            prompt_file=folder/"request.txt"
            prompt_file.write_text(prompt,encoding="utf-8")
            if self.app.model_settings.source=="cc" and not env.get("FORMA_AI_COMMAND"):
                cmd=[sys.executable,BIN/"forma-f3d-cc-switch.py"]
            else:
                cmd=["node",BIN/"forma-f3d.mjs"]
            args=cmd+["generate","--base",self.selected,"--out-dir",folder/"ai","--prompt-file",prompt_file]
            def generated(_):
                ops=json.loads((folder/"ai"/"operations.json").read_text(encoding="utf-8"))["operations"]
                self.rebuild(ops)
            self.start_job(args,None,"正在按所选实体生成特征，完成后自动放回装配预览。",generated,env=env,online=True)
        except (OSError,ValueError) as exc:
            self.failure(str(exc))
        return "break"

    def rebuild(self,ops,data=None):
        if self.busy:
            return
        try:
            if not data:
                data=dict(mode="edit",id=self.id,operations=changes(ops))
            folder=self.pending or self.prepare()
            target=folder/"preview.step"
            args=[TOOL,"replace-body",self.step,target]
            key=self.fingerprint()
            def done(text):
                result=json.loads(text)
                if (result["bodies"]!=len(self.panel.bodies) or result["id"]!=self.id or
                        len(result["manifest"])!=result["bodies"] or result["before"]["size"]!=self.before["size"] or
                        result["before"]["volume"]!=self.before["volume"] or not target.is_file()):
                    raise ValueError("回读的实体与原装配不匹配。")
                status=summary(result)
                if ops:
                    first=describe(changes(ops)[0])
                    self.plan.set(f"已生成 {len(changes(ops))} 个特征    ·    "+str(first[0])+"    "+str(first[3]))
                    self.operations=ops
                prior=self.folder_new
                self.expected=key
                self.model=target
                self.folder_new=self.pending
                self.report=result
                self.pending=None
                self.saved=False
                self.delta.set("原件    "+sizes(self.before)+"\n新件    "+sizes(result["after"]))
                self.message.configure(bg="#fff1dc" if self.warning() else "#e2f5ef",fg="#8d410e" if self.warning() else "#115c49")
                self.status.set(status)
                self.show_old.set(False)
                self.show()
                if prior:
                    shutil.rmtree(prior,ignore_errors=True)
            self.start_job(args,data,"正在本机回读装配并检查所选实体与其余实体的重叠…",done)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            self.failure(str(exc)[:140])

    def warning(self):
        return bool(self.report and (self.report["overlaps"] or self.report["uncertain"]))

    def failure(self,text):
        self.busy=False
        self.job=None
        if self.pending:
            shutil.rmtree(self.pending,ignore_errors=True)
            self.pending=None
        self.message.configure(bg="#fff1dc",fg="#8d410e")
        self.status.set(text+"    "+("已保留上次预览。" if self.model else "原文件未改动。"))
        self.state_changed()

    def cancel(self):
        if self.job:
            self.job.stop()
            self.failure("已取消。")

    def save(self,one=False):
        if self.busy or not self.model or self.show_old.get() or self.expected!=self.fingerprint():
            self.status.set("请先预览当前修改。")
            return
        if not one and self.warning() and not messagebox.askyesno("请核对装配",summary(self.report)+"\n仍然另存这份预览吗？",
                                               default="no",parent=self):
            return
        label=f"实体-{self.id}" if one else "装配"
        path=filedialog.asksaveasfilename(parent=self,title="另存 "+label+"，请使用新文件名",initialfile=label+"-修改.step",
                                        defaultextension=".step",filetypes=STEP,confirmoverwrite=False)
        if not path:
            return
        try:
            target=Path(path).absolute()
            if target.exists() or target.is_symlink():
                raise ValueError("文件已存在，请换个名字。")
            if one:
                temp=self.folder_new/"individual.step"
                self.start_job([TOOL,"select",self.model,temp],dict(ids=[self.id],explode=0),
                               "正在按装配中的实际位置提取单件…",lambda _:self.publish(temp,target,True))
            else:
                self.publish(self.model,target,False)
        except (ValueError,OSError) as exc:
            self.status.set(str(exc))

    def save_one(self):
        self.save(True)

    def publish(self,source,target,one):
        path=export(source,target)
        self.saved|=not one
        self.app.browser.remember(path)
        self.app.ui.add_batch([path])
        self.app.ui.layout_tabs()
        self.message.configure(bg="#e2f5ef",fg="#115c49")
        self.status.set("已另存 "+path.name+"。回到主窗口可通过标签打开。原装配未改动。")

    def close(self,force=False):
        if self.disposed:
            return
        if not force and self.busy:
            if not messagebox.askyesno("有任务正在运行","要停止并返回吗？",parent=self,default="no"):
                return
        if not force and self.model and not self.saved:
            if not messagebox.askyesno("装配预览尚未另存","返回将丢弃本次预览。仍要返回原图吗？",parent=self,default="no"):
                return
        self.disposed=True
        if self.job:
            self.job.stop()
        if self.view:
            self.view.close()
        self.panel.body_edit=None
        self.destroy()
        shutil.rmtree(self.folder,ignore_errors=True)

