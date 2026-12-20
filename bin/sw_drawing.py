"""SolidWorks 工程图及其本地配套文件。所有文件切换由用户发起。"""
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import tkinter as tk
from tkinter import ttk, filedialog
import unicodedata

from properties_panel import center_window


CLEAN = (".pdf", ".dxf", ".svg", ".png", ".tif", ".tiff", ".jpg", ".jpeg", ".webp", ".bmp")
PAPER = CLEAN[:3] + (".slddrw",) + CLEAN[3:]
MODEL = (".step", ".stp", ".sldasm", ".sldprt")
LIMIT = 10000


def normalized(value):
    return unicodedata.normalize("NFC", value).casefold()


def fingerprint(path):
    if path.name.startswith(("~$", ".")) or not path.name.isprintable():
        raise ValueError("请选择可读取的普通文件。")
    try:
        s = path.lstat()
    except OSError:
        raise ValueError("文件已移动或无法读取，请重新选择。") from None
    if not stat.S_ISREG(s.st_mode) or not s.st_size:
        raise ValueError("不能打开空文件、链接或目录。")
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


@dataclass(frozen=True)
class Choice:
    path: Path
    reason: str
    stamp: tuple

    def checked(self):
        if fingerprint(self.path) != self.stamp:
            raise ValueError("配套文件已更新，请重新查找后打开。")
        return self.path


def candidates(source, kinds, references=()):
    """只扫描同目录。文件内携带的名称仅参与字符串比较，不拼接路径。"""
    key = normalized(source.stem)
    names = {normalized(name) for name in references if name}
    rows = []
    with os.scandir(source.parent) as entries:
        for i, entry in enumerate(entries):
            if i >= LIMIT:
                raise ValueError("本目录超过一万项，未自动选择。请手动选文件。")
            p = Path(entry.path)
            if p == source or p.suffix.lower() not in kinds:
                continue
            matched = normalized(p.name) in names
            if not matched and normalized(p.stem) != key:
                continue
            try:
                stamp = fingerprint(p)
            except ValueError:
                continue
            rows.append(Choice(p, "图中引用名" if matched else "同名", stamp))
    return sorted(rows, key=lambda c: (c.reason != "图中引用名",
                         kinds.index(c.path.suffix.lower()), c.path.name))


def companion_actions(app, source):
    """不在切换标签时遍历目录，只有点选才查找配套图纸。"""
    ext = source.suffix.lower()
    if ext in MODEL:
        actions=[("配套图纸", lambda: companions(app, source, PAPER))]
        if ext in (".sldasm",".sldprt"):
            actions.append(("配套 STEP", lambda: companions(app, source, MODEL[:2])))
        return actions
    if ext in CLEAN:
        return [("配套模型", lambda: companions(app, source, MODEL))]
    return []


def missing_drawing(app, source, reason):
    return companions(app, source, CLEAN + MODEL, problem=reason or "未能提取内嵌图片。")


def companions(app, source, kinds, references=(), problem=""):
    if app.task:
        app.status.set("请等待当前任务完成，再切换文件。")
        return
    try:
        rows = candidates(source, kinds, references)
    except (ValueError, OSError) as exc:
        rows = []
        problem = str(exc) if isinstance(exc, ValueError) else "无法读取目录，请手动选择。"
    dialog = Companion(app, source, kinds, rows, problem)
    app.companion_dialog = dialog
    return dialog


class Companion(tk.Toplevel):
    def __init__(self, app, source, kinds, rows, problem):
        super().__init__(app)
        self.app, self.source, self.kinds, self.rows = app, source, kinds, rows
        self.original = None
        try:
            self.original = fingerprint(source)
        except ValueError:
            pass
        title = ("选择可用的配套文件" if problem else "配套模型" if kinds == MODEL
                 else "清晰图纸" if kinds == CLEAN else "配套 STEP" if kinds == MODEL[:2] else "配套图纸")
        self.transient(app)
        self.title(f"{title}   ·   {source.name}")
        center_window(self, app, 785, 408)
        self.bind("<Escape>", lambda _: self.destroy())
        frame = ttk.Frame(self, padding=(16, 14))
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"{title}    ·    {source.name}",
                  style="Heading.TLabel").pack(anchor="w")
        helptext = ("未读到图纸预览。可手动选择已导出的 PDF、DXF、图片或对应模型。"
                    if problem else "只列出当前目录里名称匹配的文件。打开前请确认版本、内容和页码。")
        if problem and "一万项" in problem:
            helptext = problem
        ttk.Label(frame, text=helptext, foreground="#944317" if problem else "#526783").pack(
            anchor="w", pady=(4, 12))
        footer = ttk.Frame(frame)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(footer, text="手动选择…", command=self.locate).pack(side="left")
        self.buttons = {}
        for label, action in (("打开", "open"), ("新窗口打开", "new"), ("同窗对照", "pair")):
            if action == "pair" and problem:
                continue
            btn = ttk.Button(footer, text=label, command=lambda a=action: self.choose(a),
                             style="Primary.TButton" if action == "open" else "TButton")
            btn.pack(side="right", padx=(6, 0))
            self.buttons[action] = btn
        self.note = tk.StringVar()
        ttk.Label(frame, textvariable=self.note, foreground="#245584").pack(
            side="bottom", fill="x", pady=(7, 0))
        from properties_panel import tree
        grid = self.grid_view = tree(frame, [("name", "文件名", 295), ("why", "匹配依据", 106),
                ("format", "格式", 80), ("time", "修改时间", 150), ("size", "文件大小", 93)], app.scale_ui)
        grid.configure(selectmode="browse")
        from datetime import datetime
        for i, row in enumerate(rows):
            length = row.stamp[2]
            size = (f"{length} B" if length < 1024 else f"{length / 1024:.1f} KiB"
                    if length < 1048576 else f"{length / 1048576:.1f} MiB")
            try:
                when = datetime.fromtimestamp(row.stamp[3] / 1e9).strftime("%Y-%m-%d %H:%M")
            except (ValueError, OSError, OverflowError):
                when = "未知"
            grid.insert("", "end", iid=str(i), values=(row.path.name, row.reason,
                        row.path.suffix[1:].upper(), when, size))
        if len(rows) == 1:
            grid.selection_set("0")
            grid.focus("0")
        grid.bind("<<TreeviewSelect>>", self.update_state)
        grid.bind("<Double-Button-1>", lambda e: self.choose() if grid.identify_row(e.y) else None)
        grid.bind("<Return>", lambda _: self.choose())
        grid.bind("<Control-Return>", lambda _: self.choose("new"))
        self.update_state()
        self.grab_set()
        grid.focus_set()

    def update_state(self, _event=None):
        sel = self.grid_view.selection()
        for btn in self.buttons.values():
            btn.configure(state="normal" if sel else "disabled")
        self.note.set("双击打开，Ctrl + 回车另开窗口。" if sel else
                      f"找到 {len(self.rows)} 份候选文件，请点选其中一份。" if self.rows else
                      "未找到同目录配套文件。可以手动选择其它目录中的文件。")

    def choose(self, action="open", selected=None):
        try:
            if self.app.task:
                raise ValueError("请等待当前任务完成。")
            if self.original and fingerprint(self.source) != self.original:
                raise ValueError("原件已更新，请重新打开后查找。")
            if selected is None:
                sel = self.grid_view.selection()
                if not sel:
                    return
                selected = self.rows[int(sel[0])].checked()
            if selected.suffix.lower() not in self.kinds:
                raise ValueError("请选择列表所示的文件格式。")
            fingerprint(selected)
            if self.source.exists() and self.source.samefile(selected):
                raise ValueError("请选另一份文件。")
            if selected.resolve().is_relative_to(Path(self.app.reference_dir.name).resolve()):
                raise ValueError("请选原件，不使用临时文件。")
            self.destroy()
            if action == "new":
                self.app.browser.open_new(selected)
            elif action == "pair":
                self.app.start_pair(selected, self.source)
            else:
                self.app.browser.open(selected)
        except (ValueError, OSError) as exc:
            self.note.set(str(exc))

    def locate(self):
        fmt = " ".join("*" + ext for s in self.kinds for ext in (s, s.upper()))
        value = filedialog.askopenfilename(title="选择配套文件", parent=self,
                     initialdir=self.source.parent, filetypes=[("配套文件", fmt), ("全部文件", "*")])
        if value:
            self.choose(selected=Path(value).absolute())


def browse_sheet(app, direction):
    if direction not in (-1, 1):
        return False
    doc = app.sw_files.get(app.file)
    if not doc or doc[0].suffix.lower() != ".slddrw":
        return False
    source, info = doc
    pages = info.get("sheets", ())
    if len(pages) <= 1:
        return False
    if app.task:
        app.status.set("请先完成当前任务。")
        return True
    start = info["current"]
    target = start + direction
    while 0 <= target < len(pages):
        if pages[target].get("pixels"):
            show_drawing(app, source, app.file.parent, dict(info, current=target))
            if target != start+direction:
                app.status.set(f"已跳过无内嵌图的页。现为第 {target+1} / {len(pages)} 页，详见“图页列表”。")
            return True
        target += direction
    app.status.set("已经是最后一个可查看的图页。" if direction > 0 else "已经是第一个可查看的图页。")
    return True


def show_drawing(app, source, folder, info):
    from sw_drawing_data import page_path
    pages = info["sheets"]
    current = info["current"]
    page = pages[current]
    path = page_path(folder, current, info["default"])
    if not path.is_file():
        app.status.set("图页临时文件已移除，请重新导入原图。")
        return
    app.picture.open(path)
    app.sw_files[path] = source, info
    app.file = path
    app.drawing = source, current+1, len(pages)
    app.drawing_info = {"type":"SLDDRW", "page":current+1, "pages":len(pages)}

    def list_data(kind):
        if app.task:
            app.status.set("请先完成当前任务。")
            return
        app.drawing_dialog = DrawingDetails(app, source, path, info, kind)
        return app.drawing_dialog

    def ruler():
        # 将测量记录绑定到原文件和页码，不把临时位图误认成可按比例量取的矢量图。
        app.rendered_pages[path] = (source, current+1, len(pages))
        try:
            app.start_ruler(path)
        finally:
            app.rendered_pages.pop(path, None)

    def fit():
        app.picture.select()
        app.picture.fit()

    def related(kinds, references=()):
        if info.get("stamp") and not fresh(source, info["stamp"]):
            app.status.set("原图已经更新，请先点“重新导入”。")
            return
        return companions(app, source, kinds, references)

    actions = [("清晰图纸", lambda: related(CLEAN)),
               ("配套模型", lambda: related(MODEL, page.get("refs", ()))),
               ("图页列表", lambda: list_data("pages"))]
    if len(pages) > 1:
        actions.extend([("上一页", lambda: browse_sheet(app, -1)),
                        ("下一页", lambda: browse_sheet(app, 1))])
    if info["texts"]:
        actions.append(("查图中文字", lambda: list_data("texts")))
    if info["tables"]:
        actions.append(("明细表", lambda: list_data("tables")))
    actions.extend([("适合窗口", fit), ("放大", lambda: app.picture.zoom(1.25)),
                    ("缩小", lambda: app.picture.zoom(.8)), ("全屏", app.fullscreen),
                    ("图上测距", ruler), ("AI 读图", lambda: app.ask_drawing(images=[path],page=current+1)),
                    ("框选读图", app.select_area), ("用预览图建模", lambda: app.show_ai(path)),
                    ("重新导入", lambda: app.load(source))])
    app.switch("view", app.picture, actions + app.browser.actions(source))
    title = page["name"] if page.get("unassigned") else f"第 {current+1} / {len(pages)} 页    {page['name']}"
    w, h = page["pixels"]
    missing = sum("pixels" not in p for p in pages)
    hint = f"{missing} 页没有可用预览" if missing else "看细节请点“清晰图纸”"
    app.status.set(f"{source.name}    {title}    文件内嵌位图 {w} × {h}    {hint}")


def fresh(source, stamp):
    try:
        return list(fingerprint(source)) == stamp
    except ValueError:
        return False


def center_text(app, point):
    if app.reader:
        app.reader.close()
    if app.ruler:
        app.ruler.close()
    picture = app.picture
    picture.select()
    w, h = picture.winfo_width(), picture.winfo_height()
    iw, ih = picture.source.size
    x, y = point
    picture.factor = min(12, max(2.5, iw / 360))
    scale = min(w/iw, h/ih) * picture.factor
    picture.x, picture.y = (iw*.5-x)*scale, (ih*.5-y)*scale
    picture.selection = (max(0, x-7), max(0, y-18), min(iw, x+36), min(ih, y+7))
    picture.schedule()
    app.status.set("已放大至原文片段附近。请在原图核实符号和单位。点“适合窗口”清除定位。")


def dims(record, key, unit):
    return " × ".join(f"{v:g}" for v in record[key]) + unit if key in record else "—"


class DrawingDetails(tk.Toplevel):
    """本地查看已保存的文字、明细表和图页。表格保持文件内的行列顺序。"""
    def __init__(self, app, source, path, info, kind):
        super().__init__(app)
        self.app, self.source, self.path = app, source, path
        self.info, self.kind = info, kind
        title = {"pages":"图页列表", "texts":"查图中文字", "tables":"明细表"}[kind]
        self.transient(app)
        self.title(f"{title}    ·    {source.name}")
        center_window(self, app, 890, 556)
        frame = ttk.Frame(self, padding=(16, 14))
        frame.pack(fill="both", expand=True)
        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text=title, style="Heading.TLabel").pack(side="left")
        if kind == "tables":
            values = [f"{i+1}.  {t['title']}    ·    {t['sheet'] or '未注明图页'}" for i,t in enumerate(info["tables"])]
            self.selector = ttk.Combobox(header, state="readonly", values=values)
            name = info["sheets"][info["current"]]["name"]
            selected = next((i for i,t in enumerate(info["tables"]) if t["sheet"] == name), 0)
            self.selector.current(selected)
            self.selector.pack(side="left", expand=True, fill="x", padx=(16, 0))
            self.selector.bind("<<ComboboxSelected>>", lambda _: self.build())
        notes = {"pages":"图纸比例为保存时的页面设置，个别视图可能另设比例。双击仅打开有预览的页。",
                 "tables":"文件中保存的表格，行列保持原顺序。可切换表格并搜索，导出包含完整当前表。",
                 "texts":"文件中可读取的文字片段。部分符号、公差、单位可能分开保存，请以原图为准。"}
        ttk.Label(frame, text=notes[kind], foreground="#526783", wraplength=740*app.scale_ui).pack(anchor="w")
        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(12, 10))
        ttk.Label(row, text="查找").pack(side="left", padx=(0, 10))
        self.query = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.query)
        self.entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="清空", command=lambda:self.query.set("")).pack(side="right", padx=(8, 0))
        footer = ttk.Frame(frame)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.note = tk.StringVar()
        ttk.Label(frame, textvariable=self.note, foreground="#245584", wraplength=730*app.scale_ui).pack(
            side="bottom", anchor="w", pady=(8, 0))
        self.count = tk.StringVar()
        ttk.Label(footer, textvariable=self.count).pack(side="left")
        main = {"pages":"打开图页", "texts":"原图定位", "tables":"复制选中行"}[kind]
        self.action = ttk.Button(footer, text=main, command=self.activate, style="Primary.TButton")
        self.action.pack(side="right")
        ttk.Button(footer, text="导出 CSV", command=self.export).pack(side="right", padx=8)
        if kind != "tables":
            ttk.Button(footer, text="复制选中行", command=self.copy).pack(side="right")
        box = ttk.Frame(frame)
        box.pack(fill="both", expand=True)
        grid = self.grid_view = ttk.Treeview(box, show="headings", selectmode="browse" if kind == "pages" else "extended")
        xbar = ttk.Scrollbar(box, orient="horizontal", command=grid.xview)
        ybar = ttk.Scrollbar(box, orient="vertical", command=grid.yview)
        grid.configure(xscrollcommand=xbar.set, yscrollcommand=ybar.set)
        xbar.pack(side="bottom", fill="x")
        ybar.pack(side="right", fill="y")
        grid.pack(side="left", fill="both", expand=True)
        self.build()
        self.query.trace_add("write", lambda *_: self.filter())
        grid.bind("<<TreeviewSelect>>", self.state_changed)
        grid.bind("<Double-Button-1>", lambda e: self.activate() if grid.identify_row(e.y) else None)
        grid.bind("<Control-c>", self.copy)
        grid.bind("<Return>", self.activate)
        self.entry.bind("<Return>", self.activate)
        self.bind("<Control-f>", self.search)
        self.bind("<Escape>", lambda _: self.destroy())
        self.grab_set()
        self.entry.focus_set()

    def search(self, _event):
        self.entry.focus_set()
        self.entry.selection_range(0, "end")
        return "break"

    def build(self):
        if self.kind == "pages":
            self.head = ["页码", "名称", "纸张大小", "图纸比例", "内嵌图片", "图中引用名"]
            widths = [54, 160, 135, 96, 127, 220]
            self.rows = [[str(i+1), page["name"], dims(page, "mm", " mm"), page.get("scale", "—"),
                          dims(page, "pixels", "") if page.get("pixels") else "无可用图片",
                          "、".join(page.get("refs", []))] for i,page in enumerate(self.info["sheets"])]
        elif self.kind == "texts":
            self.head = ["序号", "图中文字片段", "位置"]
            widths = [70, 525, 180]
            self.rows = [[str(i+1), entry["text"], "可近似定位" if "at" in entry else "位置未确定"]
                         for i,entry in enumerate(self.info["texts"])]
        else:
            self.rows = self.info["tables"][self.selector.current()]["rows"]
            self.head = [f"列 {i+1}" for i in range(len(self.rows[0]))]
            widths = [max(90, min(300, 32 + max(len(v) for v in col)*13)) for col in zip(*self.rows)]
        grid = self.grid_view
        grid.configure(columns=[f"c{i}" for i in range(len(self.head))])
        for i,(label,width) in enumerate(zip(self.head, widths)):
            grid.column(f"c{i}", width=round(width*self.app.scale_ui), anchor="w")
            grid.heading(f"c{i}", text=label, anchor="w")
        self.filter()

    def filter(self):
        grid = self.grid_view
        grid.delete(*grid.get_children())
        key = normalized(self.query.get().strip())
        for i, row in enumerate(self.rows):
            if key in normalized(" ".join(row)):
                grid.insert("", "end", iid=str(i), values=row)
        visible = grid.get_children()
        if visible:
            target = str(self.info["current"]) if self.kind == "pages" else ""
            chosen = target if target in visible else visible[0]
            grid.selection_set(chosen)
            grid.focus(chosen)
            grid.see(chosen)
        self.count.set(f"显示 {len(visible)} / {len(self.rows)} 行")
        self.state_changed()

    def state_changed(self, _event=None):
        selected = self.grid_view.selection()
        enabled, note = bool(selected), ""
        if selected:
            i = int(selected[0])
            if self.kind == "pages":
                enabled = "pixels" in self.info["sheets"][i]
                if not enabled:
                    note = "此页没有可用的内嵌图，请尝试同名 PDF。"
            elif self.kind == "texts":
                enabled = "at" in self.info["texts"][i] and len(selected) == 1
                note = self.rows[i][1] if enabled else "可复制文字。图页或纸张边界不确定时，无法在原图定位。"
            else:
                note = "    |    ".join(self.rows[i])[:160]
        self.action.configure(state="normal" if enabled else "disabled")
        self.note.set(note or ("选中行后按 Ctrl + C 复制。" if selected else "没有符合条件的记录。"))

    def activate(self, _event=None):
        selection = self.grid_view.selection()
        if not selection or self.action.instate(("disabled",)):
            return "break"
        if self.app.file != self.path or self.app.task or self.app.surface is not self.app.picture:
            self.note.set("视图已切换或正在加载，请重新打开。")
            return "break"
        i = int(selection[0])
        if self.kind == "pages":
            self.destroy()
            show_drawing(self.app, self.source, self.path.parent, dict(self.info, current=i))
        elif self.kind == "texts":
            self.destroy()
            center_text(self.app, self.info["texts"][i]["at"])
        else:
            self.copy()
        return "break"

    def copy(self, _event=None):
        from mesh_scene import text_field
        rows = [self.rows[int(i)] for i in self.grid_view.selection()]
        if rows:
            self.clipboard_clear()
            self.clipboard_append("\n".join("\t".join(text_field(v) for v in row) for row in rows))
            self.note.set(f"已复制 {len(rows)} 行。")
        return "break"

    def export(self):
        from properties_panel import write_table
        title = {"pages":"图页列表", "texts":"图中文字", "tables":"图纸明细表"}[self.kind]
        rows = self.rows if self.kind == "tables" else [self.head, *self.rows]
        try:
            target = write_table(self, title, rows)
            if target:
                self.note.set(f"已导出 {len(self.rows)} 行至 {target.name}。")
        except (OSError, ValueError) as exc:
            self.note.set(str(exc))
