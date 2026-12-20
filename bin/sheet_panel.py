"""等宽折弯件编辑。所有导出都来自当前已回读的三维实体。"""
import copy
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from geometry_job import Job
from properties_panel import center_window, tree
from viewport import Viewport
import sheet_metal as model

BIN=Path(__file__).resolve().parent
FILES={"钣金工程":"sheet.ffsheet","折弯 STEP":"folded.step","展开 STEP":"flat.step","切割 DXF":"cut.dxf",
       "带折线 DXF":"flat.dxf","折弯表 CSV":"bends.csv","图纸 PDF":"bends.pdf"}


def fmt(x):
    return str(x) if type(x) is int else f"{x:.10g}"


def numbers(text):
    return [float(i) for i in re.split(r"[\s，,、;；]+",text.strip()) if i]


class Sheet(tk.Toplevel):
    def __init__(self,app,source=None):
        initial=model.load(source) if source else model.default()
        super().__init__(app)
        self.app=app
        self.transient(app)
        self.title("钣金支架    ·    "+(source.name if source else "新建"))
        center_window(self,app,1130,745)
        self.minsize(min(878,self.winfo_screenwidth()-42),min(565,self.winfo_screenheight()-82))
        self.temp=tempfile.TemporaryDirectory(prefix="forma-sheet-")
        self.root=Path(self.temp.name)
        self.job=Job(self,self.ready,self.failed)
        self.ai=Job(self,self.suggested,self.failed)
        self.past,self.future=[],[]
        self.current=self.report=self.out=self.pending=self.mapping=None
        self.saved=initial
        self.note=tk.StringVar()
        self.result=tk.StringVar()
        self.shape=tk.StringVar()
        self.template=tk.StringVar(value="选择模板" if source else model.NAMES[0])
        self.fields={}
        self.holes=[]
        self.edits={}
        self.mode=tk.StringVar(value="折弯")
        self.mouse=tk.StringVar(value="点空白处定位孔中心，点已有孔编辑。")
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.cancel() if self.busy() else self.close())
        self.bind("<Control-s>",lambda _:self.save())
        self.bind("<Control-z>",lambda _:self.undo())
        self.bind("<Control-y>",lambda _:self.undo(True))
        self.bind("<Control-b>",lambda _:self.rebuild())
        self.build()
        self.put(initial)
        self.grab_set()
        self.rebuild("initial")

    def build(self):
        box=ttk.Frame(self,padding=(12,10))
        box.pack(fill="both",expand=True)
        def button(parent,label,fn,primary=False):
            b=ttk.Button(parent,text=label,width=-4,command=fn,style="Primary.TButton" if primary else "TButton")
            b.pack(side="left",padx=(0,5))
            return b
        top=ttk.Frame(box)
        top.pack(fill="x",pady=(0,8))
        ttk.Label(top,text="钣金支架",style="Heading.TLabel").pack(side="left",padx=(0,10))
        presets=ttk.Combobox(top,state="readonly",values=model.NAMES,textvariable=self.template,width=14)
        presets.pack(side="left",padx=(0,10))
        presets.bind("<<ComboboxSelected>>",lambda e:self.preset(presets.current()))
        self.presets=presets
        self.back=button(top,"撤销",self.undo)
        self.ahead=button(top,"重做",lambda:self.undo(True))
        self.apply=button(top,"更新三维",self.rebuild,True)
        self.stop_button=button(top,"取消",self.cancel)
        self.save_button=button(top,"保存工程",self.save)
        self.export_button=ttk.Menubutton(top,text="导出 ▾")
        self.export_button.pack(side="left")
        menu=tk.Menu(self.export_button,tearoff=False)
        for name in list(FILES)[1:]:
            menu.add_command(label=name,command=lambda name=name:self.save(name))
        self.export_button["menu"]=menu
        ttk.Button(top,text="关闭",width=-4,command=self.close).pack(side="right")
        bottom=ttk.Frame(box)
        bottom.pack(side="bottom",fill="x",pady=(6,0))
        self.status=ttk.Label(bottom,foreground="#164985",textvariable=self.note,width=12)
        self.status.pack(fill="x",expand=True)
        body=ttk.Frame(box)
        body.pack(fill="both",expand=True)
        left=ttk.Frame(body,width=round(354*self.app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,12))
        left.pack_propagate(False)
        self.tabs=tabs=ttk.Notebook(left)
        tabs.pack(fill="both",expand=True)
        dims,holes,ai=[ttk.Frame(tabs,padding=(10,10)) for _ in range(3)]
        for frame,name in ((dims,"尺寸"),(holes,"孔和槽"),(ai,"AI 修改")):
            tabs.add(frame,text=name)
        wrap=round(303*self.app.scale_ui)
        def note(parent,text):
            ttk.Label(parent,text=text,foreground="#425875",wraplength=wrap,justify="left").pack(fill="x",pady=(4,7))
        def field(parent,label,key,store):
            row=ttk.Frame(parent)
            row.pack(fill="x",pady=3)
            ttk.Label(row,text=label,width=12).pack(side="left")
            v=store[key]=tk.StringVar()
            en=ttk.Entry(row,textvariable=v,width=8)
            en.pack(side="left",fill="x",expand=True)
            return en
        note(dims,"单位为毫米。沿展开图从左向右填写，多个数用空格分隔。")
        for k,name in (("width","板宽 Y"),("thickness","板厚"),("radius","折弯内半径"),("k","K 因子"),
                       ("lengths","直段长度"),("angles","折弯角度 °")):
            field(dims,name,k,self.fields).bind("<Return>",lambda _:self.rebuild())
            self.fields[k].trace_add("write",self.changed)
        note(dims,"长度从切点量到切点，不含圆弧。第一个角度在第 1、2 段之间。正数向上转，负数向下转。")
        ttk.Button(dims,text="去展开图放孔",command=lambda:tabs.select(holes)).pack(fill="x",pady=4)
        self.bend_table=tree(dims,[("id","折弯",53),("angle","转角 °",72),("x","中心 X",86),("length","弧长",77)],self.app.scale_ui)
        info=ttk.Label(holes,textvariable=self.mouse,foreground="#22589a",wraplength=wrap)
        info.pack(fill="x",pady=(0,4))
        for k,name in (("panel","直段编号"),("x","段内 X"),("y","板宽 Y"),("diameter","直径"),("travel","两圆心距")):
            field(holes,name,k,self.edits)
        self.direction=tk.BooleanVar()
        ttk.Checkbutton(holes,text="长圆孔沿 Y   ·   圆孔的圆心距填 0",variable=self.direction).pack(anchor="w",pady=3)
        commands=ttk.Frame(holes)
        commands.pack(fill="x",pady=5)
        button(commands,"添加",self.add,True)
        button(commands,"修改",lambda:self.add(True))
        button(commands,"删除",self.remove)
        button(commands,"清空",self.clear_holes)
        self.table=tree(holes,[("panel","段",36),("x","X",55),("y","Y",52),("d","直径",60),("slot","圆心距",75)],self.app.scale_ui)
        self.table.bind("<<TreeviewSelect>>",self.choose_hole)
        self.table.bind("<Delete>",lambda _:self.remove())
        note(ai,"描述你想要的改动，例如「改成宽 80 的 U 形底座，中间直段 90，两侧各 25，底板四角开直径 4 的孔」。")
        self.prompt=tk.Text(ai,font=("Sans",11),height=5,width=15,wrap="char",padx=6,pady=6)
        self.prompt.pack(fill="x",pady=4)
        note(ai,"点击后只发送输入的要求和当前尺寸、孔位。收到参数后本地检查，并先给你看修改内容。")
        self.ask_button=ttk.Button(ai,text="生成修改建议",command=self.ask,style="Primary.TButton")
        self.ask_button.pack(fill="x")
        self.suggestion=tk.StringVar()
        ttk.Label(ai,textvariable=self.suggestion,wraplength=wrap).pack(fill="x",pady=8)
        self.accept=ttk.Button(ai,text="应用建议并更新三维",command=self.accept_ai,state="disabled")
        self.accept.pack(fill="x")
        right=ttk.Frame(body)
        right.pack(side="left",fill="both",expand=True)
        bar=ttk.Frame(right)
        bar.pack(fill="x")
        for label in ("折弯","展开"):
            ttk.Radiobutton(bar,text=label,variable=self.mode,value=label,command=self.render).pack(side="left",padx=(0,7))
        for label,key in (("轴测","9"),("俯视","7"),("边线","e"),("复位","Return")):
            button(bar,label,lambda k=key:self.view.key(k))
        self.join=ttk.Button(bar,text="加入装配",width=-6,command=self.assemble)
        self.join.pack(side="right")
        self.study=ttk.Button(bar,text="静力分析",width=-6,command=self.analyze)
        self.study.pack(side="right",padx=(0,4))
        ttk.Label(right,textvariable=self.shape,foreground="#264973").pack(fill="x",pady=(4,6))
        split=ttk.Panedwindow(right,orient="vertical")
        split.pack(fill="both",expand=True)
        self.view=Viewport(split,self.note.set,self.root)
        self.view.configure(height=240)
        split.add(self.view,weight=3)
        unfolded=ttk.Frame(split)
        split.add(unfolded,weight=2)
        ttk.Label(unfolded,textvariable=self.result,foreground="#0b559d").pack(fill="x",pady=(6,4))
        self.canvas=tk.Canvas(unfolded,bg="#f3f7fc",height=117,width=200,highlightthickness=0)
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",self.draw)
        self.canvas.bind("<Button-1>",self.click)
        self.canvas.bind("<Motion>",self.hover)
        self.hole_tab=holes
        self.fill_hole(dict(panel=1,x=15,y=10,diameter=4.5,travel=0,alongWidth=False))
        self.proposal=None

    def busy(self):
        return bool(self.job.proc or self.ai.proc)

    def put(self,data):
        for key,v in self.fields.items():
            num=data[key]
            v.set(" ".join(map(fmt,num)) if isinstance(num,list) else fmt(num))
        self.holes=copy.deepcopy(data["holes"])
        self.refresh_holes()
        self.changed()

    def get(self,holes=None):
        try:
            fields={key:(numbers(v.get()) if key in ("angles","lengths") else float(v.get()))
                    for key,v in self.fields.items()}
        except (ValueError,OverflowError):
            raise ValueError("尺寸只填数字。直段和折角之间请用空格分隔。") from None
        return model.identities(dict(fields,holes=copy.deepcopy(self.holes if holes is None else holes)))

    def changed(self,*_):
        self.proposal=None
        self.accept.state(["disabled"])
        self.suggestion.set("")
        if self.current:
            self.note.set("参数已改。按回车或 Ctrl + B 更新三维，预览和导出只使用已验证的尺寸。")
        self.controls()

    def controls(self):
        idle=not self.busy()
        try:
            clean=bool(self.current and self.get()==self.current)
        except ValueError:
            clean=False
        for btn,allowed in ((self.apply,idle),(self.stop_button,not idle),(self.presets,idle),
                            (self.back,idle and (not clean or self.past) and self.current),
                            (self.ahead,idle and self.future and clean),(self.ask_button,idle),
                            (self.join,clean and idle),(self.study,clean and idle),(self.save_button,clean and idle),(self.export_button,clean and idle)):
            btn.state(["!disabled" if allowed else "disabled"])

    def preset(self,index):
        if self.busy():
            return
        self.put(model.default(index))
        self.rebuild()

    def rebuild(self,action="apply"):
        if self.busy():
            return
        try:
            p=self.get()
            if p==self.current:
                self.note.set("当前三维与输入一致。")
                self.controls()
                return
            folder=Path(tempfile.mkdtemp(dir=self.root))
            self.pending=action,p,folder
            self.job.run(["/usr/bin/python3",BIN/"sheet_metal.py",folder],p,timeout=60)
            self.note.set("正在生成折弯和展开实体，核对 STEP 尺寸…")
            self.controls()
        except (ValueError,OSError) as exc:
            self.failed(str(exc))

    def ready(self,text):
        data=json.loads(text)
        action,params,folder=self.pending
        old=self.current
        if action=="undo":
            self.future.append(old)
            self.past.pop()
        elif action=="redo":
            self.past.append(old)
            self.future.pop()
        elif old:
            self.past=(self.past+[old])[-40:]
            self.future.clear()
        self.pending=None
        previous=self.out
        self.current,self.report,self.out=params,data,folder
        self.render()
        if previous:
            shutil.rmtree(previous,ignore_errors=True)
        self.draw()
        self.bend_table.delete(*self.bend_table.get_children())
        for b in data["bends"]:
            self.bend_table.insert("","end",values=(b["index"],fmt(b["angle"]),round(b["offset"],3),round(b["allowance"],3)))
        self.result.set(f"展开    {data['length']:.3f} × {data['width']:g} mm       "
                        f"{len(params['angles'])} 处折弯    ·    {len(params['holes'])} 个孔")
        self.controls()
        self.note.set("两个 STEP 均已通过实体回读。蓝线为外形，绿虚线向上折，橙虚线向下折。加工前请复核 K 因子。"
                      if self.matches() else "输入还有未更新内容，请点「更新三维」。")

    def matches(self):
        try:
            return self.get()==self.current
        except ValueError:
            return False

    def cancel(self):
        self.job.stop()
        self.ai.stop()
        self.failed("操作已取消。")

    def failed(self,reason):
        if self.pending:
            action,_,folder=self.pending
            shutil.rmtree(folder,ignore_errors=True)
            self.pending=None
            if action in ("undo","redo"):
                self.put(self.current)
        self.note.set(reason)
        self.controls()

    def undo(self,redo=False):
        if self.busy() or not self.current:
            return
        if not self.matches():
            self.put(self.current)
            self.note.set("已恢复到当前三维的参数。")
            return
        stack=self.future if redo else self.past
        if stack:
            self.put(stack[-1])
            self.rebuild("redo" if redo else "undo")

    def render(self):
        if self.out is None:
            return
        folded=self.mode.get()=="折弯"
        self.view.open(self.out/("folded.step" if folded else "flat.step"))
        value=self.report["folded" if folded else "unfolded"]
        self.shape.set("外形尺寸    "+" × ".join(fmt(v) for v in value["size"])+" mm     ·     体积  "+fmt(round(value["volume"],2))+" mm³")

    def draw(self,event=None):
        c=self.canvas
        c.delete("all")
        self.mapping=None
        if not self.current or c.winfo_width()<100 or c.winfo_height()<60:
            return
        data=model.develop(self.current)
        width,height=data["length"],data["width"]
        w,h=c.winfo_width(),c.winfo_height()
        k=min((w-70)/width,(h-44)/height)
        x=(w-width*k)/2
        y=(h+height*k)/2
        self.mapping=(x,y,k,data)
        c.create_rectangle(x,y-height*k,x+width*k,y,outline="#165eaa",fill="#e1effe",width=2)
        for b in data["bends"]:
            color="#07775e" if b["angle"]>0 else "#c35b26"
            a=x+k*b["start"]
            end=x+k*b["end"]
            c.create_rectangle(a,y-height*k,end,y,fill="#fdfefe",outline="")
            c.create_line((a+end)/2,y-height*k,(a+end)/2,y,fill=color,dash=(5,3),width=2)
        for i,seg in enumerate(data["panels"],1):
            if seg["length"]*k>21:
                cx=x+k*(seg["offset"]+seg["length"]/2)
                c.create_text(cx,y-height*k-11,text=f"{i} 段",fill="#264977")
                c.create_text(cx,y+11,text=fmt(seg["length"]),fill="#526b88")
        for i,hole in enumerate(data["flat"]):
            a,b=x+hole["x"]*k,y-hole["y"]*k
            d=hole["diameter"]*k
            dx,dy=(0,hole["travel"]*k/2) if hole["alongWidth"] else (hole["travel"]*k/2,0)
            selected=str(i) in self.table.selection()
            for color,n in (("#cc5214" if selected else "#175186",max(3,d)),("#fff",max(1,d-2))):
                if dx or dy:
                    c.create_line(a-dx,b-dy,a+dx,b+dy,capstyle="round",width=n,fill=color)
                else:
                    c.create_oval(a-n/2,b-n/2,a+n/2,b+n/2,outline="",fill=color)

    def at(self,event):
        if not self.mapping:
            return
        x,y,k,data=self.mapping
        u,v=(event.x-x)/k,(y-event.y)/k
        if 0<=v<=data["width"]:
            for i,seg in enumerate(data["panels"],1):
                dx=u-seg["offset"]
                if 0<=dx<=seg["length"]:
                    return i,round(dx,1),round(v,1)

    def hover(self,event):
        spot=self.at(event)
        if spot:
            self.mouse.set("第 %d 段    X %.1f    Y %.1f    mm"%spot)
        else:
            self.mouse.set("点空白处定位孔中心，点已有孔编辑。")

    def click(self,event):
        if self.busy() or not self.mapping:
            return
        if not self.matches():
            self.note.set("请先更新三维，确保按最新尺寸选孔位。")
            return
        spot=self.at(event)
        if not spot:
            self.note.set("请点蓝色直段内的位置，白色折弯区不能放孔。")
            return
        self.tabs.select(self.hole_tab)
        i,x,y=spot
        self.table.selection_remove(self.table.selection())
        for j,hole in enumerate(self.holes):
            if hole["panel"]!=i:
                continue
            dx,dy=abs(x-hole["x"]),abs(y-hole["y"])
            if hole["alongWidth"]:
                dx,dy=dy,dx
            if (max(0,dx-hole["travel"]/2)**2+dy**2)**.5<=hole["diameter"]/2+2/self.mapping[2]:
                self.table.selection_set(str(j))
                self.table.see(str(j))
                self.fill_hole(hole)
                self.draw()
                return
        for key,val in zip(("panel","x","y"),spot):
            self.edits[key].set(fmt(val))
        self.note.set("已填入孔中心，检查直径和圆心距后点「添加」。")

    def fill_hole(self,h):
        for k,v in self.edits.items():
            v.set(fmt(h[k]))
        self.direction.set(h["alongWidth"])

    def choose_hole(self,event=None):
        sel=self.table.selection()
        if sel:
            self.fill_hole(self.holes[int(sel[0])])
        self.draw()

    def refresh_holes(self):
        self.table.delete(*self.table.get_children())
        for i,h in enumerate(self.holes):
            self.table.insert("","end",iid=str(i),values=tuple(fmt(h[k]) for k in self.edits))

    def set_holes(self,holes):
        if self.busy():
            return
        self.holes=holes
        self.refresh_holes()
        self.changed()
        self.rebuild()

    def add(self,update=False):
        if self.busy():
            return
        try:
            hole={k:(int(v.get()) if k=="panel" else float(v.get())) for k,v in self.edits.items()}
        except ValueError:
            self.note.set("请检查段编号和孔位数值。")
            return
        hole["alongWidth"]=self.direction.get()
        holes=self.holes[:]
        if update:
            sel=self.table.selection()
            if not sel:
                self.note.set("请先选中要修改的孔。")
                return
            holes[int(sel[0])]=hole
        else:
            holes.append(hole)
        try:
            self.get(holes)
        except ValueError as exc:
            self.note.set(str(exc))
            return
        self.set_holes(holes)

    def remove(self):
        sel=set(self.table.selection())
        if not sel:
            self.note.set("请先选择要删除的孔。")
            return
        self.set_holes([h for i,h in enumerate(self.holes) if str(i) not in sel])

    def clear_holes(self):
        self.set_holes([])

    def ask(self):
        if self.busy():
            return
        try:
            self.before=self.get()
            instruction=self.prompt.get("1.0","end").strip()
            if not instruction or len(instruction)>2400:
                raise ValueError("请用 1 到 2400 字描述修改要求。")
            env=self.app.model_settings.environment()
            args=["node",BIN/"sheet-ai.mjs"]
            if self.app.model_settings.source=="cc" and not env.get("FORMA_AI_COMMAND"):
                args=[sys.executable,BIN/"forma-f3d-cc-switch.py","ask-sheet"]
            self.changed()
            self.ai.run(args,dict(sheet=self.before,instruction=instruction),env=env,online=True,timeout=180)
            self.controls()
            self.note.set("正在请求 AI 生成钣金参数…")
        except (ValueError,OSError) as exc:
            self.failed(str(exc))

    def suggested(self,text):
        try:
            if self.get()!=self.before:
                raise ValueError
            clean=re.sub(r"^```(?:json)?\s*|\s*```$","",text.strip(),flags=re.I)
            p=model.identities(json.loads(clean))
            if p==self.before:
                self.note.set("建议与当前参数一致。")
                self.controls()
                return
        except (ValueError,TypeError,KeyError,OverflowError,RecursionError):
            self.failed("建议无法用于当前板件，请简化要求或检查孔位。")
            return
        self.proposal=p
        self.suggestion.set(f"建议板宽 {p['width']:g}，板厚 {p['thickness']:g}，内 R {p['radius']:g}，K {p['k']:g}\n"
                            f"直段  {'  '.join(map(fmt,p['lengths']))}\n折角  {'  '.join(map(fmt,p['angles']))}\n"
                            f"{len(p['holes'])} 个孔。可在应用后撤销。")
        self.accept.state(["!disabled"])
        self.note.set("请核对候选参数，确认后再更新三维。")
        self.controls()

    def accept_ai(self):
        if self.proposal and not self.busy():
            self.put(self.proposal)
            self.rebuild()

    def save(self,kind="钣金工程"):
        if self.busy() or not self.matches():
            self.note.set("请先更新三维。")
            return
        name=FILES[kind]
        ext=Path(name).suffix
        target=filedialog.asksaveasfilename(parent=self,title="另存"+kind+"，使用新文件名",initialfile=kind+ext,
                                            defaultextension=ext,filetypes=[(kind,"*"+ext)])
        if not target:
            return
        try:
            path=model.copy_result(self.out/name,target)
            if kind=="钣金工程":
                self.saved=self.current
                self.title("钣金支架    ·    "+path.name)
                self.app.browser.remember(path)
            self.note.set("已保存 "+str(path))
        except (OSError,ValueError) as exc:
            self.note.set("保存失败。"+str(exc)[:120])

    def analyze(self):
        if self.matches() and not self.busy():
            return self.app.start_static(self.out/"folded.step",self)

    def assemble(self):
        if self.matches() and not self.busy():
            self.grab_release()
            layout=self.app.start_layout(source=self.out/"folded.step",label="折弯支架")
            if layout:
                self.wait_window(layout)
            if self.winfo_exists():
                self.grab_set()

    def close(self):
        if getattr(self.app,"static_study",None):
            self.app.static_study.close()
        if ((self.current!=self.saved and self.current is not None) or not self.matches()) and not messagebox.askyesno(
                "未保存的钣金修改","退出将放弃当前未保存的参数。确定关闭吗？",parent=self,default="no"):
            return
        self.job.stop()
        self.ai.stop()
        self.view.stop()
        self.temp.cleanup()
        self.app.sheet_panel=None
        self.destroy()
