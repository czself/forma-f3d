"""独立的配合草稿。选面、计算与回读均成功后才允许确认。"""

import copy
import json
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk

import layout_extra as extra
import layout_model as model
import mate_rules as rules
from geometry_job import Job
from layout_extra_ui import Dialog, INK, MUTED
from mesh_channel import MeshChannel
from viewport import Viewport


def short(value):
    return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value) >= .00005 else "0"


def coords(point):
    return ", ".join(short(n) for n in point)


def axis_name(face):
    for axis, value in zip("XYZ", face["axis"]):
        if abs(value) >= .999999:
            return ("+" if value > 0 else "−") + axis
    return "斜向"


def face_label(face):
    if face["kind"] == "plane":
        kind = f"平面 {axis_name(face)}"
    else:
        side = "孔" if face["inner"] else "外圆"
        if face["arc"] < 359.99:
            side = "内弧" if face["inner"] else "外弧"
        kind = f"{side} Ø{short(face['diameter'])}  {axis_name(face)}"
    return f"#{face['id']}   {kind}    中心 ({coords(face['center'])})"


def choices(faces, kind, moving):
    """Start with broad, opposing mounting faces and actual bores, not fillets."""
    def priority(face):
        if face["kind"] == "plane":
            axis = axis_name(face)
            order = 0 if axis == ("−Z" if moving else "+Z") else 1 if "Z" in axis else 2
            return (order, -face["area"], face["id"])
        order = 3 if face["arc"] >= 359.99 else 5
        return (order + int(not face["inner"]), -face["area"], face["id"])

    target = {"plane": "plane", "axis": "cylinder"}.get(kind)
    return sorted((f for f in faces if not target or f["kind"] == target), key=priority)


class Picker(MeshChannel, ttk.Frame):
    def __init__(self, parent, dialog, moving):
        super().__init__(parent)
        self.dialog = dialog
        self.app = dialog.owner.app
        self.moving = moving
        self.init_channel()
        self.faces = {}
        self.options = []
        self.selected = None
        self.request = None
        self.asset = None
        self.loaded = False
        self.folder = None
        self.job = Job(self, self.ready, self.failed)
        head = ttk.Frame(self)
        head.pack(fill="x", pady=(0, 6))
        self.heading = tk.StringVar(self)
        ttk.Label(head, textvariable=self.heading, style="Heading.TLabel", width=1).pack(
            side="left", fill="x", expand=True)
        self.selector = ttk.Combobox(self, width=1, state="disabled", height=15)
        self.selector.pack(fill="x", pady=(0, 4))
        self.selector.bind("<<ComboboxSelected>>", self.selected_from_list)
        tools = ttk.Frame(self)
        tools.pack(side="bottom", fill="x", pady=(6, 0))
        self.actions = {}
        for label, view in (("俯视", "top"), ("仰视", "bottom"), ("正视", "front"),
                            ("轴测", "iso"), ("正对面", "normal"), ("翻面", "opposite")):
            b = ttk.Button(tools, text=label, width=-2, command=lambda v=view: self.send("view", v))
            b.pack(side="left", fill="x", expand=True, padx=1)
            self.actions[label] = b
        self.info = tk.StringVar(self)
        ttk.Label(self, textvariable=self.info, foreground=INK, width=1).pack(side="bottom", fill="x")
        self.canvas = tk.Frame(self, bg="#e7eef6", height=100, width=100)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.msg = tk.Label(self.canvas, bg="#e7eef6", fg=MUTED, text="正在读取 STEP 面…")
        self.msg.place(relx=.5, rely=.5, anchor="center")

    def shutdown(self):
        self.job.stop()
        self.closed = True
        self.stop()
        if self.folder:
            self.folder.cleanup()
            self.folder = None

    def load(self, index, want=None):
        owner = self.dialog.owner
        item = owner.parts[index]
        self.heading.set(f"{'移动件' if self.moving else '参照件'}   {index+1}  ·  {item['name']}")
        self.request = want
        if self.asset == item["asset"] and (self.loaded or self.job.proc):
            if self.loaded:
                self.populate(want)
            return
        self.shutdown()
        self.init_channel()
        self.loaded = False
        self.asset = item["asset"]
        self.faces.clear()
        self.selected = None
        self.info.set("")
        self.selector.set("")
        self.selector.configure(state="disabled", values=())
        self.folder = tempfile.TemporaryDirectory(dir=owner.folder, prefix="faces-")
        self.root = Path(self.folder.name)
        self.path = self.root / "pick.dat"
        self.msg.configure(text="正在读取 STEP 面…")
        self.msg.place(relx=.5, rely=.5, anchor="center")
        try:
            self.job.run([model.TOOL, "mate-faces", model.asset_path(owner.folder, self.asset), self.path],
                         None, timeout=90, cwd=owner.folder)
        except OSError:
            self.failed("无法启动配合工具。")

    def ready(self, text):
        data = json.loads(text)
        self.faces = {f["id"]: f for f in data["faces"]}
        if not self.faces:
            raise ValueError("此件没有可用的平面或圆柱面。")
        self.loaded = True
        self.populate(self.request)
        self.msg.configure(text="正在准备三维点选…")
        data["initial"] = "under" if self.moving else "iso"
        (self.root / "faces.json").write_text(json.dumps(data), encoding="utf-8")
        self.update_idletasks()
        self.launch("mate_view.py")

    def failed(self, reason):
        self.loaded = False
        self.msg.configure(text=reason, wraplength=round(310*self.app.scale_ui))
        self.dialog.note.set(reason)
        self.dialog.availability()

    def fail(self, reason):
        self.closed = True
        self.stop()
        self.msg.configure(text="三维点选未就绪。请使用上面的列表。")
        self.msg.place(relx=.5, rely=.5, anchor="center")
        self.dialog.note.set(reason)

    def populate(self, want=None):
        self.request = want
        if not self.loaded:
            return
        self.options = choices(self.faces.values(), self.dialog.kind(), self.moving)
        self.selector.configure(values=[face_label(f) for f in self.options],
                                state="readonly" if self.options else "disabled")
        self.selected = None
        if self.options:
            available = [f["id"] for f in self.options]
            self.choose(want if want in available else available[0])
        else:
            self.selector.set("没有匹配的配合面")
            self.info.set("试试切换配合类型")
            self.send("choose", None, self.dialog.kind() == "axis")
        self.dialog.availability()

    def choose(self, index):
        pos = next((i for i, f in enumerate(self.options) if f["id"] == index), None)
        if pos is None:
            return
        self.selected = index
        self.selector.current(pos)
        face = self.faces[index]
        if face["kind"] == "plane":
            detail = f"面积 {short(face['area'])} mm²    法向 ({coords(face['axis'])})"
        else:
            detail = f"直径 {short(face['diameter'])} mm    长 {short(face['length'])} mm    圆弧 {short(face['arc'])}°"
        self.info.set(detail)
        self.send("choose", index, self.dialog.kind() == "axis")

    def selected_from_list(self, _=None):
        i = self.selector.current()
        if i >= 0 and not self.dialog.busy:
            self.dialog.edited()
            self.choose(self.options[i]["id"])

    def received(self, event):
        if event.get("error"):
            self.fail(event["error"])
        elif event.get("ready"):
            self.window = event["window"]
            self.msg.place_forget()
            self.sync_size()
            self.send("choose", self.selected, self.dialog.kind() == "axis")
        elif "picked" in event and not self.dialog.busy and self.dialog.viewing is False:
            index = event["picked"]
            if not index or index not in self.faces:
                self.dialog.note.set("请点可见的平面或圆柱面。轮廓边和曲面不能直接配合。")
                return
            if not any(o["id"] == index for o in self.options):
                message = "点孔壁、外圆或俯视时点孔心" if self.dialog.kind() == "axis" else "请选择平面"
                self.dialog.note.set(message + "。也可在上方切换配合类型。")
                return
            self.dialog.edited()
            self.choose(index)
            self.dialog.note.set(f"{'移动件' if self.moving else '参照件'}已选 #{index}。点“预览装配”检查结果。")
        elif event.get("cancel"):
            self.dialog.close()


class MateDialog(Dialog):
    def __init__(self, owner):
        super().__init__(owner, "装配配合", 1130, 705)
        self.minsize(min(round(880*self.scale),self.winfo_screenwidth()-42),
                     min(round(553*self.scale),self.winfo_screenheight()-92))
        self.selection = owner.selected
        self.source = owner.parts[self.selection]
        self.rules = copy.deepcopy(self.source.get("mates", []))
        self.current = 0
        self.kind_var = tk.StringVar(self, rules.TYPES["plane"])
        self.flip = tk.BooleanVar(self)
        self.distance = tk.StringVar(self, "0")
        self.spin = tk.StringVar(self, str(self.source.get("spin", 0)))
        self.summary = tk.StringVar(self)
        self.instructions = tk.StringVar(self)
        self.busy = False
        self.viewing = False
        self.loading = False
        self.preview_id = None
        self.job = Job(self, self.result, self.failed)
        self.path = self.report = self.proposed = None
        self.inputs = []
        self.ui()
        self.take_focus()
        self.choose_rule(0)
        self.bind("<Return>", lambda _:self.prepare())
        self.bind("<Escape>", lambda _:self.cancel())
        self.distance.trace_add("write", self.edited)
        self.spin.trace_add("write", self.edited)
        self.flip.trace_add("write", self.edited)

    def ui(self):
        owner = self.owner
        row = ttk.Frame(self.panel)
        row.pack(fill="x", pady=(0,8))
        ttk.Label(row, text="装配配合", style="Heading.TLabel").pack(side="left", padx=(0,12))
        self.tabs = ttk.Combobox(row, state="readonly", width=21)
        self.tabs.pack(side="left")
        self.tabs.bind("<<ComboboxSelected>>", self.switched)
        self.plus = ttk.Button(row, width=-5, text="＋ 添加", command=self.add)
        self.plus.pack(side="left", padx=(5,3))
        self.minus = ttk.Button(row, width=-5, text="移除", command=self.remove)
        self.minus.pack(side="left")
        ttk.Label(row, text="参照件").pack(side="left", padx=(16,6))
        self.reference = ttk.Combobox(row, state="readonly", width=8,
            values=[f"{k}  ·  {p['name']}" for k,p in enumerate(owner.parts[:self.selection],1)])
        self.reference.pack(side="left", fill="x", expand=True)
        self.reference.bind("<<ComboboxSelected>>", self.reference_changed)
        self.inputs.extend([self.tabs, self.reference])
        bar = ttk.Frame(self.panel)
        bar.pack(fill="x", pady=(0,7))
        self.modes = {}
        for kind, label in rules.TYPES.items():
            btn = ttk.Radiobutton(bar, text=label, value=label, variable=self.kind_var, command=self.mode_changed)
            btn.pack(side="left", padx=(0,10))
            self.modes[kind] = btn
            self.inputs.append(btn)
        ttk.Separator(bar, orient="vertical").pack(side="left", padx=4, fill="y")
        self.flip_button = ttk.Checkbutton(bar, text="反转方向", variable=self.flip)
        self.flip_button.pack(side="left", padx=(5,12))
        self.inputs.append(self.flip_button)
        self.entries = {}
        for label, var in (("间距 mm", self.distance), ("绕轴 °", self.spin)):
            ttk.Label(bar, text=label).pack(side="left", padx=(6,4))
            entry = ttk.Entry(bar, textvariable=var, width=7)
            entry.pack(side="left")
            self.entries[label] = entry
            self.inputs.append(entry)
        self.tip = tk.Label(self.panel, textvariable=self.instructions, bg="#e8f2ff",
                            fg=INK, anchor="w", padx=8, pady=5, width=1)
        self.tip.pack(fill="x", pady=(0,10))
        foot = ttk.Frame(self.panel)
        foot.pack(side="bottom", fill="x", pady=(10,0))
        self.cancel_btn = ttk.Button(foot, width=-5, text="取消", command=self.cancel)
        self.cancel_btn.pack(side="right")
        self.accept = ttk.Button(foot, text="确认配合", state="disabled", style="Primary.TButton",
                                 command=self.commit, width=-7)
        self.accept.pack(side="right", padx=6)
        self.preview = ttk.Button(foot, text="预览装配", command=self.prepare, width=-7)
        self.preview.pack(side="right")
        ttk.Label(foot, textvariable=self.note, foreground=INK, width=1).pack(
            side="left", fill="x", expand=True, padx=(0,6))
        status = ttk.Frame(self.panel)
        status.pack(side="bottom", fill="x", pady=(8,0))
        ttk.Label(status, textvariable=self.summary, foreground=MUTED, width=1).pack(
            fill="x", expand=True, side="left")
        self.columns = ttk.Frame(self.panel)
        self.columns.pack(fill="both", expand=True)
        self.moving = Picker(self.columns, self, True)
        self.target = Picker(self.columns, self, False)
        self.moving.grid(row=0,column=0, sticky="nsew", padx=(0,6))
        self.target.grid(row=0,column=1, sticky="nsew", padx=(6,0))
        self.columns.columnconfigure((0,1),weight=1,uniform="half")
        self.columns.rowconfigure(0,weight=1)
        self.inputs.extend([self.moving.selector,self.target.selector])
        self.preview_frame = ttk.Frame(self.panel)
        self.view = Viewport(self.preview_frame, self.failed, owner.folder)
        self.view.pack(fill="both",expand=True)


    def kind(self):
        return rules.LABELS[self.kind_var.get()]

    def availability(self):
        for widget in self.inputs:
            widget.state(["disabled"] if self.busy else ["!disabled"])
        for picker in self.moving, self.target:
            if not picker.loaded or not picker.options:
                picker.selector.state(["disabled"])
        ready = self.moving.selected and self.target.selected
        if self.kind() in ("axis", "parallel"):
            self.entries["间距 mm"].state(["disabled"])
        count = max(len(self.rules), self.current+1)
        self.plus.state(["!disabled"] if ready and count<rules.LIMIT and not self.busy else ["disabled"])
        can_remove = len(self.rules)>1 or (self.current==len(self.rules) and self.current>0)
        self.minus.state(["!disabled"] if can_remove and not self.busy else ["disabled"])
        self.preview.state(["!disabled"] if ready and not self.busy else ["disabled"])
        self.accept.state(["!disabled"] if self.report is not None and self.view.window and not self.busy else ["disabled"])
        self.cancel_btn.configure(text="中止" if self.busy else "取消")

    def hint(self):
        text = {
            "plane":"选两个平面。间距 0 表示贴合，正值沿参照面外法向。若还需对齐孔位，点“＋ 添加”再选同轴。",
            "axis":"两边各选一个圆柱面。可点孔壁或俯视后点孔心，也能按直径选。要固定轴向位置，再添加平面贴合。",
            "center":"让两个面的中心对齐，平面用面积中心，圆柱面用轴线中点。间距沿参照面的法向或轴向。",
            "parallel":"只对齐方向，允许选择平面和圆柱面。选两个平面时法向平行，选孔和面时孔轴垂直该面。",
        }
        self.instructions.set(text[self.kind()])
        self.summary.set("蓝色为选中面，橙线标出法向、轴线或孔口。左键旋转，滚轮缩放，F 正对面，7 俯视，9 轴测。")

    def labels(self):
        labels = [f"配合 {i}   {rules.TYPES[m['type']]}  →  {m['index']} 号" for i,m in enumerate(self.rules,1)]
        if self.current == len(self.rules):
            labels.append(f"配合 {self.current+1}   {self.kind_var.get()}")
        else:
            labels[self.current] = f"配合 {self.current+1}   {self.kind_var.get()}  →  {self.reference.current()+1} 号"
        self.tabs.configure(values=labels)
        self.tabs.current(self.current)

    def choose_rule(self, pos, default="plane"):
        self.loading = True
        self.current = pos
        prior = self.rules[pos] if pos<len(self.rules) else None
        reference = prior["index"] if prior else (self.rules[-1]["index"] if self.rules else int(self.owner.attach_to.get()))
        self.kind_var.set(rules.TYPES[prior["type"] if prior else default])
        self.reference.current(reference-1)
        self.distance.set(str(prior["distance"]) if prior else "0")
        self.flip.set(prior["flip"] if prior else False)
        self.hint()
        self.labels()
        self.moving.load(self.selection, prior["own"] if prior else None)
        self.target.load(reference-1, prior["other"] if prior else None)
        self.loading = False
        self.availability()
        self.note.set("选面后点“预览装配”，确认后生效。" if not any(self.source["align"]) else
                      "确认配合时将替代该件原有的外形对齐。")

    def reference_changed(self, _=None):
        self.edited()
        self.target.load(self.reference.current())
        self.labels()
        self.availability()

    def mode_changed(self):
        self.edited()
        if self.kind() in ("axis", "parallel"):
            self.distance.set("0")
        self.hint()
        self.moving.populate(self.moving.selected)
        self.target.populate(self.target.selected)
        self.labels()

    def collect(self):
        if not (self.moving.selected and self.target.selected):
            raise ValueError("请等两边的选面就绪。找不到合适的面时，可更换类型或参照件。")
        try:
            gap, spin = float(self.distance.get()), float(self.spin.get())
        except ValueError:
            raise ValueError("请用数字填写间距和绕轴角。") from None
        if not rules.scalar(gap) or not rules.scalar(spin):
            raise ValueError("间距和绕轴角需要是 ±1000000 以内的有限数值。")
        rule = dict(type=self.kind(),index=self.reference.current()+1,own=self.moving.selected,
                    other=self.target.selected,flip=self.flip.get(),distance=gap)
        if self.kind()=="center" and (self.moving.faces[rule["own"]]["kind"]
                                      != self.target.faces[rule["other"]]["kind"]):
            raise ValueError("中心对齐需要两个平面或两个圆柱面。")
        updated = self.rules.copy()
        updated[self.current:self.current+1] = [rule]
        proposed = extra.with_mates(self.owner.parts,self.owner.report,self.selection,updated,spin)
        self.rules = updated
        return proposed

    def switched(self, _=None):
        wanted = self.tabs.current()
        if wanted == self.current or self.busy:
            return
        self.edited()
        try:
            self.collect()
        except ValueError as exc:
            self.tabs.current(self.current)
            self.note.set(str(exc))
            return
        self.choose_rule(wanted)

    def add(self):
        if self.busy:
            return
        try:
            self.edited()
            self.collect()
            if len(self.rules) >= rules.LIMIT:
                raise ValueError("每件最多可设 6 项配合。")
            bores = all(any(f["kind"] == "cylinder" for f in picker.faces.values())
                        for picker in (self.moving,self.target))
            self.choose_rule(len(self.rules), "axis" if self.kind() == "plane" and bores else "plane")
        except ValueError as exc:
            self.note.set(str(exc))

    def remove(self):
        if self.busy:
            return
        self.edited()
        if self.current < len(self.rules) and len(self.rules)>1:
            self.rules.pop(self.current)
        elif self.current != len(self.rules):
            return
        self.choose_rule(max(0,self.current-1))
        self.note.set("草稿已移除当前条件。预览确认后生效。")

    def edited(self, *_):
        if self.busy or self.loading:
            return
        if self.viewing:
            self.clear_preview()
            self.note.set("条件已修改，请重新预览。")
        self.availability()

    def clear_preview(self):
        if self.preview_id:
            self.after_cancel(self.preview_id)
            self.preview_id = None
        self.view.stop()
        self.viewing = False
        self.preview_frame.pack_forget()
        self.columns.pack(fill="both",expand=True)
        self.preview.configure(text="预览装配")
        if self.path:
            self.path.unlink(missing_ok=True)
        self.path = self.report = self.proposed = None
        self.hint()

    def prepare(self):
        if self.busy:
            return
        if self.viewing:
            self.clear_preview()
            self.availability()
            self.note.set("可调整选面，再次预览。")
            return
        try:
            proposed = self.collect()
            if proposed == self.owner.parts:
                self.note.set("配合没有变化。调整距离、方向或添加条件后再预览。")
                return
            self.owner.seq += 1
            self.path = self.owner.folder / f"assembly-{self.owner.seq}.step"
            self.proposed = proposed
            self.busy = True
            self.availability()
            self.note.set("正在计算配合并回读装配…")
            poses = [{k:v for k,v in p.items() if k!="name"} for p in proposed]
            self.job.run([model.TOOL,"assemble",self.path], poses, timeout=150,cwd=self.owner.folder)
        except (ValueError, OSError) as exc:
            self.failed(str(exc))

    def result(self, text):
        report = json.loads(text)
        rules.check_report(self.proposed, report)
        if not self.path.is_file() or not report["bodies"]:
            raise ValueError("配合结果未通过回读。")
        self.report = report
        info = report["components"][self.selection]["constraints"]
        self.columns.pack_forget()
        self.preview_frame.pack(fill="both", expand=True)
        self.viewing = True
        self.view.open(self.path)
        if not self.viewing:
            return
        self.preview.configure(text="返回选面")
        self.note.set("等待三维预览…")
        spin = "可绕轴旋转" if info["freeSpin"] else "方向已固定"
        self.summary.set(f"已核对 {len(self.rules)} 项配合    ·    剩余平移自由度 {info['freeTranslation']}    ·    {spin}")
        self.instructions.set("旋转查看结果，点“返回选面”调整。确认后可用“检查装配”核对实体是否干涉。")
        self.monitor()

    def monitor(self):
        self.preview_id = None
        if self.view.window:
            self.busy = False
            self.note.set("核对无误后点“确认配合”。Ctrl + Z 可撤销。")
            self.availability()
        elif self.view.process:
            self.preview_id = self.after(80,self.monitor)
        else:
            self.failed("预览未能显示。请确认 F3D Clip 可以运行。")

    def failed(self, reason):
        self.busy = False
        self.clear_preview()
        self.note.set(reason)
        self.availability()

    def commit(self):
        if self.busy or not self.report or not self.path or not self.view.window:
            return
        pair = (self.path, self.report)
        self.path = None
        proposed = self.proposed
        self.finish()
        self.owner.rebuild(proposed, self.selection, action="mate", preview=pair)

    def finish(self):
        self.job.stop()
        if self.preview_id:
            self.after_cancel(self.preview_id)
        self.view.stop()
        self.moving.shutdown()
        self.target.shutdown()
        super().close()

    def cancel(self):
        if self.busy:
            self.job.stop()
            self.failed("已中止预览，原装配未变。")
        else:
            self.close()

    def close(self):
        path = self.path
        self.finish()
        if path:
            path.unlink(missing_ok=True)
        self.owner.note.set("已取消面配合，原装配未变。")
