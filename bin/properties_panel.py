"""模型检查、质量属性和孔表的中文界面。"""

import csv
from pathlib import Path
import tkinter as tk
from tkinter import ttk,filedialog
from physical import density_value,mass_properties,summary,fmt,coordinates,full_bores
from mesh_scene import text_field


def center_window(dialog,parent,width,height):
    width=min(round(width*parent.scale_ui),parent.winfo_screenwidth()-42)
    height=min(round(height*parent.scale_ui),parent.winfo_screenheight()-92)
    x=max(0,min(parent.winfo_rootx()+(parent.winfo_width()-width)//2,parent.winfo_screenwidth()-width-6))
    y=max(0,min(parent.winfo_rooty()+(parent.winfo_height()-height)//2,parent.winfo_screenheight()-height-44))
    dialog.geometry(f"{width}x{height}+{x}+{y}")


def write_table(owner,title,rows):
    name=filedialog.asksaveasfilename(parent=owner,title="导出 "+title+"，请使用新文件名",initialfile=title+".csv",
        defaultextension=".csv",filetypes=[("CSV 表格","*.csv")],confirmoverwrite=False)
    if not name:
        return None
    target=Path(name)
    if target.suffix.lower()!=".csv" or target.name.startswith("~$"):
        raise ValueError("请使用 .csv 文件名。")
    import tempfile
    from convert_model import publish
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".forma-table-") as folder:
        staged=Path(folder)/"table.csv"
        with staged.open("x",encoding="utf-8-sig",newline="") as stream:
            writer=csv.writer(stream)
            for row in rows:
                writer.writerow([text_field(x) if isinstance(x,str) else x for x in row])
        publish(staged,target)
    return target


def tree(parent,columns,scale):
    box=ttk.Frame(parent)
    box.pack(fill="both",expand=True)
    widget=ttk.Treeview(box,show="headings",columns=[k for k,_,_ in columns],height=5,selectmode="extended")
    for key,label,width in columns:
        widget.column(key,width=round(scale*width),anchor="w",minwidth=40)
        widget.heading(key,text=label,anchor="w")
    bar=ttk.Scrollbar(box,command=widget.yview)
    widget.configure(yscrollcommand=bar.set)
    bar.pack(side="right",fill="y")
    widget.pack(side="left",fill="both",expand=True)
    return widget


class Properties(tk.Toplevel):
    def __init__(self,app,record,source,selection=None):
        super().__init__(app)
        self.title("质量属性与孔表   ·   Forma + F3D")
        self.transient(app)
        center_window(self,app,860,640)
        self.bind("<Escape>",lambda _:self.destroy())
        self.app=app
        self.source=source
        self.record=record
        self.metrics=m=record["metrics"]
        self.parts={i:record["parts"][f"实体 {i}"] for i in range(1,m["bodies"]+1)}
        self.densities={}
        self.materials={}
        self.report=None
        self.selection_only=tk.BooleanVar(value=bool(selection))
        self.rho=tk.StringVar()
        self.name=tk.StringVar()
        self.note=tk.StringVar()
        self.message=tk.StringVar(value="输入密度后点“应用到全部”。密度和材料名只用于本次计算。")
        frame=ttk.Frame(self,padding=16)
        frame.pack(fill="both",expand=True)
        size=" × ".join(fmt(x) for x in m["size"])
        ttk.Label(frame,text=f"{size} mm    ·    {m['bodies']} 个实体",style="Heading.TLabel").pack(anchor="w")
        status="通过几何检查" if m["valid"] else "存在无效实体，不能计算全部质量"
        ttk.Label(frame,foreground="#516988",text=f"{status}    体积合计 {fmt(m['volume'])} mm³"
            f"    表面积合计 {fmt(m['surfaceArea'])} mm²",wraplength=int(800*app.scale_ui)).pack(anchor="w",pady=(3,10))
        foot=ttk.Frame(frame)
        foot.pack(side="bottom",fill="x",pady=(10,0))
        ttk.Button(foot,text="关闭",command=self.destroy).pack(side="right")
        self.ask_button=ttk.Button(foot,text="问 AI",command=self.ask)
        self.ask_button.pack(side="right",padx=6)
        self.save=ttk.Button(foot,text="导出表格",command=self.export)
        self.save.pack(side="left")
        self.copy=ttk.Button(foot,text="复制结果",command=self.copy_report)
        self.copy.pack(side="left",padx=6)
        ttk.Label(frame,textvariable=self.message,foreground="#1463ce",wraplength=round(800*app.scale_ui)).pack(
            side="bottom",anchor="w",pady=(6,0))
        self.tabs=ttk.Notebook(frame)
        self.tabs.pack(fill="both",expand=True)
        page=ttk.Frame(self.tabs,padding=10)
        hole_page=ttk.Frame(self.tabs,padding=10)
        self.tabs.add(page,text="  质量与重心  ")
        self.bores=full_bores(m)
        self.tabs.add(hole_page,text=f"  整圆孔壁  ·  {len(self.bores)} 项  ")
        bar=ttk.Frame(page)
        bar.pack(fill="x",pady=(0,8))
        ttk.Label(bar,text="材料名").pack(side="left")
        ttk.Entry(bar,width=12,textvariable=self.name).pack(side="left",padx=5)
        ttk.Label(bar,text="密度").pack(side="left")
        entry=ttk.Entry(bar,width=9,textvariable=self.rho)
        entry.pack(side="left",padx=5)
        ttk.Label(bar,text="g/cm³").pack(side="left")
        entry.bind("<Return>",lambda _:self.assign(not self.table.selection()))
        self.all=ttk.Button(bar,text="应用到全部",command=lambda:self.assign(True))
        self.all.pack(side="right")
        self.some=ttk.Button(bar,text="应用到所选",command=lambda:self.assign(False))
        self.some.pack(side="right",padx=6)
        relief=ttk.Frame(page)
        relief.pack(side="bottom",fill="x",pady=(8,0))
        ttk.Checkbutton(relief,text="仅计算表格中所选实体",variable=self.selection_only,command=self.refresh).pack(anchor="w")
        tk.Label(relief,textvariable=self.note,anchor="nw",justify="left",bg="#edf5ff",fg="#133853",padx=10,
                 pady=7,font=("Sans",10),wraplength=int(app.scale_ui*758)).pack(fill="x",pady=(5,0))
        self.table=tree(page,(("name","实体",87),("mat","材料",110),("rho","密度 g/cm³",100),("v","体积 mm³",125),
                        ("m","质量 kg",110),("c","几何中心 X Y Z / mm",255)),app.scale_ui)
        for i in self.parts:
            self.table.insert("","end",iid=str(i))
            self.update_body(i)
        if selection:
            self.table.selection_set([str(i) for i in selection])
            self.table.see(str(min(selection)))
        self.table.bind("<<TreeviewSelect>>",self.refresh)
        self.table.bind("<Double-1>",self.reuse)
        warning="装配圆柱面超过显示上限，表中仅含已读到的孔壁。" if m.get("cylindersTruncated") else ""
        ttk.Label(hole_page,text=warning+"按几何面列出，阶梯孔的各段可能分列。此表不能判断孔的类型或总数。",
                  foreground="#556b84",wraplength=round(app.scale_ui*750)).pack(anchor="w",pady=(0,8))
        row=ttk.Frame(hole_page)
        row.pack(fill="x",pady=(0,6))
        self.plate_button=ttk.Button(row,text="选孔做安装板",style="Primary.TButton",command=self.mount)
        self.plate_button.pack(side="left")
        ttk.Label(row,text="按 Ctrl 选多行，同轴位置会自动合并。",foreground="#526783").pack(side="left",padx=8)
        self.holes=tree(hole_page,(("i","序号",55),("d","直径 mm",100),("h","轴向长度 mm",125),
              ("axis","轴向",65),("x","中心 X",130),("y","中心 Y",130),("z","中心 Z",130)),app.scale_ui)
        for i,c in enumerate(self.bores,1):
            self.holes.insert("","end",iid=str(i),values=(i,fmt(c["diameter"]),fmt(c["height"]),c["axis"],
                              *(fmt(x) for x in c["center"])))
        self.tabs.bind("<<NotebookTabChanged>>",self.refresh)
        self.refresh()
        self.grab_set()
        entry.focus_set()

    def mount(self):
        from mount_plate import PlateWindow
        rows=[self.bores[int(i)-1] for i in self.holes.selection()]
        if not rows or len(rows)>512 or any(r["axis"] not in ("X","Y","Z") for r in rows):
            self.message.set("请选择 1 至 512 行已知 X、Y 或 Z 轴向的圆孔。")
            return
        return PlateWindow(self.app,[dict(axis=c["axis"],point=c["center"],diameter=c["diameter"])
                                     for c in rows],properties=self)

    def update_body(self,i):
        p=self.parts[i]
        r=self.densities.get(i)
        self.table.item(str(i),values=(f"实体 {i}",self.materials.get(i,"—"),fmt(r) if r else "未填",
          fmt(p["volume"]),fmt(p["volume"]*r/1e6) if r and p["valid"] else "—",coordinates(p["center"])))

    def reuse(self,event):
        row=self.table.identify_row(event.y)
        if row and int(row) in self.densities:
            self.rho.set(fmt(self.densities[int(row)]))
            self.name.set(self.materials.get(int(row),""))

    def assign(self,all_parts):
        try:
            value=density_value(self.rho.get())
        except ValueError as e:
            self.message.set(str(e))
            return
        ids=list(self.parts) if all_parts else list(map(int,self.table.selection()))
        if not ids:
            self.message.set("先在表格中选择要赋予密度的实体，Ctrl 可多选。")
            return
        for i in ids:
            self.densities[i]=value
            self.materials[i]=" ".join(self.name.get().split())[:80]
            self.update_body(i)
        self.refresh()
        self.message.set(f"已给 {len(ids)} 个实体赋予密度。原模型未改动。")

    def ids(self):
        return sorted(map(int,self.table.selection())) if self.selection_only.get() else list(self.parts)

    def refresh(self,_=None):
        ids=self.ids()
        self.report=None
        if not ids:
            self.note.set("请选择要计算的实体。")
        elif any(i not in self.densities for i in ids):
            self.note.set(f"当前计算范围共 {len(ids)} 个实体，其中 {sum(i not in self.densities for i in ids)} 个还缺密度。"
                          "\n可先为全部实体设置同一密度，再按住 Ctrl 多选，分别调整。")
        else:
            try:
                self.report=mass_properties({i:self.parts[i] for i in ids},{i:self.densities[i] for i in ids})
                self.note.set(summary(self.report))
            except ValueError as e:
                self.note.set(str(e))
        bore_tab=self.tabs.index("current")==1
        valid=bool(self.bores) if bore_tab else bool(self.report)
        for w in (self.copy,self.save,self.ask_button):
            w.state(["!disabled" if valid else "disabled"])
        if bore_tab:
            self.message.set("表中显示整个模型的整圆孔壁。坐标与原实体一致，单位为 mm。")
        else:
            self.message.set("密度由你提供，结果仅在本窗口有效。可复制结果或导出表格。")

    def rows(self):
        if self.tabs.index("current")==1:
            yield ["序号","直径 mm","轴向长度 mm","轴向","中心 X mm","中心 Y mm","中心 Z mm"]
            for i,c in enumerate(self.bores,1):
                yield [i,c["diameter"],c["height"],c["axis"],*c["center"]]
            if self.metrics.get("cylindersTruncated"):
                yield ["圆柱面较多，本表不完整"]
            return
        if not self.report:
            return
        yield ["实体","材料","密度 g/cm³","体积 mm³","质量 kg","中心 X mm","中心 Y mm","中心 Z mm"]
        for i in self.ids():
            p=self.parts[i]
            yield [i,self.materials[i],self.densities[i],p["volume"],self.report["bodyMassKg"][i],*p["center"]]
        yield ["合计","","",self.report["volumeMm3"],self.report["massKg"],*self.report["centerMm"]]
        yield ["面积合计 mm²", self.report["areaMm2"]]
        yield ["重心惯量 kg·mm²","X","Y","Z"]
        for axis,row in zip("XYZ",self.report["inertiaKgMm2"]):
            yield [axis,*row]
        yield ["实体重叠区域按各自密度重复计入"]

    def export(self):
        try:
            path=write_table(self,"孔壁表" if self.tabs.index("current")==1 else "质量属性",self.rows())
            if path:
                self.message.set(f"已保存    {path.name}")
        except (ValueError,OSError) as e:
            self.message.set(str(e))

    def copy_report(self):
        content=self.note.get() if self.tabs.index("current")==0 else "\n".join(
            "\t".join(str(x) for x in row) for row in self.rows())
        self.clipboard_clear()
        self.clipboard_append(content)
        self.message.set("已复制到剪贴板。")

    def ask(self):
        if self.app.task or self.app.reader or not self.source.is_file():
            self.message.set("请先完成正在进行的操作，或重新打开原件。")
            return
        if self.tabs.index("current")==0:
            ids=self.ids()
            if len(ids)!=len(self.parts):
                self.message.set("当前只计算了部分实体。可从装配的“AI 读所选”单独提问。")
                return
            text="请用中文解释本机计算的质量属性，指出计算假设和需要我复核的输入。不要推测具体材料。\n"+self.note.get()
            if len(self.densities)<=24:
                text+="\n各实体输入密度 g/cm³    "+"，".join(f"{i} 号 {fmt(r)}" for i,r in self.densities.items())
        else:
            text="请根据整个 STEP 模型的几何摘要，按轴向和直径整理整圆孔壁。分段孔壁不要算成多个孔。标明哪些信息无法确定。"
        self.destroy()
        reader=self.app.ask_drawing(model=self.source)
        if reader:
            reader.fill(text)

