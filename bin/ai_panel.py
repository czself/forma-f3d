"""AI 建模侧栏与示例页。显示数据均来自校验后的几何或用户当前输入。"""

from collections import Counter
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from assembly import part_label
from model_settings import settings_dialog
from parameters import literal_parameters, parameter_dialog

NAVY = "#142641"
BLUE = "#1463ce"
MUTED = "#526783"
STAGE = "#e7edf5"
EXAMPLES = (
    ("plate", "四孔安装板", "120 × 80 × 12 mm",
     "做一块长120、宽80、厚12毫米的矩形安装板，四角R8，顶边倒角1，四个直径10的通孔，孔中心距80×40，居中对称。"),
    ("slot", "沉孔与长圆槽", "沉孔 Ø16  ·  槽长 48 mm",
     "矩形板120×80×16毫米，四角R8，顶边倒角1。四个直径10的通孔，孔距80×40居中，各带直径16深4的圆柱沉孔。正中心开水平长圆盲槽，总长48、宽14、深6。"),
    ("shaft", "三级阶梯轴", "中心通孔 Ø14 mm",
     "做一个立着的三级阶梯轴，从下到上各段直径64、42、28毫米，三段高度14、38、26毫米。中心沿轴线有直径14的贯通孔，整体为蓝灰色金属。"),
)


def dimensions(metrics):
    return " × ".join(f"{n:.5g}" for n in metrics["size"]) + " " + metrics["unit"]


def part_summary(part):
    w = part.width
    shape = f"圆盘  Ø{w:g} × {part.depth:g}" if part.profile == "circle" else (
        f"矩形板  {w:g} × {part.height:g} × {part.depth:g}")
    return shape + " mm"


def issue_count(metrics):
    return len(metrics.get("warnings", [])) + sum(a["severity"] == "warn" for a in metrics.get("findings", []))


class Examples(tk.Frame):
    def __init__(self, parent, app, root):
        super().__init__(parent, bg=STAGE)
        self.app = app
        self.photos = []
        center = tk.Frame(self, bg=STAGE)
        center.place(relx=.5, rely=.48, anchor="center")
        tk.Label(center, text="用一句话设计模型", font=("Sans", 18, "bold"),
                 fg=NAVY, bg=STAGE).pack(anchor="w")
        tk.Label(center, text="在左侧输入要求，按 Ctrl + Enter 生成。也可以先打开现成模型。", fg=MUTED,
                 bg=STAGE).pack(anchor="w", pady=(4, 14))
        for key, title, subtitle, prompt in EXAMPLES:
            card = tk.Frame(center, bg="white", padx=10, pady=6, cursor="hand2")
            card.pack(fill="x", pady=4)
            try:
                size = round(78*app.scale_ui)
                with Image.open(root/"examples"/(key+".png")) as image:
                    img = ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS))
                self.photos.append(img)
                tk.Label(card, image=img, bd=0).pack(side="left")
            except OSError:
                pass
            body = tk.Frame(card, bg="white")
            body.pack(side="left", padx=12)
            tk.Label(body, text=title, font=("Sans", 11, "bold"), fg=NAVY,
                     bg="white").pack(anchor="w")
            tk.Label(body, text=subtitle, fg=MUTED, bg="white").pack(anchor="w", pady=(3, 0))
            link = tk.Label(card, text="填入描述", fg=BLUE, bg="white")
            link.pack(side="right", padx=(8, 4))
            for widget in (card, *card.winfo_children(), *body.winfo_children()):
                widget.bind("<Button-1>", lambda e, value=prompt: app.ai.example(value))
            ttk.Button(card, text="直接打开",width=-5,
                       command=lambda name=key:app.open_example(name)).pack(side="right",padx=(8,0))
        more = tk.Frame(center,bg=STAGE)
        more.pack(fill="x",pady=(8,0))
        for key, label,folder in [("chair","木椅装配","04-木椅"),("bosses","槽与凸台","05-原件加槽与凸台"),
                                  ("stock","侧孔底座","06-侧孔底座")]:
            if (key=="stock" or (root/"docs/示例"/(folder+".ff3d")).is_file()
                    or (root.parent/"FormaF3D"/"AI示例"/folder/"design.json").is_file()):
                ttk.Button(more,text=label,width=-6,command=lambda k=key:app.open_example(k)).pack(side="left",padx=(0,6))
        if (root/"test-chair.jpg").is_file():
            ttk.Button(more,text="试用椅子照片",width=-6,
                       command=lambda:app.show_ai(root/"test-chair.jpg")).pack(side="right")


class AiPanel(ttk.Frame):
    def __init__(self, parent, app, sample):
        super().__init__(parent, padding=(14, 12))
        self.app = app
        self.compose = ttk.Frame(self)
        self.code = ttk.Frame(self)
        self.compose.pack(fill="both", expand=True)
        self.use_base = tk.BooleanVar(value=False)
        self.ref_name = tk.StringVar()
        self.title = tk.StringVar()
        self.stats = tk.StringVar()
        self.send_label = tk.StringVar(value="生成三维模型")
        self.intro = tk.StringVar(value="描述你想做的模型")
        self.busy = False
        row = ttk.Frame(self.compose)
        row.pack(fill="x")
        ttk.Label(row, text="AI 建模", style="Heading.TLabel").pack(side="left")
        ttk.Button(row, text="新建", width=-4, command=app.new_ai).pack(side="right")
        ttk.Label(self.compose, textvariable=self.intro, foreground=MUTED).pack(anchor="w", pady=(9, 5))
        self.prompt = tk.Text(self.compose, wrap="char", undo=True, height=5, width=12, relief="flat",
                              padx=8, pady=7, fg=NAVY, background="#f6f9fd", insertbackground=BLUE,
                              highlightthickness=1, highlightbackground="#c6d5e7", highlightcolor=BLUE)
        self.prompt.pack(fill="x")
        self.prompt.bind("<Control-Return>", self.submit)
        attach = ttk.Frame(self.compose)
        attach.pack(fill="x", pady=(7, 1))
        self.attach = ttk.Button(attach, text="添加参考图（可选）", command=app.choose_image, width=-6)
        self.attach.pack(side="left", expand=True, fill="x")
        ttk.Button(attach,text="粘贴图",width=-4,command=app.paste).pack(side="left",padx=(4,0))
        self.remove = ttk.Button(attach, text="移除", width=-3, command=app.remove_reference)
        self.image_label = tk.Button(self.compose,textvariable=self.ref_name,foreground=BLUE,bg="white",
                 activebackground="#edf3fb",activeforeground=BLUE,cursor="hand2",highlightthickness=0,bd=0,
                 anchor="w",font=("Sans",9),command=app.reference_list)
        self.base_row = ttk.Frame(self.compose)
        self.base_row.pack(fill="x")
        self.check = ttk.Checkbutton(self.base_row, text="在当前模型上修改", variable=self.use_base,
                                     command=self.refresh)
        self.target = ttk.Button(self.compose, width=-4, command=app.clear_targets)
        self.send = ttk.Button(self.compose, textvariable=self.send_label, style="Primary.TButton",
                               command=app.generate)
        self.send.pack(fill="x", pady=(7, 0))
        row = ttk.Frame(self.compose)
        row.pack(fill="x", pady=(6, 5))
        self.provider = ttk.Label(row, foreground=MUTED, font=("Sans",9))
        config = tk.Button(row, text="模型设置", fg=BLUE, bg="white", activeforeground=NAVY, activebackground="#edf3fb",
                           font=("Sans",9), highlightthickness=0, bd=0, cursor="hand2", command=lambda:settings_dialog(app))
        config.pack(side="right")
        self.provider.pack(side="left",fill="x",expand=True)
        self.info = ttk.Frame(self.compose)
        self.info.pack(fill="x")
        self.divider = ttk.Separator(self.info)
        self.divider.pack(fill="x", pady=(3, 8))
        ttk.Label(self.info, textvariable=self.title, font=("Sans", 10, "bold"), foreground=NAVY,
                  wraplength=round(274*app.scale_ui)).pack(anchor="w")
        self.caption=ttk.Label(self.info,textvariable=self.stats,foreground=MUTED,font=("Sans",9),
                               wraplength=round(274*app.scale_ui))
        self.caption.pack(anchor="w",pady=4)
        self.meta = ttk.Frame(self.info)
        self.meta.pack(fill="x")
        self.details = ttk.Button(self.meta, text="检查模型", width=-5, command=app.inspect_design)
        self.engineering = ttk.Button(self.meta, text="改尺寸", width=-5, command=app.edit_part)
        bottom = ttk.Frame(self.compose)
        bottom.pack(side="bottom", fill="x",before=self.info)
        for row_index, actions in enumerate([
            [("上一版", app.previous_design), ("历史记录", app.design_history)],
            [("编辑脚本", app.step_actions), ("生成目录", app.choose_output)],
        ]):
            for col, (text, action) in enumerate(actions):
                button = ttk.Button(bottom, text=text, command=action, width=-6)
                button.grid(row=row_index, column=col, padx=2, pady=2, sticky="ew")
                if text == "上一版":
                    self.previous = button
                if text == "编辑脚本":
                    self.edit = button
        bottom.columnconfigure((0, 1), weight=1)
        self.compose.bind("<Configure>",self.fit_compose)
        ttk.Button(self.code, text="‹  返回 AI 建模", command=self.show_compose).pack(fill="x")
        ttk.Label(self.code, text="Forma 脚本", style="Heading.TLabel").pack(anchor="w", pady=(12, 6))
        self.editor = tk.Text(self.code, width=10, wrap="char", undo=True, bg="#172b45", fg="#e4f0ff",
                              insertbackground="white", relief="flat", font=("monospace", 10),
                              padx=8, pady=8, height=5)
        self.editor.insert("1.0", sample)
        self.editor.edit_modified(False)
        self.editor.pack(fill="both", expand=True)
        ttk.Button(self.code, text="运行脚本    Ctrl + B", style="Primary.TButton",
                   command=app.rebuild).pack(fill="x", pady=(8, 3))
        ttk.Button(self.code, text="另存脚本", command=lambda: app.save(script_only=True)).pack(fill="x")

    def fit_compose(self, event=None):
        # Keep history and feature controls accessible on small or scaled desktops.
        height=(event.height if event else self.compose.winfo_height())/self.app.scale_ui
        if height<50:
            return
        lines=2 if height<518 else 3 if height<637 else 4 if height<680 else 5
        if int(self.prompt["height"]) != lines:
            self.prompt.configure(height=lines)
        compact=height<498 or (height<548 and (self.app.reference or self.app.targets))
        if compact and self.caption.winfo_manager():
            self.caption.pack_forget()
        elif not compact and not self.caption.winfo_manager():
            self.caption.pack(before=self.meta,anchor="w",pady=4)

    def show_code(self):
        self.compose.pack_forget()
        self.code.pack(fill="both", expand=True)
        self.editor.focus_set()

    def show_compose(self):
        self.code.pack_forget()
        self.compose.pack(fill="both", expand=True)
        self.refresh()
        self.prompt.focus_set()

    def clear_prompt(self):
        self.prompt.delete("1.0", "end")
        self.prompt.edit_reset()

    def example(self, prompt):
        self.clear_prompt()
        self.prompt.insert("1.0", prompt)
        self.use_base.set(False)
        self.show_compose()
        self.app.status.set("可以改尺寸，点“生成三维模型”或按 Ctrl + Enter 开始。")

    def submit(self, _):
        self.app.generate()
        return "break"

    def refresh(self):
        app = self.app
        self.fit_compose()
        self.provider.configure(text=app.model_settings.label())
        has_source = app.ai_ready or app.editor.edit_modified()
        if has_source:
            self.check.pack(anchor="w", pady=(5, 0))
        else:
            self.check.pack_forget()
            self.use_base.set(False)
        editing = self.use_base.get()
        self.ref_name.set("")
        if app.reference:
            name = app.refs.active.label
            name = name if len(name)<16 else name[:6]+"…"+name[-8:]
            self.ref_name.set(f"图 {app.refs.position+1}/{len(app.refs.items)}    {name}    管理")
            self.attach.configure(text="再加一张",state="normal" if len(app.refs.items)<6 else "disabled")
            self.remove.pack(side="right", padx=(4, 0))
            self.image_label.pack(before=self.base_row, fill="x")
        else:
            self.remove.pack_forget()
            self.image_label.pack_forget()
            self.attach.configure(text="添加参考图（可多选）",state="normal")
        self.target.pack_forget()
        if editing and app.targets:
            selection = "、".join(part_label(name) for name in app.targets)
            self.target.configure(text="仅改 " + (selection if len(selection)<=11 else selection[:10]+"…") + "    × 取消")
            self.target.pack(before=self.send, fill="x",pady=(4,0))
        label = "按要求修改模型" if editing else "生成三维模型"
        self.intro.set("这次要改哪里？" if editing else ("补充要求或尺寸（可选）" if app.reference else "描述你想做的模型"))
        self.send_label.set("正在生成…" if self.busy else label)
        self.send.configure(state="disabled" if self.busy else "normal")
        self.previous.configure(state="normal" if app.has_previous() else "disabled")
        self.details.pack_forget()
        self.engineering.pack_forget()
        self.edit.configure(text=(("编辑特征" if "source.step" in app.ai_record["outputs"] else "查看操作")
                                  if app.result else "提取草图") if app.ai_step else "编辑脚本")
        if app.ai_record and not app.editor.edit_modified():
            metrics = app.ai_record["metrics"]
            self.title.set(dimensions(metrics))
            warnings = issue_count(metrics)
            note = f"有 {warnings} 条提示" if warnings else "实体已封闭"
            self.stats.set(f"{metrics['bodies']} 个部件  ·  {note}")
            if app.ai_step:
                self.stats.set("可从顶、底、左、右、前、后加工。请写明方向、位置和尺寸。")
                if editing:
                    if app.result and "source.step" in app.ai_record["outputs"]:
                        self.intro.set("要改哪个特征，或再加什么？")
                        self.stats.set("例如“刚才的孔缩小到 6 毫米”。可以改尺寸、停用或恢复这版的特征。")
                    else:
                        self.intro.set("要在 STEP 上添加什么？")
            self.details.pack(side="left", fill="x", expand=True)
        elif app.ai_part and not app.editor.edit_modified():
            self.title.set(part_summary(app.ai_part))
            self.stats.set("正在使用零件设计中的参数")
        elif has_source:
            self.title.set("当前 Forma 脚本")
            self.stats.set("修改时将使用编辑器内的脚本。")
        elif app.reference:
            self.title.set("按图纸建模" if app.reference in app.rendered_pages else "按参考图建模")
            self.stats.set("请补充图上缺失的厚度和孔深，生成后核对尺寸。" if app.reference in app.rendered_pages
                           else "照片只能估计比例，写一个已知尺寸可以帮助确定大小。")
        else:
            self.title.set("只写文字也能生成")
            self.stats.set("写清外形、尺寸和孔位。点“直接打开”只用本机，不调用 AI。")
        if app.ai_part and not app.editor.edit_modified():
            self.engineering.configure(text="改尺寸", command=app.edit_part)
            self.engineering.pack(side="right", padx=(4, 0), fill="x", expand=True)
        elif has_source and not app.ai_step and literal_parameters(app.editor.get("1.0", "end-1c")):
            self.engineering.configure(text="改参数", command=lambda: parameter_dialog(app))
            self.engineering.pack(side="right", padx=(4, 0), fill="x", expand=True)

    def set_busy(self, busy):
        self.busy = busy
        self.refresh()


def inspect_window(app, record,source=None):
    metrics = record["metrics"]
    unit = metrics["unit"]
    window = tk.Toplevel(app)
    window.title("模型检查")
    window.transient(app)
    frame = ttk.Frame(window, padding=16)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="外形尺寸    " + dimensions(metrics), style="Heading.TLabel").pack(anchor="w")
    status = "实体检查通过" if metrics.get("watertight") else "实体检查未通过"
    ttk.Label(frame, text=f"{status}    {metrics['bodies']} 个部件    "
              f"体积合计 {metrics['volume']:,.2f} {unit}³    表面积合计 {metrics['surfaceArea']:,.2f} {unit}²",
              foreground=MUTED).pack(anchor="w", pady=(6, 10))
    table = ttk.Treeview(frame, columns=("item", "size", "notes"), show="headings", height=10)
    for key, title, width in [("item", "项目", 150), ("size", "尺寸 / " + unit, 220), ("notes", "说明", 250)]:
        table.heading(key, text=title)
        table.column(key, width=round(width*app.scale_ui), minwidth=70)
    scroll = ttk.Scrollbar(frame, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    area = ttk.Frame(frame)
    area.pack(side="bottom", fill="x", pady=(10, 0))
    ttk.Label(area, text="体积按部件相加，重叠区域会重复计入。", foreground=MUTED).pack(side="left")
    ttk.Button(area, text="关闭", command=window.destroy).pack(side="right")
    if source:
        def properties():
            window.destroy()
            app.inspect_source(source,"properties")
        ttk.Button(area,text="质量属性与孔表",command=properties).pack(side="right",padx=6)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    for name, part in record["parts"].items():
        table.insert("", "end", values=(part_label(name), " × ".join(f"{n:.5g}" for n in part["size"]),
                     f"体积 {part['volume']:,.2f} {unit}³"))
    for c in metrics.get("cylinders", []):
        label = "孔壁" if c["kind"] == "bore" else "外圆柱面"
        if c.get("arc", 360) < 359.9:
            label = ("内圆弧" if c["kind"] == "bore" else "外圆弧") + f" {c['arc']:g}°"
        position = ", ".join(f"{n:.4g}" for n in c["center"])
        table.insert("", "end", values=(label, f"Ø{c['diameter']:g}    高 {c['height']:g}",
                     f"{c['axis']}   中心 ({position})"))
    if "stepVolume" in metrics:
        table.insert("", "end", values=("STEP 实体", f"{metrics['stepVolume']:,.2f} {unit}³", "按曲面计算的实体体积"))
    labels = {"PART_INTERSECTION": "部件相交", "NEAR_GAP": "部件间隙", "FLOATING_PART": "悬空部件",
              "FLOATING_SHELL": "同一零件含多个分离实体", "RAW_BOX": "未经修饰的方块"}
    for item in metrics.get("findings", []):
        table.insert("", "end", values=("几何提示", labels.get(item["code"], item["code"]), item["part"]))
    for warning, count in Counter(metrics.get("warnings", [])).items():
        if "clamped" in warning:
            note = "倒角已自动缩小"
        elif "fell back to 1-segment" in warning:
            note = "部分圆角改用直线倒角"
        else:
            note = warning if not warning.isascii() else "请核对建模效果"
        table.insert("", "end", values=("建模提示", note, f"共 {count} 处"))
    window.bind("<Escape>", lambda _: window.destroy())
    return window
