"""多实体查看器。只改变显示副本，测量、导出及后续设计均从原始 STEP 开始。"""

import csv
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import filedialog, ttk

from clearances import ClearanceDialog, LABEL
from mesh_scene import text_field

TOOL = Path(__file__).with_name("step-tool")
_WORDS = {
    "front":"前", "rear":"后", "outer":"外", "inner":"内", "left":"左", "right":"右",
    "back":"靠背", "seat":"座", "top":"顶", "bottom":"底", "middle":"中", "lower":"下",
    "upper":"上", "base":"底座", "apron":"横撑", "leg":"腿", "cushion":"垫", "crest":"顶梁",
    "post":"立柱", "support":"支撑", "slat":"板条", "plate":"板", "shaft":"轴", "hub":"轮毂",
    "flange":"法兰", "rod":"杆", "washer":"垫圈", "cap":"盖", "cover":"盖", "box":"盒",
    "block":"块", "spacer":"隔套", "ring":"环", "pin":"销", "pad":"垫块", "disk":"圆盘",
    "lid":"盖", "table":"桌", "tabletop":"桌面", "panel":"面板", "body":"主体", "bracket":"支架",
    "beam":"梁", "rail":"横梁", "handle":"手柄", "shelf":"层板", "bolt":"螺栓", "nut":"螺母",
}


def part_label(name):
    tokens = name.lower().split("_")
    return "".join(_WORDS.get(t, t) for t in tokens) if all(t.isdigit() or t in _WORDS for t in tokens) else name


def size_label(info):
    return " × ".join(f"{x:.5g}" for x in info["size"])


def displacement(box, info, index, count, amount):
    delta = [amount*(info["min"][i]+info["max"][i]-box["min"][i]-box["max"][i])/2 for i in range(3)]
    if sum(d*d for d in delta) < 1e-12:
        delta = [0, 0, amount*box["size"][2]*(index-1)/count]
    return delta


class ColoredScene:
    """仅在 Forma GLB 的各个根节点和 STEP 实体一一对应时才复用材质。"""

    def __init__(self, path, bodies):
        if path.stat().st_size > 64*1024*1024 or len(bodies) > 500:
            raise ValueError("场景过大")
        packed = path.read_bytes()
        magic, version, length, n, kind = struct.unpack_from("<4sIII4s", packed)
        if (magic, version, length, kind) != (b"glTF", 2, len(packed), b"JSON") or n > 8*1024*1024:
            raise ValueError("GLB 格式不匹配")
        self.doc = doc = json.loads(packed[20:20+n])
        self.tail = packed[20+n:]
        count = len(bodies)
        if (len(doc["scenes"]) != 1 or len(doc["nodes"]) != count or
                doc["scenes"][0]["nodes"] != list(range(count)) or "animations" in doc or
                any("uri" in buf for buf in doc["buffers"] + doc.get("images", []))):
            raise ValueError("场景结构与实体不一致")
        self.nodes, self.names = {}, {}
        for node in doc["nodes"]:
            if set(node)-{"name","mesh","translation","scale"} or not re.fullmatch(r"[a-zA-Z][a-zA-Z_0-9]{0,79}", node["name"]):
                raise ValueError("需要简单的根节点")
            primitives = doc["meshes"][node["mesh"]]["primitives"]
            if len(primitives) != 1:
                raise ValueError("需要单个网格")
            a = doc["accessors"][primitives[0]["attributes"]["POSITION"]]
            # GLB 为米制 Y 向上，工程坐标为毫米制 Z 向上。
            scale=node.get("scale",[1,1,1])
            pos=node.get("translation",[0,0,0])
            if len(pos)!=3 or len(scale)!=3 or min(scale)<=0:
                raise ValueError("需要正比例缩放")
            lo,hi=([v*s+d for v,s,d in zip(a[key],scale,pos)] for key in ("min","max"))
            bounds = [v*1000 for v in (lo[0], -hi[2], lo[1], hi[0], -lo[2], hi[1])]
            matches = [i for i, b in bodies.items() if all(abs(u-v) < .025 for u, v in zip(bounds,b["min"]+b["max"]))]
            if len(matches) != 1 or matches[0] in self.nodes or node["name"] in self.names.values():
                raise ValueError("无法唯一匹配实体")
            self.nodes[matches[0]] = node
            self.names[matches[0]] = node["name"]

    @classmethod
    def match(cls, path, bodies):
        try:
            return cls(path, bodies)
        except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError, RecursionError, struct.error):
            return None

    def render(self, target, offsets):
        visible = []
        for index, (x, y, z) in offsets.items():
            node=self.nodes[index]
            translated=[a+b for a,b in zip(node.get("translation",[0,0,0]), (x/1000,z/1000,-y/1000))]
            visible.append(dict(node, translation=translated))
        doc = dict(self.doc, nodes=visible, scenes=[dict(nodes=list(range(len(visible))))])
        header = json.dumps(doc, separators=(",",":"), allow_nan=False).encode()
        header += b" "*(-len(header) % 4)
        with target.open("wb") as out:
            out.write(struct.pack("<4sIII4s", b"glTF", 2, 20+len(header)+len(self.tail), len(header), b"JSON"))
            out.write(header)
            out.write(self.tail)


def write_list(file, bodies, names):
    with file.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["编号", "部件", "名称", "X 尺寸 (mm)", "Y 尺寸 (mm)", "Z 尺寸 (mm)", "体积 (mm³)", "有效"])
        for i, body in bodies.items():
            writer.writerow([i, text_field(part_label(names[i])), text_field(names[i]), *body["size"], body["volume"], "是" if body["valid"] else "否"])


class AssemblyPanel(ttk.Frame):
    def __init__(self, app, path, step, record):
        super().__init__(app.side, padding=(12, 10))
        self.app, self.path, self.step = app, path, step
        self.selection_note=None
        self.body_edit=None
        self.study=None
        from pair_data import source_record
        try:
            self.stamp=source_record(step)
        except (OSError,ValueError):
            self.stamp=None
        self.picker=None
        self.record=record
        self.scratch = tempfile.TemporaryDirectory(prefix="forma-parts-")
        self.root = Path(self.scratch.name)
        self.bodies = {i:record["parts"][f"实体 {i}"] for i in range(1,record["metrics"]["bodies"]+1)}
        self.box = record["metrics"]
        self.visible = set(self.bodies)
        self.amount = 0
        self.proc = self.timer = self.log = None
        self.preview = None
        self.scene = ColoredScene.match(path, self.bodies) if path.suffix.lower()==".glb" else None
        self.names = self.scene.names if self.scene else {i:f"实体 {i}" for i in self.bodies}
        self.sizes = {i:size_label(b) for i,b in self.bodies.items()}
        self.note, self.info = tk.StringVar(), tk.StringVar()
        self.title = tk.StringVar()
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 4))
        ttk.Label(top, textvariable=self.title, style="Heading.TLabel").pack(side="left")
        ttk.Button(top, text="返回", width=-4, command=self.close).pack(side="right")
        ttk.Label(self, text="双击单独看，按住 Ctrl 可多选", foreground="#526783").pack(anchor="w", pady=(0,6))
        footer = ttk.Frame(self)
        footer.pack(side="bottom",fill="x")
        wrap = round(320*app.scale_ui)
        ttk.Label(footer, textvariable=self.info, wraplength=wrap, foreground="#526783").pack(anchor="w", pady=(6,4))
        actions = ttk.Frame(footer)
        actions.pack(fill="x")
        self.buttons = {}
        for row, entries in enumerate([
            [("仅看所选", self.isolate), ("隐藏所选", self.hide), ("全部显示", self.reset)],
            [("爆炸视图", self.explode), ("测距 / 干涉", self.measure), ("批量干涉",self.check_all)],
            [("导出所选 STEP", self.export), ("部件清单 CSV", self.csv)],
            [("修改并放回",self.edit_body),("AI 修改所选部件" if self.scene else "AI 单独加工所选实体", self.ask_ai)],
            [("AI 读所选", self.ask_selection), ("单独打开", self.open_selection),
             ("质量属性",lambda:self.app.properties(self.record,self.step,self.selection()))],
        ]):
            for col, (label, command) in enumerate(entries):
                width = 6//len(entries)
                button = ttk.Button(actions, text=label, command=command, width=-3,
                                    style="Primary.TButton" if row==3 and col==0 else "TButton")
                button.grid(row=row, column=col*width, columnspan=width, sticky="ew", padx=2,pady=3)
                self.buttons[label] = button
        if not self.scene:
            self.buttons["AI 单独加工所选实体"].configure(text="AI 单独加工")
        details=ttk.Button(top,text="元件资料",width=-4,command=lambda:app.show_library(part=True))
        details.pack(side="right",padx=4)
        self.buttons["元件资料"]=details
        for i in range(6):
            actions.columnconfigure(i,weight=1,uniform="parts")
        tk.Label(footer,textvariable=self.note,bg="#edf4ff",fg="#184785",justify="left",anchor="w",height=3,
                 padx=7,wraplength=wrap-16).pack(fill="x",pady=(5,0))
        table = ttk.Frame(self)
        table.pack(fill="both",expand=True)
        self.tree = tree = ttk.Treeview(table, columns=("show","label","size"),show="headings",
                                        height=8, selectmode="extended")
        scroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
        scroll.pack(side="right",fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(fill="both",expand=True)
        for key,label,width in (("show","显示",44),("label","部件",114),("size","尺寸 (mm)",145)):
            tree.heading(key,text=label)
            tree.column(key, width=round(width*app.scale_ui),minwidth=35,anchor="center" if key=="show" else "w")
        tree.tag_configure("hidden", foreground="#8494a9")
        for i in self.bodies:
            tree.insert("", "end", iid=str(i))
        tree.bind("<<TreeviewSelect>>", self.selected)
        tree.bind("<Double-Button-1>", self.double)
        tree.bind("<Return>", lambda _:self.isolate())
        tree.bind("<Escape>", lambda _:self.picker.clear() if self.picker else self.close())
        tree.bind("<Button-3>",self.menu)
        tree.bind("<Delete>",lambda _:self.hide())
        tree.bind("h",lambda _:self.hide())
        tree.bind("f",lambda _:self.picker.send("fit") if self.picker else None)
        self.compact(self.app.ui.simple and self.app.mode=="view")
        self.update_list()
        self.note.set("测距和导出均按原始位置计算，爆炸视图只影响显示。")
        tree.selection_set("1")
        self.selected()

    def compact(self,small):
        for key,button in self.buttons.items():
            if key.startswith(("AI 单独","AI 修改","修改并放回","导出所选 STEP","部件清单 CSV")):
                if small:
                    button.grid_remove()
                else:
                    button.grid()

    def start_picker(self):
        from step_picker import StepPicker
        try:
            self.picker=StepPicker(self)
            self.picker.start()
        except (OSError,TypeError,ValueError):
            if self.picker:
                self.picker.fail("可在列表中双击查看。")
            else:
                self.note.set("点选视图暂不可用，请在列表中选择。")

    def menu(self,event=None,at=None):
        row=self.tree.identify_row(event.y) if event else None
        if row and row not in self.tree.selection():
            self.tree.selection_set(row)
        if getattr(self,"popup",None):
            self.popup.destroy()
        self.popup=choices=tk.Menu(self,tearoff=False,font=("Sans",10))
        count=len(self.selection())
        if self.picker:
            choices.add_command(label="框选部件",command=self.picker.box_select,accelerator="Shift + 拖动")
            choices.add_command(label="定位所选",command=lambda:self.picker.send("fit"),state="normal" if count else "disabled")
            choices.add_command(label="淡化其他",command=self.picker.fade)
            if len(self.bodies)>1:
                choices.add_command(label="运动检查",command=self.motion)
            choices.add_separator()
        for text,fn in (("单独看",self.isolate),("单独打开",self.open_selection),
                        ("元件资料",lambda:self.app.show_library(part=True)),
                        ("隐藏",self.hide),("显示全部",self.reset),("修改并放回",self.edit_body),("加入装配",self.assemble_selected),
                        ("导出所选 STEP",self.export),("AI 读所选",self.ask_selection)):
            enabled=text=="显示全部" or (count==1 if text in ("修改并放回","元件资料") else bool(count))
            choices.add_command(label=text,command=fn,state="normal" if enabled else "disabled")
        try:
            choices.tk_popup(*(at or (event.x_root,event.y_root)))
        finally:
            choices.grab_release()
        return "break"

    def motion(self):
        if self.study:
            self.study.lift()
            return self.study
        if len(self.bodies)<2 or not self.stamp or not self.box.get("valid"):
            self.note.set("运动检查需要至少两个有效的 STEP 实体。")
            return
        if not self.picker or not self.picker.window:
            self.note.set("请等部件点选视图加载完成。")
            return
        from motion_study import Study
        self.study=Study(self)
        return self.study

    def edit_body(self):
        if self.proc or self.app.task or self.app.reader:
            self.note.set("请先完成当前任务，或返回关闭问答。")
            return
        if self.body_edit:
            self.body_edit.lift()
            return
        ids=self.selection()
        if len(ids)!=1:
            self.note.set("请先选中一个实体。")
            return
        if not self.stamp or not self.box.get("valid"):
            self.note.set("只支持有效的 STEP 实体。")
            return
        from body_edit import BodyEdit
        from pair_data import checked
        try:
            checked(self.stamp)
        except (ValueError,OSError):
            self.note.set("原文件已变化，请重新打开。")
            return
        ident=next(iter(ids))
        def launch(source):
            self.body_edit=BodyEdit(self,ident,source)
            self.note.set("原装配保留在本机。修改后的整份 STEP 需另存。")
        self.extract(ids,0,launch)

    def assemble_selected(self):
        ids=sorted(self.selection())
        if self.app.task or self.proc:
            self.note.set("请先完成当前操作。")
            return
        def open_layout(path):
            label = part_label(self.names[ids[0]]) if len(ids)==1 else f"已选 {len(ids)} 个实体"
            self.app.start_layout(source=path, label=label)
        self.extract(ids,0,open_layout)

    def selection(self):
        return {int(i) for i in self.tree.selection()}

    def selected(self, event=None):
        ids = self.selection()
        if len(ids)==1:
            i = next(iter(ids))
            self.info.set(f"{part_label(self.names[i])}    {self.sizes[i]} mm\n"
                          f"体积 {self.bodies[i]['volume']:,.2f} mm³")
        elif ids:
            volume = sum(self.bodies[i]["volume"] for i in ids)
            self.info.set(f"选中 {len(ids)} 个部件\n体积合计 {volume:,.2f} mm³")
        else:
            self.info.set("请选择部件\n可按住 Ctrl 选择两个部件测距")
        if self.picker:
            self.picker.push()
        self.buttons["元件资料"].state(["!disabled" if len(ids)==1 else "disabled"])
        self.buttons["修改并放回"].state(["!disabled" if len(ids)==1 and self.stamp and self.box.get("valid") else "disabled"])
        self.buttons["测距 / 干涉"].state(["!disabled" if len(ids)==2 else "disabled"])

    def update_list(self):
        self.title.set(f"部件   {len(self.visible)} / {len(self.bodies)}")
        for i in self.bodies:
            show = i in self.visible
            self.tree.item(str(i),values=("●" if show else "—",part_label(self.names[i]),self.sizes[i]),
                           tags=() if show else ("hidden",))
        self.buttons["爆炸视图"].configure(text="复原位置" if self.amount else "爆炸视图")

    def double(self,event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.isolate()
        return "break"

    def hide(self):
        self.display(self.visible-self.selection(),self.amount)

    def isolate(self):
        self.display(self.selection(),0)

    def reset(self):
        self.display(set(self.bodies),0)

    def explode(self):
        self.display(self.visible,0 if self.amount else .75)

    def display(self,ids,amount):
        if self.proc:
            self.note.set("正在处理，请稍候。")
            return
        if not ids:
            self.note.set("请至少保留一个可见部件。")
            return
        if self.visible == ids and self.amount == amount:
            return
        if self.picker:
            self.picker.update_visible(ids,amount)
            return
        def commit(target):
            previous = self.preview
            self.visible, self.amount = ids, amount
            self.update_list()
            self.app.viewport.open(target)
            self.preview = target if target != self.path else None
            if previous:
                previous.unlink(missing_ok=True)
            self.note.set("已按部件中心分开展示，测距按原装配位置计算。" if amount else
                          f"当前显示 {len(ids)} 个部件。点击“全部显示”可复原。")
        if len(ids)==len(self.bodies) and not amount:
            commit(self.path)
        elif self.scene:
            target = self.root/f"{time.monotonic_ns()}.glb"
            offsets = {i:displacement(self.box, self.bodies[i],i,len(self.bodies),amount) for i in sorted(ids)}
            try:
                self.scene.render(target, offsets)
                commit(target)
            except (OSError, ValueError) as exc:
                self.note.set(f"无法生成视图。{exc}")
        else:
            self.extract(ids,amount,commit)

    def check_all(self):
        if self.proc or self.app.task or self.app.reader:
            self.note.set("请先完成当前任务。")
            return
        return ClearanceDialog(self)

    def run(self, args, data, complete):
        if self.proc:
            self.note.set("正在处理，请稍候。")
            return
        try:
            env = os.environ.copy()
            for key in ("OPENAI_API_KEY", "FORMA_AI_COMMAND"):
                env.pop(key,None)
            self.log = tempfile.TemporaryFile()
            with tempfile.TemporaryFile() as spec:
                spec.write(json.dumps(data).encode())
                spec.seek(0)
                self.proc = subprocess.Popen([TOOL,*args], stdin=spec, stdout=self.log,
                                             stderr=subprocess.STDOUT,env=env)
        except OSError as exc:
            self.stop()
            self.note.set(f"无法启动实体计算。{exc}")
            return
        start = time.monotonic()
        self.note.set("正在按原始几何计算…")
        def poll():
            self.timer = None
            if self.proc.poll() is None:
                if time.monotonic() - start >= 70:
                    self.stop()
                    self.note.set("计算超时，请减少部件数量或简化形状。")
                else:
                    self.timer = self.after(80,poll)
                return
            self.log.seek(0)
            output = self.log.read(1024*1024).decode(errors="replace").strip()
            failed = self.proc.returncode
            self.stop()
            if failed:
                self.note.set(output[:110] or "实体计算失败，请检查文件。")
                return
            try:
                complete(json.loads(output))
            except (KeyError, TypeError, OSError, ValueError) as exc:
                self.note.set(f"处理失败。{exc}")
        poll()

    def extract(self, ids, amount, callback):
        if not ids:
            self.note.set("请先选择部件。")
            return
        output = self.root/f"{time.monotonic_ns()}.step"
        def done(result):
            if result["bodies"] != len(ids):
                raise ValueError("提取的实体数量与选择不一致。")
            callback(output)
        self.run(["select",self.step,output],{"ids":sorted(ids),"explode":amount},done)

    def ask_selection(self,evidence=None):
        ids=sorted(self.selection())
        if self.app.task or self.app.reader:
            self.note.set("请先完成当前任务或关闭问答。")
            return
        def ready(path):
            self.note.set(f"只附这 {len(ids)} 个实体的几何摘要，提问前请核对。")
            reader=self.app.ask_drawing(model=path,selection=ids)
            if reader and evidence:
                label=LABEL[evidence["status"]]
                if evidence["status"]=="unknown":
                    text="本机未能计算这两个实体的间距。请说明还需要哪些几何信息，不能判断时标明不确定。"
                else:
                    text=(f"本机按原始位置计算，状态为{label}，间距 {evidence['distance']} mm，"
                          f"干涉体积 {evidence['overlap']} mm³。请结合这两个实体解释结果，注明仅凭摘要无法确定之处。")
                reader.fill(text)
        self.extract(ids,0,ready)

    def open_selection(self):
        ids=self.selection()
        def window(path):
            # Child inherits a read descriptor. Parent can delete the temporary STEP at any time.
            script=Path(__file__).resolve().with_name("forma-f3d-studio.py")
            with path.open("rb") as stream:
                process=subprocess.Popen([sys.executable,script,"--step-stdin",f"所选部件-{len(ids)}.step"],
                                         stdin=stream,start_new_session=True)
            self.app.browser._watch(process,"部件独立窗口")
            self.note.set(f"正在单独打开 {len(ids)} 个实体。新窗口内可以另存 STEP。")
        self.extract(ids,0,window)

    def measure(self):
        ids = sorted(self.selection())
        if len(ids)!=2:
            self.note.set("按住 Ctrl 选择两个不同部件。")
            return
        if not all(self.bodies[i]["valid"] for i in ids):
            self.note.set("选中的实体未通过几何检查，无法可靠测量。")
            return
        def done(result):
            distance, volume = result["distance"], result["overlap"]
            title = f"{part_label(self.names[ids[0]])} ↔ {part_label(self.names[ids[1]])}"
            if volume>0:
                label = f"发生干涉    重叠体积 {volume:,.6g} mm³"
            elif distance<=1e-6:
                label = "相互接触    未测出体积干涉"
            else:
                label = f"最小间距 {distance:,.6g} mm    无干涉"
            self.note.set(f"{title}\n{label}")
            self.app.status.set(f"{title}    {label}    按原始装配位置计算")
        self.run(["distance",self.step],ids,done)

    def export(self):
        ids = self.selection()
        if not ids:
            self.note.set("请先选择部件。")
            return
        name = filedialog.asksaveasfilename(parent=self.app,title="导出原始位置的所选实体",
            initialfile=f"所选部件-{len(ids)}.step", defaultextension=".step", filetypes=[("STEP 实体","*.step *.stp")])
        if not name:
            return
        target = Path(name)
        if os.path.lexists(target) or target.suffix.lower() not in (".step",".stp"):
            self.note.set("请选择新的 STEP 文件，保留原模型。")
            return
        def done(path):
            from layout_model import export
            export(path,target)
            path.unlink()
            self.note.set(f"已按原始位置导出 {len(ids)} 个实体。\n{target.name}")
        self.extract(ids,0,done)

    def csv(self):
        name = filedialog.asksaveasfilename(parent=self.app, title="导出全部部件清单",
            initialfile="部件清单.csv", defaultextension=".csv",filetypes=[("部件清单","*.csv")])
        if name:
            target = Path(name).resolve()
            if target.suffix.lower() != ".csv":
                self.note.set("请使用 .csv 扩展名。")
                return
            try:
                write_list(target,self.bodies,self.names)
                self.note.set(f"已导出 {len(self.bodies)} 条部件信息。\n{target.name}")
            except OSError as exc:
                self.note.set(f"导出失败。{exc}")

    def ask_ai(self):
        ids = sorted(self.selection())
        if self.proc or self.app.task:
            self.note.set("请等待当前任务完成。")
            return
        if not ids or (not self.scene and len(ids)!=1):
            self.note.set("请先选中要单独加工的一个实体。" if not self.scene else "请先选中部件。")
            return
        if self.scene:
            note=self.selection_note
            self.app.focus_parts(self.path.parent,[self.names[i] for i in ids])
            if note and self.app.targets and not self.app.assembly:
                self.app.prompt.insert("1.0",note+"\n")
                self.app.prompt.mark_set("insert","end-1c")
                self.app.prompt.see("end")
            return
        def edit(source):
            copy = Path(self.app.reference_dir.name)/f"实体-{ids[0]}-{time.monotonic_ns()}.step"
            shutil.copyfile(source,copy)
            self.close()
            note = f"从装配体中单独提取了实体 {ids[0]}，只加工这个实体。\n{self.selection_note}" if self.selection_note else None
            self.app.inspect_source(copy,"edit",selection=note)
        self.extract(ids,0,edit)

    def stop(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            self.proc = None
        if self.log:
            self.log.close()
            self.log = None

    def close(self, restore=True):
        if self.study:
            self.study.close()
        if self.body_edit:
            self.body_edit.close(force=True)
        self.stop()
        if self.picker:
            self.picker.shutdown()
            self.picker = None
        self.app.assembly = None
        if restore:
            self.app.show_model(self.path, self.app.mode)
        self.destroy()
        self.scratch.cleanup()
