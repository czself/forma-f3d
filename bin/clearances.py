"""批量干涉和装配间距。表格只对当前选择的 STEP 实体计算。"""

from collections import Counter
import csv
import math
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from mesh_scene import text_field


LABEL={"overlap":"干涉","touch":"接触","near":"间隙","unknown":"未确定"}
ORDER={k:i for i,k in enumerate(("overlap","unknown","near","touch"))}


def summary(report):
    counts=Counter(r["status"] for r in report["pairs"])
    complete=(f"已核对全部 {report['total']} 对" if report["complete"] else
              f"未完成    {report['pending']} 对未测    {report['failed']} 对未确定")
    return f"{complete}    干涉 {counts['overlap']}    接触 {counts['touch']}    间隙内 {counts['near']}"


def report_csv(file,report,names):
    with file.open("x",encoding="utf-8-sig",newline="") as stream:
        out=csv.writer(stream)
        out.writerow(["检查结果",summary(report),"间隙限值 (mm)",report["limit"]])
        out.writerow(["检查范围",",".join(map(str,report["ids"])),"按原始位置计算"])
        out.writerow(["实体编号 A","实体 A","实体编号 B","实体 B","状态","间距 (mm)","干涉体积 (mm³)"])
        for row in report["pairs"]:
            a,b=row["i"],row["j"]
            out.writerow([a,text_field(names[a]),b,text_field(names[b]),LABEL[row["status"]],
                          row.get("distance",""),row.get("overlap","")])


class ClearanceDialog(tk.Toplevel):
    def __init__(self,panel):
        super().__init__(panel)
        self.panel=panel
        self.app=panel.app
        self.title("装配检查")
        self.transient(self.app)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.report=None
        self.busy=False
        self.inputs={"全部实体":sorted(panel.bodies),"当前显示":sorted(panel.visible),
                     "列表所选":sorted(panel.selection())}
        self.scope=tk.StringVar(self,"列表所选" if len(panel.selection())>1 else "全部实体")
        self.filter=tk.StringVar(self,"全部结果")
        self.limit=tk.StringVar(self,"0")
        self.note=tk.StringVar(self,"按原始位置计算。间隙填 0 时只列出干涉或接触，双击某行可单独看这两件。")
        self.head=tk.StringVar(self)
        frame=ttk.Frame(self,padding=14)
        frame.pack(fill="both",expand=True)
        caption=ttk.Frame(frame)
        caption.pack(fill="x",pady=(0,8))
        ttk.Label(caption,text="装配干涉与间隙",style="Heading.TLabel").pack(side="left")
        self.kind=ttk.Combobox(caption,values=("全部结果",*LABEL.values()),state="readonly",
                              textvariable=self.filter,width=10)
        self.kind.pack(side="right")
        self.kind.bind("<<ComboboxSelected>>",lambda _:self.populate())
        row=ttk.Frame(frame)
        row.pack(fill="x",pady=(0,8))
        self.section=ttk.Combobox(row,values=list(self.inputs),state="readonly",textvariable=self.scope,width=10)
        self.section.pack(side="left")
        ttk.Label(row,text="间隙 ≤").pack(side="left",padx=(12,4))
        self.entry=ttk.Entry(row,textvariable=self.limit,width=8)
        self.entry.pack(side="left")
        ttk.Label(row,text="mm").pack(side="left",padx=(5,6))
        self.scan=ttk.Button(row,text="开始检查",style="Primary.TButton",command=self.start)
        self.scan.pack(side="right")
        ttk.Label(frame,textvariable=self.head,foreground="#134e9c",font=("Sans",10,"bold")).pack(anchor="w",pady=4)
        grid=ttk.Frame(frame)
        grid.pack(fill="both",expand=True)
        self.table=table=ttk.Treeview(grid,columns=("type","first","second","clearance","volume"),
                                     show="headings",height=10,selectmode="browse")
        for col,label,width in (("type","状态",68),("first","实体 A",153),("second","实体 B",153),
                                 ("clearance","间距 (mm)",106),("volume","干涉 (mm³)",110)):
            table.heading(col,text=label)
            table.column(col,width=round(width*self.app.scale_ui),minwidth=38)
        bar=ttk.Scrollbar(grid,command=table.yview)
        bar.pack(side="right",fill="y")
        table.configure(yscrollcommand=bar.set)
        table.pack(fill="both",expand=True)
        table.tag_configure("overlap",foreground="#b43222")
        table.tag_configure("near",foreground="#935300")
        table.tag_configure("unknown",foreground="#85502f")
        table.bind("<Double-Button-1>",lambda _:self.show())
        table.bind("<Return>",lambda _:self.show())
        table.bind("<<TreeviewSelect>>",lambda _:self.controls())
        self.section.bind("<<ComboboxSelected>>",self.invalidate)
        self.limit.trace_add("write",self.invalidate)
        ttk.Label(frame,textvariable=self.note,wraplength=round(603*self.app.scale_ui),
                  foreground="#526783",justify="left").pack(anchor="w",pady=10)
        foot=ttk.Frame(frame)
        foot.pack(fill="x")
        self.show_button=ttk.Button(foot,text="只看这两件",command=self.show)
        self.show_button.pack(side="left")
        self.ask_button=ttk.Button(foot,text="问 AI 这两件",command=lambda:self.show(ask=True))
        self.ask_button.pack(side="left",padx=6)
        self.export_button=ttk.Button(foot,text="导出结果 CSV",command=self.export)
        self.export_button.pack(side="left")
        ttk.Button(foot,text="关闭",width=-5,command=self.close).pack(side="right")
        self.invalidate()
        self.entry.bind("<Return>",lambda _:self.start())

    def invalidate(self,*_):
        self.report=None
        self.table.delete(*self.table.get_children())
        self.head.set(f"已选 {len(self.inputs[self.scope.get()])} 个实体    等待检查")
        self.controls()

    def start(self):
        panel=self.panel
        if self.busy:
            panel.stop()
            self.done()
            self.note.set("已取消本轮检查。")
            self.head.set("没有完成检查。")
            return
        if panel.proc or self.app.task:
            self.note.set("当前还有其他任务，请稍后再试。")
            return
        ids=self.inputs[self.scope.get()]
        if len(ids)<2:
            self.note.set("所选范围只有一个或没有实体，请切换到“全部实体”。")
            return
        if not all(panel.bodies[i]["valid"] for i in ids):
            self.note.set("范围内有未通过有效性检查的实体，请只选择有效实体。")
            return
        try:
            limit=float(self.limit.get())
            if not math.isfinite(limit) or not 0<=limit<=10000:
                raise ValueError
        except ValueError:
            self.note.set("间隙请填写 0 到 10000 之间的毫米数。")
            return
        self.invalidate()
        self.filter.set("全部结果")
        self.busy=True
        self.entry.state(["disabled"])
        self.section.state(["disabled"])
        self.scan.configure(text="取消检查")
        self.head.set(f"本机计算中    {len(ids)} 个实体    共 {len(ids)*(len(ids)-1)//2} 对")
        self.note.set("先排除相隔较远的实体，再计算可能相交或间距较小的组合。")
        panel.run(["collisions",panel.step],{"ids":ids,"limit":limit},self.receive)
        self.after(150,self.monitor)

    def monitor(self):
        if self.busy:
            if self.panel.proc is not None:
                self.after(150,self.monitor)
            else:
                self.done()
                self.head.set("检查未完成")
                self.note.set(self.panel.note.get())

    def done(self):
        self.busy=False
        self.entry.state(["!disabled"])
        self.section.state(["!disabled","readonly"])
        self.scan.configure(text="重新检查")

    def receive(self,report):
        self.done()
        self.report=report
        self.head.set(summary(report))
        self.panel.note.set(summary(report))
        extra="双击结果可定位两件。" if report["complete"] else "请缩小范围重新检查，未确定和未测项不能判定。"
        self.note.set(f"按原装配位置    排除 {report['skipped']} 对    计算 {report['examined']} 对。"+extra)
        self.populate()

    def populate(self):
        self.table.delete(*self.table.get_children())
        if not self.report:
            return
        pairs=self.report["pairs"]
        for i in sorted(range(len(pairs)),key=lambda j:(ORDER[pairs[j]["status"]],-pairs[j].get("overlap",0),
                                                         pairs[j].get("distance",0))):
            row=pairs[i]
            key=row["status"]
            if self.filter.get() not in ("全部结果",LABEL[key]):
                continue
            names=[f"{n}   {self.panel.names[n]}" for n in (row["i"],row["j"])]
            values=[LABEL[key],*names,row.get("distance","—"),row.get("overlap","—")]
            self.table.insert("","end",iid=str(i),values=values,tags=(key,))
        first=self.table.get_children()
        if first:
            self.table.selection_set(first[0])
            self.table.focus(first[0])
        self.controls()

    def controls(self):
        for btn in (self.show_button,self.ask_button):
            btn.state(["!disabled" if self.table.selection() else "disabled"])
        self.export_button.state(["!disabled" if self.report else "disabled"])

    def show(self,ask=False):
        if not self.report or not self.table.selection():
            return
        row=self.report["pairs"][int(self.table.selection()[0])]
        panel=self.panel
        ids={row["i"],row["j"]}
        self.close()
        panel.tree.selection_set(tuple(map(str,ids)))
        panel.tree.see(str(row["i"]))
        panel.selected()
        if ask:
            panel.ask_selection(evidence=row)
        else:
            panel.display(ids,0)
            panel.note.set(f"{LABEL[row['status']]}    间距 {row.get('distance','—')} mm    "
                           f"干涉体积 {row.get('overlap','—')} mm³")

    def export(self):
        if not self.report:
            return
        target=filedialog.asksaveasfilename(parent=self,title="导出全部检查结果",initialfile="装配检查.csv",
                            defaultextension=".csv",filetypes=[("检查结果","*.csv")],confirmoverwrite=False)
        if not target:
            return
        if Path(target).suffix.lower()!=".csv":
            self.note.set("请使用 .csv 扩展名。")
            return
        try:
            report_csv(Path(target),self.report,self.panel.names)
        except FileExistsError:
            self.note.set("文件已经存在，请换一个文件名。")
        except OSError as exc:
            self.note.set(f"未能保存检查结果。{exc}")
        else:
            self.note.set(f"已导出全部检查结果    {target}")

    def close(self):
        if self.busy:
            self.panel.stop()
            self.panel.note.set("已取消装配检查。")
        self.destroy()

