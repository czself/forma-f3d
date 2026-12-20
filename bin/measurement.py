"""STEP 测量工具栏和读数。子窗口和 STEP 查询进程随工作区一起释放。"""

import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from PIL import Image

from dim_draw import save_png, segments
from dim_panel import Measuring, Panel
from dimensions import KINDS

from step_features import SIDES, StepFeatures
from feature_tools import seed_feature

BIN=Path(__file__).resolve().parent
MODE={"自动吸附":"smart","只选圆心":"center","只选顶点":"vertex","选曲面 / 平面":"surface"}


def coordinates(pt):
    return "    ".join(f"{k} {v:.6g}" for k,v in zip("XYZ",pt))


def describe(item):
    if not item:
        return "等待选取"
    label=SIDES.get(item.get("face"),KINDS[item["kind"]])
    if "diameter" in item:
        label+=f"   Ø {item['diameter']:g} mm"
    if "area" in item:
        label+=f"   面积 {item['area']:.6g} mm²"
    return label+"\n"+coordinates(item["point"])


def measurement_label(values):
    if not values:
        return "再选一点即可测距"
    label=f"两点距离    {values['distance']:.6g} mm"
    if "pitch" in values and values["axial"]>1e-5:
        label+=f"\n平行轴中心距    {values['pitch']:.6g} mm"
    if "separation" in values:
        label+=f"\n平行面间距    {values['separation']:.6g} mm"
    elif "angle" in values:
        label+=f"\n平面夹角    {values['angle']:.5g}°"
    return label+"\n"+coordinates(values["delta"]).replace("X","ΔX").replace("Y","ΔY").replace("Z","ΔZ")


class Measurement(Measuring,tk.Frame):
    def __init__(self,app,path,step):
        super().__init__(app.stage,bg="#e7edf5")
        self.app,self.path,self.step=app,path,step
        self.scratch=tempfile.TemporaryDirectory(prefix="forma-probe-")
        self.proc=None
        self.connect(self.step)
        self.capture_id=self.target=self.timer=None
        self.pending=bytearray()
        self.sender=None
        self.poll_id=self.resize_id=None
        self.buffer=b""
        self.shape={}
        self.points=[]
        self.summary={}
        self.window=None
        self.mode=tk.StringVar(value="自动吸附")
        self.first=tk.StringVar(value="请在模型上点选")
        self.second=tk.StringVar(value="等待选取")
        self.result=tk.StringVar(value="选择两个点可测距")
        self.notice=tk.Label(self,bg="#e7edf5",fg="#526783",text="正在准备测量视图…",font=("Sans",13))
        self.notice.place(relx=.5,rely=.5,anchor="center")
        self.bind("<Configure>",self.resize)
        self.side=ttk.Frame(app.side,padding=(13,12))
        panel=self.side
        ttk.Label(panel,text="三维测量   /   mm",style="Heading.TLabel").pack(anchor="w",pady=(0,5))
        combo=ttk.Combobox(panel,state="readonly",values=tuple(MODE),textvariable=self.mode)
        combo.pack(fill="x")
        combo.bind("<<ComboboxSelected>>",self.switch_mode)
        wrap=round(285*app.scale_ui)
        for code,color,var in [("A","#1257b6",self.first),("B","#c14a0a",self.second)]:
            line=ttk.Frame(panel)
            line.pack(fill="x",pady=(6,0))
            ttk.Label(line,text=code,font=("Sans",10,"bold"),foreground=color).pack(side="left",padx=(0,10))
            ttk.Label(line,textvariable=var,foreground="#334c69",wraplength=wrap-round(26*app.scale_ui)).pack(side="left")
        tk.Label(panel,textvariable=self.result,bg="#eaf3ff",fg="#114c9b",font=("Sans",10,"bold"),
                 wraplength=wrap-14,anchor="w",justify="left",padx=8,pady=7).pack(fill="x",pady=(7,5))
        row=ttk.Frame(panel)
        row.pack(fill="x")
        ttk.Button(row,text="重新选点",width=-5,command=lambda:self.change("cancel")).pack(side="left",expand=True,fill="x")
        ttk.Button(row,text="复制读数",width=-5,command=self.copy).pack(side="right",expand=True,fill="x",padx=(4,0))
        row=ttk.Frame(panel)
        row.pack(fill="x",pady=(4,8))
        self.ai=ttk.Button(row,text="带到 AI",width=-4,state="disabled",command=self.to_ai)
        self.ai.pack(side="left",fill="x",expand=True)
        self.feature=ttk.Button(row,text="在平面加特征",width=-6,state="disabled",command=self.add_feature)
        self.feature.pack(side="right",fill="x",expand=True,padx=(4,0))
        ttk.Separator(panel).pack(fill="x",pady=(0,7))
        ttk.Label(panel,text="量孔距选“只选圆心”。每两点一条。",foreground="#526783",wraplength=wrap).pack(side="bottom",fill="x",pady=(6,0))
        self.tools=Panel(panel,self)
        self.tools.pack(fill="both",expand=True)
        self.tools.refresh()

    def installation(self):
        from reference_frame import open_coordinates
        return open_coordinates(self.app,measurement=self)

    def switch_mode(self,_):
        self.send("mode",MODE[self.mode.get()])
        self.change("cancel")

    def start(self):
        app=self.app
        from mount_plate import from_measurement
        app.switch(app.mode,self,[("返回三维",self.back),("孔位做板",lambda:from_measurement(self)),("安装坐标",self.installation),
            ("俯视",lambda:self.send("view","top")),
            ("正视",lambda:self.send("view","front")),("右视",lambda:self.send("view","right")),
            ("左视",lambda:self.send("view","left")),("后视",lambda:self.send("view","back")),
            ("仰视",lambda:self.send("view","bottom")),("轴测",lambda:self.send("view","iso")),
            ("清空测量",lambda:self.change("clear")),("存标注图",self.save_png)])
        app.measurement=self
        for child in app.side.pack_slaves():
            child.pack_forget()
        app.side.configure(width=round(319*app.scale_ui))
        app.side.pack(side="left",fill="y",before=app.stage)
        self.side.pack(fill="both",expand=True)
        app.status.set("正在本机读取 STEP 实体…")
        app.update_idletasks()
        env=os.environ.copy()
        for k in ("OPENAI_API_KEY","FORMA_AI_COMMAND"):
            env.pop(k,None)
        try:
            self.proc=subprocess.Popen(["/usr/bin/python3","-u",BIN/"probe_view.py",str(self.winfo_id()),
                       str(self.winfo_width()),str(self.winfo_height()),str(app.scale_ui),self.step,
                       Path(self.scratch.name)/"shape.stl"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL,env=env,start_new_session=True)
            os.set_blocking(self.proc.stdout.fileno(),False)
            os.set_blocking(self.proc.stdin.fileno(),False)
        except OSError:
            self.fail("无法启动测量视图，请检查系统 Python、VTK 和 STEP 工具。")
            return
        self.deadline=time.monotonic()+80
        self.poll_id=self.after(65,self.poll)

    def resize(self,event):
        if self.resize_id:
            self.after_cancel(self.resize_id)
        self.resize_id=self.after(85,self.flush_size)

    def flush_size(self):
        self.resize_id=None
        if self.window:
            self.send("size",max(50,self.winfo_width()),max(50,self.winfo_height()))

    def send(self,*args):
        if self.proc and self.proc.poll() is None:
            self.pending.extend(json.dumps(args,allow_nan=False,separators=(",",":")).encode()+b"\n")
            if len(self.pending)>1024*1024:
                self.fail("测量窗口没有响应，请返回后重试。")
            elif self.sender is None:
                self.flush_commands()

    def flush_commands(self):
        self.sender=None
        try:
            while self.pending:
                n=os.write(self.proc.stdin.fileno(),self.pending)
                del self.pending[:n]
        except BlockingIOError:
            self.sender=self.after(30,self.flush_commands)
        except OSError:
            self.fail("测量已中断，点“返回三维”重新打开。")

    def poll(self):
        self.poll_id=None
        try:
            packet=os.read(self.proc.stdout.fileno(),65536)
        except BlockingIOError:
            packet=None
        if packet:
            self.buffer+=packet
            while b"\n" in self.buffer:
                line,self.buffer=self.buffer.split(b"\n",1)
                try:
                    value=json.loads(line)
                    if "error" in value:
                        self.fail(value["error"])
                        return
                    self.received(value)
                except (KeyError,ValueError,TypeError):
                    self.fail("无法识别测量读数。")
                    return
        if not self.proc:
            return
        if not self.window and time.monotonic()>self.deadline:
            self.fail("准备超时，请先分离所需的部件。")
            return
        if self.proc.poll() is not None:
            self.fail("测量视图已退出，请确认已安装系统组件 python3-vtk9。")
            return
        self.poll_id=self.after(65,self.poll)

    def received(self,data):
        if data.get("ready"):
            self.window=data["window"]
            self.shape=data.get("shape",{})
            self.notice.place_forget()
            self.update_reading()
            self.app.status.set(self.start_note or "点两个位置测距。量孔距选“只选圆心”，量间距点两个平行面。")
            self.resize(None)
        elif "hint" in data:
            self.app.status.set(data["hint"])
        elif "point" in data:
            try:
                self.current()
                self.history.pick(data["point"])
            except (ValueError,OSError) as exc:
                self.app.status.set(str(exc)[:135])
                return
            self.update_reading()
        elif "change" in data:
            self.change(data["change"])
        elif "capture" in data:
            self.captured(data)
        elif "screenshot" in data:
            self.app.after_idle(lambda:self.save_png() if self.window else None)

    def update_reading(self):
        self.points=self.history.points
        self.summary=self.history.result(self.points) if len(self.points)==2 else {}
        self.first.set(describe(self.points[0]) if self.points else "请在模型上点选")
        self.second.set(describe(self.points[1]) if len(self.points)==2 else "等待选取")
        self.result.set(measurement_label(self.summary) if self.points else "选择两个点可测距")
        self.ai.state(["!disabled" if self.points else "disabled"])
        valid=self.shape.get("valid") and self.shape["bodies"]==1 and self.points and self.points[-1].get("face") in SIDES
        self.feature.state(["!disabled" if valid else "disabled"])
        self.app.status.set(self.result.get().replace("\n","    ") if not valid or self.summary else
                            "已选中平面。可以点“在平面加特征”，或再选一点测距。")
        self.tools.refresh()
        self.send("marks",segments(self.history))

    def save_png(self):
        if self.capture_id or not self.window or not self.winfo_exists():
            return
        target=self.destination(".png")
        if not target or not self.window:
            return
        self.target=target
        self.capture_id=str(time.monotonic_ns())
        self.timer=self.after(30000,lambda:self.captured(dict(capture=self.capture_id,failure="取图超时。")))
        self.send("capture",self.capture_id)
        self.app.status.set("正在渲染当前角度的标注图…")

    def captured(self,data):
        if not self.capture_id or data["capture"]!=self.capture_id:
            return
        src=Path(self.scratch.name)/(self.capture_id+".png")
        self.after_cancel(self.timer)
        self.timer=self.capture_id=None
        try:
            if "failure" in data:
                raise ValueError(data["failure"])
            self.current()
            with Image.open(src,formats=("PNG",)) as im:
                save_png(self.target,im,data["lines"],data["scale"])
            self.app.status.set("已另存当前视角的标注图    "+self.target)
        except (ValueError,OSError,MemoryError) as exc:
            self.app.status.set("保存标注图失败。"+str(exc)[:135])
        finally:
            src.unlink(missing_ok=True)

    def add_feature(self):
        app=self.app
        if not self.points or app.task or not self.shape.get("valid") or self.shape["bodies"]!=1 or not self.fresh():
            return
        try:
            seed=seed_feature(self.points[-1])
        except ValueError as exc:
            app.status.set(str(exc))
            return
        if not app.can_replace():
            return
        if app.mode=="ai" and app.result and self.step==app.result/"model.step" and app.ai_record:
            if {"source.step","operations.json"}<=set(app.ai_record["outputs"]):
                dialog=app.step_actions()
                if dialog:
                    dialog.after_idle(lambda:dialog.edit(new=True,seed=seed))
                return
        return StepFeatures(app,self.step,[],self.shape,seed=seed)

    def copy(self):
        if self.points and self.fresh():
            self.app.clipboard_clear()
            self.app.clipboard_append(self.text())
            self.app.status.set("已复制测量读数。")

    def text(self):
        lines=["选中位置（原件坐标，单位 mm）"]
        for i,point in enumerate(self.points):
            info=describe(point).replace("\n","    ")
            if "face" in point:
                info+=f"    外法向 {point['face']}"
            elif isinstance(point.get("axis"),str):
                info+="    轴向 "+point["axis"]
            lines.append("AB"[i]+"    "+info)
        if self.summary:
            lines.append(measurement_label(self.summary))
        return "\n".join(lines)

    def to_ai(self):
        if not self.points or self.app.task or not self.fresh():
            return
        text=self.text()
        if self.app.mode=="ai" and self.app.result and self.app.result/"model.step"==self.step:
            self.back()
            self.app.ai.use_base.set(True)
            self.app.ai.show_compose()
            self.app.prompt.insert("1.0",text+"\n")
            self.app.prompt.mark_set("insert","end-1c")
            self.app.status.set("已带入测量位置，请补充修改要求后生成。")
        else:
            self.app.inspect_source(self.step,"edit",selection=text)

    def fail(self,message):
        self.stop()
        self.app.status.set(message)
        self.notice.config(text=message,wraplength=round(480*self.app.scale_ui))
        self.notice.place(relx=.5,rely=.5,anchor="center")

    def back(self):
        self.app.show_model(self.path,self.app.mode)

    def stop(self):
        for tag in (self.poll_id,self.resize_id,self.timer,self.sender):
            if tag:
                self.after_cancel(tag)
        self.poll_id=self.resize_id=self.timer=self.sender=self.capture_id=None
        if self.proc is not None:
            if self.proc.poll() is None:
                try:
                    os.write(self.proc.stdin.fileno(),b'["quit"]\n')
                    self.proc.wait(timeout=.45)
                except (subprocess.TimeoutExpired,OSError):
                    pass
            try:
                os.killpg(self.proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.proc.wait()
            self.proc.stdout.close()
            self.proc.stdin.close()
            self.proc=None
        self.window=None
        self.scratch.cleanup()

    def dispose(self):
        self.stop()
        self.app.measurement=None
        self.side.destroy()
        self.destroy()
