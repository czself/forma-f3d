"""本机一次转换一组用户明确选择的模型。"""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog,ttk
from convert_model import INPUTS,LABELS,formats,start_job
from file_actions import launch_folder
from properties_panel import center_window


def unique_target(folder,name,extension,reserved):
    name=Path(name).stem
    for number in range(1,10001):
        suffix="" if number==1 else f"-{number}"
        target=folder/(name+suffix+extension)
        if target.name.casefold() not in reserved and not target.exists() and not target.is_symlink():
            reserved.add(target.name.casefold())
            return target
    raise ValueError("同名文件过多，请选择另一目录。")


class Conversion(tk.Toplevel):
    def __init__(self,app,source=None,original=None):
        super().__init__(app)
        self.app=app
        self.transient(app)
        self.title("转换格式   ·   Forma + F3D")
        s=app.scale_ui
        center_window(self,app,830,555)
        self.minsize(min(int(s*640),app.winfo_screenwidth()-40),min(int(s*454),app.winfo_screenheight()-90))
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.sources={}
        self.results={}
        self.process=None
        self.notice=tk.StringVar()
        self.folder=tk.StringVar(value=str((original or source).parent if source else Path(app.output.get()).expanduser()))
        pane=ttk.Frame(self,padding=18)
        pane.pack(fill="both",expand=True)
        header=ttk.Frame(pane)
        header.pack(fill="x",pady=(0,10))
        ttk.Label(header,text="转换模型",style="Heading.TLabel").pack(side="left")
        self.add_button=ttk.Button(header,text="＋ 添加文件",command=self.add)
        self.add_button.pack(side="right")
        self.remove_button=ttk.Button(header,text="移除所选",command=self.remove)
        self.remove_button.pack(side="right",padx=6)
        foot=ttk.Frame(pane)
        foot.pack(side="bottom",fill="x",pady=(8,0))
        self.go=ttk.Button(foot,text="开始转换",style="Primary.TButton",command=self.start)
        self.go.pack(side="right")
        self.exit=ttk.Button(foot,text="关闭",command=self.close)
        self.exit.pack(side="right",padx=6)
        self.open=ttk.Button(foot,text="打开所选结果",command=self.open_result)
        self.open.pack(side="left")
        self.show=ttk.Button(foot,text="打开目录",command=self.open_folder)
        self.show.pack(side="left",padx=6)
        self.bar=ttk.Progressbar(pane,mode="determinate")
        self.bar.pack(side="bottom",fill="x",pady=(4,6))
        ttk.Label(pane,textvariable=self.notice,foreground="#1463ce",wraplength=int(720*s),justify="left").pack(
            side="bottom",anchor="w",pady=(8,2))
        output=ttk.Frame(pane)
        output.pack(side="bottom",fill="x",pady=(10,0))
        self.format=ttk.Combobox(output,state="readonly",width=17)
        self.format.pack(side="left")
        self.format.bind("<<ComboboxSelected>>",lambda _:self.plan())
        self.browse=ttk.Button(output,text="选目录",command=self.directory)
        self.browse.pack(side="right")
        self.path=ttk.Entry(output,textvariable=self.folder)
        self.path.pack(side="left",padx=8,fill="x",expand=True)
        self.folder.trace_add("write",lambda *_:self.plan())
        ttk.Label(pane,text="只转换几何，颜色、装配关系和特征历史不会保留。STL 和 BREP 按毫米解释。",foreground="#556b84",
                  wraplength=int(s*735)).pack(side="bottom",anchor="w",pady=(10,0))
        grid=ttk.Frame(pane)
        grid.pack(fill="both",expand=True)
        self.tree=tree=ttk.Treeview(grid,show="headings",columns=("in","out","status"),height=8)
        for key,label,size in (("in","原件",210),("out","新文件",200),("status","进度和检查结果",335)):
            tree.column(key,width=round(s*size),minwidth=60)
            tree.heading(key,text=label,anchor="w")
        scroll=ttk.Scrollbar(grid,orient="vertical",command=tree.yview)
        scroll.pack(side="right",fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(fill="both",expand=True)
        tree.tag_configure("error",foreground="#a13b21")
        tree.tag_configure("done",foreground="#007354")
        tree.bind("<Double-1>",lambda _:self.open_result())
        tree.bind("<<TreeviewSelect>>",self.detail)
        tree.bind("<Delete>",lambda _:self.remove())
        self.controls=(self.path,self.add_button,self.remove_button,self.browse,self.format)
        self.planned=[]
        self.options=[]
        if source:
            self.sources[source]=original or source
        self.refresh()
        self.grab_set()

    def directory(self):
        name=filedialog.askdirectory(parent=self,title="选择输出目录",mustexist=True)
        if name:
            self.folder.set(name)

    def add(self):
        if self.process:
            return
        paths=filedialog.askopenfilenames(parent=self,title="选择模型，可多选",filetypes=[
            ("支持转换的模型"," ".join(sorted("*"+k for f in INPUTS for k in (f,f.upper())))),("所有文件","*")])
        ignored=0
        for path in paths:
            p=Path(path)
            if not formats(p) or p.is_symlink() or not p.is_file() or p.name.startswith("~$") or len(self.sources)>=200:
                ignored+=1
                continue
            self.sources[p]=p
        if paths:
            self.refresh()
            if ignored:
                self.notice.set(f"已跳过 {ignored} 项。请选择 STEP、IGES、BREP、3MF、STL 原件，每批最多 200 份。")

    def remove(self):
        if self.process:
            return
        for item in self.tree.selection():
            self.sources.pop(self.planned[int(item)][0],None)
        self.refresh()

    def refresh(self):
        prior=self.format.get()
        self.options=[f for f in LABELS if self.sources and all(f in formats(s) for s in self.sources)]
        values=[LABELS[f] for f in self.options]
        self.format.configure(values=values)
        self.format.set(prior if prior in values else LABELS[".stl"] if ".stl" in self.options else
                        LABELS[".3mf"] if ".3mf" in self.options else values[0] if values else "")
        self.plan()

    def plan(self):
        if self.process:
            return
        self.results.clear()
        self.open.state(["disabled"])
        self.show.state(["disabled"])
        self.go.state(["disabled"])
        self.tree.delete(*self.tree.get_children())
        self.bar.configure(value=0,maximum=max(1,len(self.sources)))
        self.planned=[]
        if self.format.current()<0:
            self.notice.set("添加 STEP、IGES、BREP、3MF 或 STL。按住 Ctrl 可以多选。")
            return
        try:
            folder=Path(self.folder.get()).expanduser()
            if not folder.is_absolute():
                raise ValueError("请输入完整的输出目录。")
            ext=self.options[self.format.current()]
            reserved=set()
            for src,name in self.sources.items():
                dest=unique_target(folder,name,ext,reserved)
                self.tree.insert("","end",iid=str(len(self.planned)),values=(name.name,dest.name,"等待转换"))
                self.planned.append((src,dest))
            self.go.state(["!disabled"])
            self.notice.set(f"共 {len(self.sources)} 份    新文件自动避开同名文件。转换在本机完成。")
        except (ValueError,OSError,RuntimeError) as e:
            self.notice.set(str(e))

    def start(self):
        if self.process or not self.planned:
            return
        if self.app.task:
            self.notice.set("请先等待当前任务完成。")
            return
        self.plan()
        if self.go.instate(["disabled"]):
            return
        try:
            self.planned[0][1].parent.mkdir(parents=True,exist_ok=True)
        except OSError as e:
            self.notice.set(f"无法创建输出目录。{e}")
            return
        for widget in (*self.controls,self.go):
            widget.state(["disabled"])
        self.exit.configure(text="停止转换")
        self.index=0
        self.step()

    def step(self):
        if self.index>=len(self.planned):
            self.finish()
            return
        src,target=self.planned[self.index]
        self.tree.see(str(self.index))
        self.tree.set(str(self.index),"status","转换中…")
        self.notice.set(f"正在处理第 {self.index+1} / {len(self.planned)} 份    {self.sources[src].name}")
        try:
            self.process=start_job(self.app,src,target,self.done)
        except (ValueError,OSError) as exc:
            self.done(False,str(exc))

    def done(self,ok,message):
        row=str(self.index)
        self.tree.item(row,tags=("done" if ok else "error",))
        self.tree.set(row,"status",("完成    " if ok else "失败    ")+message)
        if ok:
            self.results[row]=self.planned[self.index][1]
        self.index+=1
        self.bar.configure(value=self.index)
        self.step()

    def finish(self,stopped=False):
        self.process=None
        for widget in (*self.controls,self.go):
            widget.state(["!disabled"])
        self.format.state(["readonly"])
        self.exit.configure(text="关闭")
        if self.results:
            self.open.state(["!disabled"])
            self.show.state(["!disabled"])
            self.tree.selection_set(next(iter(self.results)))
        message=("已停止" if stopped else "已完成")+f"    成功 {len(self.results)} 份    失败 {self.index-len(self.results)} 份"
        self.notice.set(message)
        self.app.status.set(message+"    原件已保留。")
        if self.results:
            self.summary=message

    def detail(self,_=None):
        item=self.tree.selection()
        if item and not self.process:
            status=self.tree.set(item[0],"status")
            if status!="等待转换":
                self.notice.set(status)
            else:
                self.notice.set(str(self.sources[self.planned[int(item[0])][0]]))

    def open_folder(self):
        if self.results:
            try:
                launch_folder(next(iter(self.results.values())))
            except OSError as e:
                self.notice.set(str(e))

    def open_result(self):
        if self.process:
            return
        for row in self.tree.selection():
            if row in self.results:
                path=self.results[row]
                self.close()
                self.app.load(path)
                return
        self.notice.set("请先选中一行已转换的文件。")

    def close(self):
        if self.process:
            if self.app.task and self.app.task[0] is self.process:
                self.app.cancel_job()
            for i in range(self.index,len(self.planned)):
                self.tree.set(str(i),"status","已停止")
            self.finish(True)
            return
        self.destroy()

