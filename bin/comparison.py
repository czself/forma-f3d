"""在同一坐标系对比两个 STEP 单件。尺寸取自实体，三角网格仅用于显示差异。"""

from array import array
import csv
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, ttk

NAMES = {"added":"新增", "removed":"切除", "common":"共有"}
COLORS = {"added":"#0b896b", "removed":"#c74721", "common":"#526783"}
MATERIALS = {"added":[.02,.57,.33,1.], "removed":[1.,.16,.055,1.], "common":[.4,.56,.72,.24]}
TOOL=Path(__file__).with_name("step-tool")


def meshed_points(path):
    """Read bounded binary STL. Convert CAD mm Z-up to glTF metres Y-up."""
    size = path.stat().st_size
    if not 134<=size<=32*1024*1024:
        raise ValueError("差异模型较大，请选择更小的零件。")
    blob=path.read_bytes()
    count, = struct.unpack_from("<I",blob,80)
    if count*50+84!=len(blob):
        raise ValueError("无法读取差异网格。")
    points=array("f")
    for tri in struct.iter_unpack("<12x9f2x",memoryview(blob)[84:]):
        for offset in (0,3,6):
            x,y,z=tri[offset:offset+3]
            points.extend((x/1000,z/1000,-y/1000))
    coordinates=[points[k::3] for k in range(3)]
    low,high=list(map(min,coordinates)),list(map(max,coordinates))
    if not all(map(math.isfinite,low+high)):
        raise ValueError("差异网格含无效坐标。")
    if sys.byteorder!="little":
        points.byteswap()
    return points.tobytes(),low,high


def write_glb(path, layers):
    """Use non-indexed triangles for flat shading. Geometry never leaves the comparison directory."""
    document = {"asset":{"version":"2.0"}, "scene":0, "nodes":[], "meshes":[], "materials":[],
                "accessors":[], "bufferViews":[], "scenes":[{"nodes":list(range(len(layers)))}]}
    payload=bytearray()
    for i,(name,(data,low,high)) in enumerate(layers.items()):
        document["nodes"].append({"mesh":i,"name":name})
        document["meshes"].append({"primitives":[{"attributes":{"POSITION":i},"material":i}]})
        document["materials"].append({
            "pbrMetallicRoughness":{"baseColorFactor":MATERIALS[name],"metallicFactor":0.,"roughnessFactor":.65},
            "alphaMode":"BLEND" if name=="common" and len(layers)>1 else "OPAQUE",
            "doubleSided":True})
        document["accessors"].append({"bufferView":i,"count":len(data)//12,"componentType":5126,
                                      "type":"VEC3","min":low,"max":high})
        document["bufferViews"].append({"buffer":0,"byteOffset":len(payload),"byteLength":len(data),"target":34962})
        payload.extend(data)
    document["buffers"]=[{"byteLength":len(payload)}]
    header=json.dumps(document,separators=(",",":"),allow_nan=False).encode()
    header+=b" "*(-len(header)%4)
    with path.open("xb") as out:
        out.write(struct.pack("<4sIII4s",b"glTF",2,28+len(header)+len(payload),len(header),b"JSON"))
        out.write(header)
        out.write(struct.pack("<I4s",len(payload),b"BIN\0"))
        out.write(payload)


def compare(before,after,folder):
    for source in (before,after):
        if source.suffix.lower() not in (".step",".stp") or not source.is_file() or source.stat().st_size>100*1024*1024:
            raise ValueError("请选择 100 MB 以内的 STEP 单件。")
    folder.mkdir()
    env={k:os.environ[k] for k in ("HOME","PATH","LANG") if k in os.environ}
    run=subprocess.run([TOOL,"compare",before,after,folder],capture_output=True,text=True,timeout=85,env=env)
    if run.returncode:
        raise ValueError(run.stderr[:300].strip() or "未能完成实体对比。")
    data=json.loads(run.stdout)
    layers={k:meshed_points(folder/(k+".stl")) for k in NAMES if data[k]["bodies"]}
    write_glb(folder/"compare.glb",layers)
    if "common" in layers and len(layers)>1:
        del layers["common"]
        write_glb(folder/"changes.glb",layers)
    for name in NAMES:
        (folder/(name+".stl")).unlink(missing_ok=True)
    return data


def numbers(values):
    return " × ".join(f"{n:.6g}" for n in values)


def report(data):
    lines=["按原始坐标对比 STEP 单件，单位 mm，体积 mm³。"]
    for key,label in (("before","旧版"),("after","新版")):
        lines.append(f"{label}外形 {numbers(data[key]['size'])}，体积 {data[key]['volume']:.9g}")
    for key in NAMES:
        lines.append(f"{NAMES[key]} {data[key]['bodies']} 处，体积 {data[key]['volume']:.9g}")
    lines.append(f"净变化 {data['net']:+.9g} mm³")
    if data["unchanged"]:
        lines.append("按当前精度未发现实体差异。")
    return "\n".join(lines)


def rows(data):
    yield ["类型","序号","体积 mm³","X 起点","Y 起点","Z 起点","X 终点","Y 终点","Z 终点","长 X","宽 Y","高 Z"]
    for key,label in (("before","旧版"),("after","新版")):
        b=data[key]
        yield [label,"",b["volume"],*b["min"],*b["max"],*b["size"]]
    for name,label in NAMES.items():
        layer=data[name]
        yield [label+"合计",layer["bodies"],layer["volume"]]
        for i,region in enumerate(layer["regions"],1):
            yield [label,i,region["volume"],*region["min"],*region["max"],*region["size"]]
    yield ["净变化","",data["net"]]


class Comparison(ttk.Frame):
    def __init__(self,app,display,before,after,folder,data):
        super().__init__(app.side,padding=(14,12))
        self.app,self.display,self.before,self.after=app,display,before,after
        self.folder,self.data,self.previous_mode=folder,data,app.mode
        self.wrap=round(294*app.scale_ui)
        ttk.Label(self,text="版本对比",style="Heading.TLabel").pack(anchor="w")
        for label,path,key in (("旧版",before,"before"),("新版",after,"after")):
            name=path.parent.name if path.name=="model.step" else path.name
            src=app.sw_files.get(path)
            if src:
                name=src[0].name
            name=name if len(name)<=29 else name[:13]+"…"+name[-14:]
            ttk.Label(self,text=label+"    "+name,foreground="#526783",font=("Sans",9),
                      wraplength=self.wrap).pack(anchor="w",pady=(7,1))
            ttk.Label(self,text=numbers(data[key]["size"])+" mm").pack(anchor="w")
        ttk.Separator(self).pack(fill="x",pady=10)
        for key,label in NAMES.items():
            item=data[key]
            row=ttk.Frame(self)
            row.pack(fill="x",pady=2)
            ttk.Label(row,text=f"■  {label}   {item['bodies']} 处",foreground=COLORS[key],
                      font=("Sans",10,"bold")).pack(side="left")
            ttk.Label(row,text=f"{item['volume']:,.6g} mm³").pack(side="right")
        net="未发现实体差异" if data["unchanged"] else f"体积净变化    {data['net']:+,.6g} mm³"
        tk.Label(self,text=net,bg="#eaf3ff",fg="#142641",font=("Sans",10,"bold"),
                 padx=10,pady=8).pack(fill="x",pady=(8,9))
        footer=ttk.Frame(self)
        footer.pack(side="bottom",fill="x")
        self.note=tk.StringVar()
        ttk.Label(footer,textvariable=self.note,foreground="#526783",wraplength=self.wrap).pack(
                  anchor="w",fill="x",pady=6)
        ttk.Button(footer,text="AI 解读差异",style="Primary.TButton",command=self.explain).pack(fill="x",pady=4)
        row=ttk.Frame(footer)
        row.pack(fill="x")
        ttk.Button(row,text="复制摘要",command=self.copy,width=-5).pack(side="left",expand=True,fill="x")
        ttk.Button(row,text="导出 CSV",command=self.csv,width=-5).pack(side="right",expand=True,fill="x",padx=(4,0))
        table=ttk.Frame(self)
        table.pack(fill="both",expand=True)
        self.tree=tree=ttk.Treeview(table,columns=("kind","shape"),height=4,show="headings",selectmode="browse")
        tree.heading("kind",text="区域")
        tree.heading("shape",text="外形 X × Y × Z  (mm)")
        tree.column("kind",width=round(78*app.scale_ui),minwidth=46)
        tree.column("shape",width=round(198*app.scale_ui),minwidth=90)
        scroll=ttk.Scrollbar(table,command=tree.yview)
        scroll.pack(side="right",fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left",expand=True,fill="both")
        self.details={}
        for name in ("added","removed"):
            tree.tag_configure(name,foreground=COLORS[name])
            for i,reg in enumerate(data[name]["regions"],1):
                iid=tree.insert("","end",values=(NAMES[name]+" "+str(i),numbers(reg["size"])),tags=(name,))
                self.details[iid]=reg
        tree.bind("<<TreeviewSelect>>",self.selected)
        note="按原始坐标比较。位置或朝向不同也会显示为差异。"
        if any(data[k]["bodies"]>len(data[k]["regions"]) for k in NAMES):
            note+=" 每类最多列出 100 处明细。"
        if data["common"]["bodies"]==0:
            note="两件没有重叠体积，请核对坐标系和位置。"
        self.note.set(note)

    def start(self):
        app=self.app
        actions=[("返回模型",self.back),("叠加对比",lambda:self.view("compare.glb"))]
        if (self.folder/"changes.glb").is_file():
            actions.append(("只看变化",lambda:self.view("changes.glb")))
        actions.extend([("旧版",lambda:self.view(self.before)),("新版",lambda:self.view(self.after)),
                        ("换旧版",lambda:app.choose_compare(self.display,self.after))])
        for label,key in [("正视","1"),("右视","3"),("俯视","7"),("轴测","9"),("正交","5"),("边线","e"),
                          ("剖切","c"),("−","bracketleft"),("+","bracketright"),("复位","Return")]:
            actions.append((label,lambda k=key:app.viewport.key(k)))
        app.switch(app.mode,app.viewport,actions)
        app.comparison=self
        for widget in app.side.pack_slaves():
            widget.pack_forget()
        app.side.configure(width=round(330*app.scale_ui))
        app.side.pack(side="left",fill="y",before=app.stage)
        self.pack(fill="both",expand=True)
        self.view("compare.glb")

    def selected(self,_=None):
        picked=self.tree.selection()
        if picked:
            item=self.details[picked[0]]
            xyz="   ".join(f"{k} {a:g} ~ {b:g}" for k,a,b in zip("XYZ",item["min"],item["max"]))
            self.note.set(f"{xyz}\n体积 {item['volume']:.7g} mm³")

    def view(self,which):
        if self.app.reader:
            self.app.reader.close()
        target=self.folder/which if isinstance(which,str) else which
        text=("只看变化" if which=="changes.glb" else "叠加对比") if isinstance(which,str) else (
            "旧版" if which==self.before else "新版")
        self.app.viewport.open(target)
        hint="绿色为新增，橙色为切除，灰色为共有" if isinstance(which,str) else "显示原始 STEP 单件"
        self.app.status.set(f"{text}    {hint}    左键旋转    滚轮缩放")

    def copy(self):
        self.app.clipboard_clear()
        self.app.clipboard_append(report(self.data))
        self.app.status.set("已复制版本对比摘要。")

    def csv(self):
        name=filedialog.asksaveasfilename(parent=self.app,title="导出对比明细",initialfile="版本对比.csv",
                                         defaultextension=".csv",filetypes=[("差异明细","*.csv")])
        if name:
            try:
                target=Path(name)
                if target.suffix.lower()!=".csv":
                    raise ValueError("请使用 .csv 扩展名。")
                with target.open("w",encoding="utf-8-sig",newline="") as file:
                    csv.writer(file).writerows(rows(self.data))
                self.app.status.set(f"对比明细已导出    {target.name}")
            except (OSError,ValueError) as exc:
                self.app.error(f"导出失败\n{exc}")

    def explain(self):
        self.app.ask_drawing(model=self.after,differences=self.data)

    def back(self):
        self.app.show_model(self.display,self.previous_mode)


if __name__=="__main__":
    try:
        print(json.dumps(compare(*(Path(p) for p in sys.argv[1:]))))
    except subprocess.TimeoutExpired:
        sys.exit("对比较慢，请先在“部件”中单独导出所需的零件。")
    except (ValueError,OSError,KeyError,TypeError,struct.error) as exc:
        sys.exit(str(exc)[:280])
