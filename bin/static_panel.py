"""单实体静力分析。原件只读，网格、载荷和结果属于当前窗口。"""
import json
import math
import shutil
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import filedialog,ttk

from geometry_job import Job
from mesh_channel import MeshChannel
from pair_data import source_record,checked
from properties_panel import center_window
from sheet_metal import copy_result

SOLVER=Path(__file__).with_name("static_solver.py")
OUTPUTS={"云图 PNG":"field.png","节点数据 CSV":"nodes.csv","求解文件 INP":"result.inp","计算条件和结果":"study.json"}
MODES={"固定与受力":"faces","位移":"displacement","等效应力":"mises"}


def coord(values):
    return "，".join(f"{x:.5g}" for x in values)


class StaticStudy(MeshChannel,tk.Toplevel):
    def __init__(self,app,source,owner=None):
        self.stamp=source_record(Path(source).resolve())
        super().__init__(owner or app)
        self.app=app
        self.owner=owner
        self.transient(owner or app)
        self.title("静力分析    ·    "+source.name)
        center_window(self,app,1160,740)
        self.minsize(min(885,self.winfo_screenwidth()-42),min(592,self.winfo_screenheight()-92))
        self.init_channel()
        self.temp=tempfile.TemporaryDirectory(prefix="forma-static-")
        self.root=None
        self.next_root=None
        self.job=Job(self,self.done,self.failed)
        self.mesh=self.result=self.snapshot=None
        self.sets={"fixed":set(),"loaded":set()}
        self.faces=[]
        self.mode=tk.StringVar(value="faces")
        self.choice=tk.StringVar(value="fixed")
        self.edges=tk.BooleanVar(value=False)
        self.factor=tk.StringVar(value="1")
        self.length=tk.StringVar(value="")
        self.numbers={}
        self.note=tk.StringVar()
        self.prompt=tk.StringVar()
        self.header=tk.StringVar()
        self.message=tk.StringVar()
        self.probe=tk.StringVar()
        self.build()
        self.length.trace_add("write",self.length_changed)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.cancel() if self.job.proc else self.close())
        self.bind("<Control-Return>",lambda _:self.solve())
        self.update_idletasks()
        self.grab_set()
        self.remesh()

    def build(self):
        body=ttk.Frame(self,padding=(12,10))
        body.pack(fill="both",expand=True)
        row=ttk.Frame(body)
        row.pack(fill="x",pady=(0,8))
        ttk.Label(row,text="静力分析",style="Heading.TLabel").pack(side="left",padx=(0,12))
        self.run_button=ttk.Button(row,text="开始求解",command=self.solve,style="Primary.TButton")
        self.run_button.pack(side="left",padx=2)
        self.cancel_button=ttk.Button(row,text="取消计算",command=self.cancel)
        self.cancel_button.pack(side="left",padx=2)
        self.ask_button=ttk.Button(row,text="问 AI",command=self.ask,width=-6)
        self.ask_button.pack(side="left",padx=2)
        self.save_button=ttk.Menubutton(row,text="导出 ▾")
        self.save_button.pack(side="left",padx=2)
        menu=tk.Menu(self.save_button,tearoff=False)
        for item in OUTPUTS:
            menu.add_command(label=item,command=lambda item=item:self.export(item))
        self.save_button["menu"]=menu
        ttk.Button(row,text="关闭",width=-4,command=self.close).pack(side="right")
        ttk.Label(row,foreground="#546982",text="单一实体  ·  均匀材料  ·  小变形").pack(side="right",padx=8)
        ttk.Label(body,foreground="#133c72",textvariable=self.note,width=10).pack(side="bottom",fill="x",pady=(8,0))
        left=ttk.Frame(body,width=round(346*self.app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,12))
        left.pack_propagate(False)
        row=ttk.Frame(left)
        row.pack(fill="x")
        ttk.Label(row,text="网格尺寸 mm").pack(side="left")
        self.size_entry=ttk.Entry(row,width=7,textvariable=self.length)
        self.size_entry.pack(side="left",fill="x",expand=True,padx=6)
        self.size_entry.bind("<Return>",lambda _:self.remesh())
        self.mesh_button=ttk.Button(row,text="重新划分",width=-6,command=self.remesh)
        self.mesh_button.pack(side="right")
        ttk.Label(left,textvariable=self.header,foreground="#466582").pack(anchor="w",pady=4)
        ttk.Separator(left).pack(fill="x",pady=4)
        row=ttk.Frame(left)
        row.pack(fill="x",pady=4)
        for label,key,color in (("固定面","fixed","#2672e8"),("受力面","loaded","#ed7516")):
            tk.Frame(row,width=9,height=16,background=color).pack(side="left",padx=(1,3))
            ttk.Radiobutton(row,text=label,variable=self.choice,value=key,command=self.edit).pack(side="left",padx=(0,12))
        ttk.Button(row,text="清空",width=-4,command=self.clear).pack(side="right")
        ttk.Label(left,textvariable=self.prompt,foreground="#154676").pack(fill="x",pady=(1,4))
        holder=ttk.Frame(left)
        holder.pack(fill="both",expand=True)
        labels=["面","中心 X / Y / Z  (mm)","用途"]
        self.table=t=ttk.Treeview(holder,columns=labels,show="headings",height=4,selectmode="browse")
        scroll=ttk.Scrollbar(holder,command=t.yview)
        t.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        t.pack(side="left",fill="both",expand=True)
        for k,w in enumerate((46,184,62)):
            t.heading(labels[k],text=labels[k])
            t.column(labels[k],width=round(w*self.app.scale_ui),stretch=k==1,anchor="center")
        t.tag_configure("fixed",foreground="#1558a6",background="#e6f0ff")
        t.tag_configure("loaded",foreground="#a94905",background="#fff1e2")
        t.bind("<Double-Button-1>",lambda e:self.toggle(t.identify_row(e.y)))
        t.bind("<Return>",lambda _:self.toggle(t.focus()))
        ttk.Label(left,text="单击三维面或双击上表，可选多个面。",foreground="#536b85").pack(anchor="w",pady=(3,8))
        self.inputs=[]
        def entry(row,key,default):
            var=self.numbers[key]=tk.StringVar(value=default)
            var.trace_add("write",self.changed)
            field=ttk.Entry(row,width=6,textvariable=var)
            field.pack(side="left",expand=True,fill="x",padx=(4,2))
            self.inputs.append(field)
        row=ttk.Frame(left)
        row.pack(fill="x",pady=(2,4))
        ttk.Label(row,text="弹性模量 MPa").pack(side="left")
        entry(row,"young","210000")
        ttk.Label(row,text="泊松比").pack(side="left",padx=(8,0))
        entry(row,"poisson","0.30")
        ttk.Label(left,text="沿全局轴的合力 N，按面面积均布",foreground="#23466e").pack(anchor="w",pady=(6,2))
        row=ttk.Frame(left)
        row.pack(fill="x")
        for key,value in zip("XYZ",("0","0","-100")):
            ttk.Label(row,text=key).pack(side="left",padx=(3,0))
            entry(row,key,value)
        ttk.Label(left,text="初值仅作示例，请核对材料和载荷。",foreground="#855315").pack(anchor="w",pady=(4,2))
        right=ttk.Frame(body)
        right.pack(fill="both",expand=True)
        row=ttk.Frame(right)
        row.pack(fill="x",pady=(2,6))
        self.mode_buttons=[]
        for label,mode in MODES.items():
            b=ttk.Radiobutton(row,text=label,variable=self.mode,value=mode,command=self.paint)
            b.pack(side="left",padx=(0,8))
            self.mode_buttons.append(b)
        ttk.Checkbutton(row,text="网格",variable=self.edges,command=self.paint).pack(side="left")
        self.scale_box=ttk.Combobox(row,textvariable=self.factor,values=("0","1","5","10","20","50","100","自动"),width=6)
        self.scale_box.pack(side="right")
        self.scale_box.bind("<<ComboboxSelected>>",lambda _:self.paint())
        self.scale_box.bind("<Return>",lambda _:self.paint())
        ttk.Label(row,text="变形倍数 ").pack(side="right")
        row=ttk.Frame(right)
        row.pack(fill="x",pady=(0,5))
        for label,key in [("轴测","iso"),("左","-X"),("右","+X"),("前","-Y"),("后","+Y"),("顶","+Z"),("底","-Z")]:
            ttk.Button(row,text=label,width=-3,command=lambda k=key:self.send("view",k)).pack(side="left",padx=(0,3))
        ttk.Label(row,text="拖动旋转  ·  滚轮缩放",foreground="#536b85").pack(side="right")
        self.canvas=tk.Frame(right,background="#e2ebf4")
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",self.resize)
        ttk.Label(right,textvariable=self.probe,foreground="#2b4e75",width=8).pack(fill="x",pady=(6,0))
        ttk.Label(right,textvariable=self.message,foreground="#0e4684",width=8,justify="left").pack(fill="x",pady=(3,0))

    def controls(self):
        idle=not self.job.proc and not self.snapshot
        ready=idle and self.window and self.current_size()
        for field in [*self.inputs,self.mesh_button,self.size_entry]:
            field.state(["!disabled" if idle else "disabled"])
        self.cancel_button.state(["!disabled" if self.job.proc else "disabled"])
        self.run_button.state(["!disabled" if ready and all(self.sets.values()) else "disabled"])
        for button in [self.ask_button,self.save_button,self.scale_box,*self.mode_buttons[1:]]:
            button.state(["!disabled" if ready and self.result else "disabled"])
        a,b=len(self.sets["fixed"]),len(self.sets["loaded"])
        self.prompt.set(f"固定 {a} 面    受力 {b} 面    ·    "+("点选固定面" if self.choice.get()=="fixed" else "点选受力面"))

    def current_size(self):
        if self.mesh is None:
            return False
        try:
            return math.isclose(float(self.length.get()),self.mesh["length"],rel_tol=6e-6)
        except ValueError:
            return False

    def length_changed(self,*_):
        if self.mesh and not self.job.proc:
            self.controls()
            self.guide()

    def guide(self):
        if self.mesh and not self.current_size():
            self.note.set(f"正在显示 {self.mesh['length']:.6g} mm 网格。按回车重新划分，或改回原值保留结果。")
        elif self.result:
            self.note.set("应力峰值随网格和固定方式变化。请加密网格复算，不能直接据此判断强度。")
        elif not self.sets["fixed"]:
            self.note.set("第 1 步    点选完全固定的面，可转动模型或双击面列表。")
        elif not self.sets["loaded"]:
            self.note.set("第 2 步    点选施加合力的面，再核对 X、Y、Z 三个分量。")
        else:
            self.note.set("第 3 步    核对材料与合力，点「开始求解」或按 Ctrl + 回车。")

    def remesh(self):
        if self.job.proc or self.snapshot:
            return
        try:
            p=checked(self.stamp)
            h=float(self.length.get().strip() or "0")
            if h<0 or not math.isfinite(h):
                raise ValueError
        except (ValueError,OSError):
            self.note.set("请填写有效的正数网格尺寸，留空自动计算。若源文件已改，请重新打开。")
            return
        if self.mesh and h and not max(self.mesh["size"])/300<=h<=max(self.mesh["size"])*2:
            self.note.set(f"请检查网格尺寸，建议 {max(self.mesh['size'])/14:.4g} mm。已保留当前网格。")
            return
        self.next_root=Path(tempfile.mkdtemp(dir=self.temp.name))
        if not self.mesh:
            self.header.set("正在生成二阶四面体网格…")
        self.run("mesh",dict(source=str(p),length=h))

    def run(self,command,params):
        self.action=command
        if command=="solve":
            self.request=params
        folder=self.next_root if command=="mesh" else self.root
        try:
            self.job.run(["/usr/bin/python3","-I",SOLVER,command,folder],params,timeout=85)
            self.note.set("正在划分网格，按 Esc 可取消。" if command=="mesh" else "正在本机求解，按 Esc 可取消。")
        except (OSError,ValueError) as exc:
            self.failed(str(exc))
        self.controls()

    def solve(self):
        if not self.window or self.job.proc or self.snapshot or not all(self.sets.values()):
            return
        if not self.current_size():
            self.guide()
            return
        try:
            checked(self.stamp)
            values={k:float(v.get()) for k,v in self.numbers.items()}
            if not all(map(math.isfinite,values.values())):
                raise ValueError
        except (OSError,ValueError):
            self.note.set("请核对合力、弹性模量和泊松比。若源文件已改，请重新打开。")
            return
        self.reset()
        self.run("solve",dict(young=values["young"],poisson=values["poisson"],
                               force=[values[k] for k in "XYZ"],**{k:sorted(v) for k,v in self.sets.items()}))

    def done(self,text):
        checked(self.stamp)
        result=json.loads(text)
        if self.action=="mesh":
            # 先完成新网格，再替换旧视图。失败或取消时原结果仍可导出。
            before={s["id"]:s for s in self.faces}
            after={s["id"]:s for s in result["surfaces"]}
            chosen=self.sets["fixed"]|self.sets["loaded"]
            keep=chosen and before.keys()==after.keys() and all(
                math.dist(before[i][key],after[i][key])<max(result["size"])*1e-5
                for i in chosen for key in ("min","max"))
            self.stop()
            self.init_channel()
            if self.root:
                shutil.rmtree(self.root,ignore_errors=True)
            self.root,self.next_root=self.next_root,None
            self.path=self.root/"model.npz"
            self.result=None
            if not keep:
                self.sets={"fixed":set(),"loaded":set()}
                self.choice.set("fixed")
            self.message.set("已按相同面编号和边界保留选择，请核对高亮面。" if keep else
                             "面边界有变化，请重新选面。" if chosen else "固定面上的节点沿 X、Y、Z 全部约束。")
            self.table.delete(*self.table.get_children())
            self.probe.set("")
            self.mode.set("faces")
            self.mesh=result
            self.length.set(f"{result['length']:.6g}")
            self.header.set(f"{result['nodes']} 节点    {result['elements']} 单元    {len(result['surfaces'])} 面")
            self.faces=result["surfaces"]
            self.centers={a["id"]:coord(a["center"]) for a in self.faces}
            for key,value in self.centers.items():
                self.table.insert("","end",iid=str(key),values=(key,value,""))
                if key in chosen:
                    self.update_row(key)
            self.note.set("正在显示可点选的网格…")
            self.launch("static_view.py")
        else:
            self.result=result
            self.mode.set("displacement")
            self.factor.set("自动")
            self.edges.set(False)
            self.paint("results")
            self.message.set(f"最大位移 {result['displacement']:.5g} mm    节点等效应力峰值 {result['stress']:.5g} MPa\n"
                             f"支座反力 ({coord(result['reaction'])}) N    力平衡误差 {result['imbalance']:.3%}")
            self.note.set("应力峰值随网格和固定方式变化。请加密网格复算，不能直接据此判断强度。")
        self.controls()

    def received(self,event):
        if "ready" in event:
            self.window=int(event["window"])
            self.resize()
            self.paint()
            self.guide()
            self.controls()
        elif "face" in event and self.mode.get()=="faces":
            self.toggle(event["face"])
        elif "node" in event and self.result and self.mode.get()!="faces":
            self.probe.set(f"节点 {event['node']}    坐标 ({coord(event['point'])}) mm    "
                           f"位移 {event['displacement']:.5g} mm    应力 {event['mises']:.5g} MPa")
        elif "captured" in event and self.snapshot:
            target,self.snapshot=self.snapshot,None
            if event["captured"]:
                self.save("field.png",target)
            else:
                self.note.set("云图未能保存，请重试。")
            self.controls()
        elif "error" in event:
            self.fail(event["error"])

    def reset(self):
        self.result=None
        self.mode.set("faces")
        self.message.set("材料和载荷需手动指定。固定面上的节点沿 X、Y、Z 全部约束。")
        self.paint()
        self.controls()

    def edit(self):
        self.mode.set("faces")
        self.paint()
        self.controls()

    def changed(self,*_):
        if self.result:
            self.reset()
            self.note.set("参数已改，需重新求解。")

    def toggle(self,key):
        if not key or not self.window or self.job.proc or self.snapshot:
            return
        key=int(key)
        chosen=self.choice.get()
        a=self.sets[chosen]
        other=self.sets["loaded" if chosen=="fixed" else "fixed"]
        if key in a:
            a.remove(key)
        elif key in other:
            self.note.set("这个面已经分配了用途。切回对应类型，再点一次可取消。")
            return
        else:
            a.add(key)
            if chosen=="fixed" and len(a)==1 and not other:
                self.choice.set("loaded")
        self.update_row(key)
        self.table.see(str(key))
        self.table.selection_remove(*self.table.selection())
        self.reset()
        self.guide()

    def update_row(self,key):
        tag="fixed" if key in self.sets["fixed"] else "loaded" if key in self.sets["loaded"] else ""
        self.table.item(str(key),values=(key,self.centers[key],{"fixed":"固定","loaded":"受力","":""}[tag]),tags=(tag,))

    def clear(self):
        if self.job.proc or not self.window or self.snapshot:
            return
        changed=self.sets["fixed"]|self.sets["loaded"]
        self.sets={"fixed":set(),"loaded":set()}
        for key in changed:
            self.update_row(key)
        self.choice.set("fixed")
        self.reset()
        self.guide()

    def paint(self,action="display"):
        if not self.window:
            return
        if not self.result:
            self.mode.set("faces")
        try:
            scale=self.factor.get()
            if scale=="自动" and self.result:
                scale=min(1e6,max(self.mesh["size"])*.065/max(self.result["displacement"],1e-12))
            elif self.mode.get()=="faces":
                scale=1
            else:
                scale=float(scale)
            if not 0<=scale<=1e6:
                raise ValueError
        except ValueError:
            self.note.set("请填写 0 至 1000000 的显示倍数，或选择自动。")
            return False
        self.send(action,self.mode.get(),scale,sorted(self.sets["fixed"]),sorted(self.sets["loaded"]),self.edges.get())
        self.probe.set("点云图表面查看最近节点。变形仅供显示，读数始终为实际计算值。" if self.mode.get()!="faces"
                       else "蓝色固定，橙色受力。列表列出每个面的包围盒中心。")
        return True

    def ask(self):
        from model_questions import Questions
        if not self.result or self.job.proc or not self.current_size():
            return
        result=self.result
        def fresh():
            return self.result is result and self.current_size() and checked(self.stamp)
        try:
            if not fresh():
                return
        except (OSError,ValueError):
            self.note.set("原件已变化，请重新打开。")
            return
        records=[
            f"单实体、小变形线弹性静力估算。网格尺寸 {self.mesh['length']:.6g} mm，"
            f"{self.mesh['nodes']} 节点，{self.mesh['elements']} 单元。峰值随网格和边界条件变化，不能用于强度认证。",
            f"固定 {len(self.sets['fixed'])} 面，受力 {len(self.sets['loaded'])} 面。"
            f"弹性模量 {self.numbers['young'].get()} MPa，泊松比 {self.numbers['poisson'].get()}。"
            f"XYZ 合力 ({coord(float(self.numbers[k].get()) for k in 'XYZ')}) N。",
            f"最大位移 {result['displacement']:.5g} mm，位置 ({coord(result['deflectedPosition'])}) mm。"
            f"节点等效应力峰值 {result['stress']:.5g} MPa，位置 ({coord(result['peakPosition'])}) mm。",
            f"支座反力 XYZ ({coord(result['reaction'])}) N，力平衡误差 {result['imbalance']:.3%}。"]
        return Questions(self,"静力分析",records,fresh,"请概括载荷、变形、应力峰值与支座反力，说明这些估算的适用范围。")

    def export(self,item):
        if not self.result or self.snapshot or self.job.proc or not self.current_size():
            return
        file=OUTPUTS[item]
        ext=Path(file).suffix
        target=filedialog.asksaveasfilename(parent=self,title="导出"+item,initialfile=item.split()[0]+ext,
                                            defaultextension=ext,filetypes=[(item,"*"+ext)])
        if not target:
            return
        if file=="field.png":
            if self.mode.get()=="faces":
                self.mode.set("displacement")
            if self.paint():
                (self.root/file).unlink(missing_ok=True)
                self.snapshot=target
                self.controls()
                self.send("capture")
        else:
            self.save(file,target)

    def save(self,file,target):
        try:
            if file=="study.json":
                spec={"单位":"mm, N, MPa","模型":Path(self.stamp["path"]).name,"网格":self.mesh,
                      "计算条件":self.request,"计算结果":self.result}
                (self.root/file).write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding="utf-8")
            dest=copy_result(self.root/file,target)
            self.note.set("已导出 "+str(dest))
        except (ValueError,OSError) as exc:
            self.note.set("导出失败。"+str(exc)[:120])

    def failed(self,message):
        if self.action=="mesh":
            if self.next_root:
                shutil.rmtree(self.next_root,ignore_errors=True)
                self.next_root=None
            if self.mesh:
                self.length.set(f"{self.mesh['length']:.6g}")
                message+=" 已保留原网格。"
            else:
                self.header.set("网格未完成")
        self.note.set(message)
        self.controls()

    def fail(self,message):
        self.stop()
        self.snapshot=None
        self.note.set(message)
        self.controls()

    def cancel(self):
        self.job.stop()
        self.failed("已停止计算。")

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.job.stop()
        self.stop()
        self.temp.cleanup()
        self.app.static_study=None
        self.destroy()
        if self.owner and self.owner.winfo_exists():
            self.owner.grab_set()
