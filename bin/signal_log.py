"""中文离线日志查看器。只在打开窗口时载入绘图依赖。"""
from __future__ import annotations

import csv
from functools import partial
import math
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import ImageTk
import numpy as np

from properties_panel import center_window
from signal_log_chart import INK, MUTED, LIGHT, PALE, AMBER, COLORS, export_png, render
from signal_log_data import Cancelled, MAX_CURVES, axis_for, difference, example, export_table, fmt, load, span_label

BLUE = COLORS[0]
NAVY = "#112b49"


def short(name, limit=26):
    return name if len(name) <= limit else name[:limit-7] + "…" + name[-6:]


def open_dialog(app, path=None):
    """Reuse this window for subsequent CSV opens without changing the model in view."""
    window = getattr(app, "signal_log_dialog", None)
    if window is None or not window.winfo_exists():
        window = app.signal_log_dialog = SignalWindow(app)
    window.deiconify()
    window.lift()
    if path is not None:
        window.read(path)
    return window


def _work(queue, stop, function, args):
    """No Tk objects are accessed or released by the worker."""
    try:
        queue.put((function(*args, stop=stop), None))
    except Cancelled:
        queue.put((None, "已取消。"))
    except (OSError, ValueError, csv.Error) as exc:
        queue.put((None, str(exc) if isinstance(exc, ValueError) else
                   "文件已存在，请换一个名称。" if isinstance(exc, FileExistsError) else
                   "文件无法读写，请检查位置和权限。"))
    except Exception:
        queue.put((None, "无法处理这份日志。请核对格式、数据大小和可用空间。"))


class SignalWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.transient(app)
        self.title("日志曲线    ·    Forma + F3D")
        center_window(self, app, 1190, 758)
        self.scale = app.scale_ui
        self.minsize(min(self.px(865), app.winfo_screenwidth()-42),
                     min(self.px(575), app.winfo_screenheight()-92))
        self.configure(bg=PALE)
        self.log = self.axis = self.chart = self.photo = self.job = None
        self.timer = self.poll = self.start_drag = self.mark = None
        self.comparing = False
        self.second = None
        self.selected = []
        self.history = []
        self.buttons = {}
        self.status = tk.StringVar(self)
        self.file_name = tk.StringVar(self, value="本机查看")
        self.hint = tk.StringVar(self)
        self.range_title = tk.StringVar(self)
        self.readout = tk.StringVar(self)
        self.filter = tk.StringVar(self)
        self.quality = tk.StringVar(self)
        self.count = tk.StringVar(self)
        self.info = tk.StringVar(self)
        self.x_name = tk.StringVar(self)
        self._layout()
        if getattr(app, "drop_enabled", False):
            try:
                handle = self.register(self.drop)
                for widget in (self, self.canvas, self.intro):
                    self.tk.call("tkdnd::drop_target", "register", str(widget), ("DND_Files",))
                    self.tk.call("bind", str(widget), "<<Drop:DND_Files>>", handle+" %D")
            except tk.TclError:
                pass
        self.bind("<Escape>", self.escape)
        self.bind("<Control-o>", lambda _: self.choose())
        self.bind("<Control-s>", lambda _: self.save("png"))
        self.bind("<Control-z>", lambda _: self.back())
        self.bind("<Left>", lambda _: self.key_pan(-1))
        self.bind("<Right>", lambda _: self.key_pan(1))
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.message("支持 CSV 和 TSV，文件最多 24 MiB。日志留在本机。")

    def px(self, n):
        return max(1, round(n*self.scale))

    def destroy(self):
        if self.job:
            self.job[1].set()
        for tag in (self.poll, self.timer):
            if tag:
                self.after_cancel(tag)
        self.job = self.poll = self.timer = None
        if getattr(self.app, "signal_log_dialog", None) is self:
            self.app.signal_log_dialog = None
        super().destroy()

    def escape(self, _=None):
        if self.job:
            self.cancel()
        elif self.start_drag:
            self.start_drag = None
            self.canvas.delete("selection")
        elif self.mark is not None or self.comparing:
            self.reset_cursor()
            self.message()
        else:
            self.destroy()
        return "break"

    def _layout(self):
        p = self.px
        header = tk.Frame(self, bg=NAVY, padx=p(15), pady=p(10))
        header.pack(fill="x")
        tk.Label(header, text="日志曲线", font=("Sans", 14, "bold"), bg=NAVY, fg="white").pack(side="left")
        self.btn(header, "打开日志", self.choose, True, "right")
        self.btn(header, "试用示例", self.demo, side="right")
        self.btn(header, "重读", self.reload, side="right")
        tk.Label(header, textvariable=self.file_name, bg=NAVY, fg="#d6e5fb", anchor="w",
                 width=1).pack(side="left", fill="x", expand=True, padx=p(16))

        foot = tk.Frame(self, bg="#e1ebf7", padx=p(13), pady=p(6))
        foot.pack(side="bottom", fill="x")
        self.cancel_btn = ttk.Button(foot, text="取消", width=-4, command=self.cancel)
        self.statusbar = tk.Label(foot, textvariable=self.status, bg="#e1ebf7", fg=MUTED,
                                  anchor="w", width=1, font=("Sans", 9))
        self.statusbar.pack(side="left", fill="x", expand=True)
        self.intro = tk.Frame(self, bg=PALE)
        self.intro.pack(expand=True, fill="both")
        card = tk.Frame(self.intro, bg="white", padx=p(36), pady=p(25), highlightthickness=1,
                        highlightbackground=LIGHT)
        card.place(relx=.5, rely=.48, anchor="center")
        tk.Label(card, text="把记录画成曲线", fg=INK, bg="white", font=("Sans", 17, "bold")).pack(anchor="w")
        tk.Label(card, text="对齐多列数值，放大一小段，查看峰值和时间间隔。", bg="white",
                 fg=MUTED).pack(anchor="w", pady=(p(3), p(15)))
        demo = example()
        preview, _ = render(demo, axis_for(demo, 0), [1], 0., 2425., p(610), p(154), self.scale)
        self.preview = ImageTk.PhotoImage(preview, master=card)
        tk.Label(card, image=self.preview, bg="white", bd=0).pack()
        tk.Label(card, text="上图是合成温室数据。可直接试用，也能打开自己的日志。",
                 bg="white", fg=MUTED, font=("Sans", 9)).pack(anchor="w", pady=(p(11), p(17)))
        row = tk.Frame(card, bg="white")
        row.pack(fill="x")
        ttk.Button(row, text="选择本地日志", style="Primary.TButton", command=self.choose).pack(side="left")
        ttk.Button(row, text="查看温室示例", command=self.demo).pack(side="left", padx=p(9))
        self.body = tk.Frame(self, bg=PALE)
        left = tk.Frame(self.body, width=p(232), bg="white", padx=p(13), pady=p(12))
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="横轴", font=("Sans", 10, "bold"), fg=INK, bg="white").pack(anchor="w")
        self.axis_box = ttk.Combobox(left, textvariable=self.x_name, state="readonly", width=10)
        self.axis_box.pack(fill="x", pady=(p(4), p(8)))
        self.axis_box.bind("<<ComboboxSelected>>", self.choose_axis)
        tk.Label(left, textvariable=self.info, fg=MUTED, bg="white", justify="left", anchor="w",
                 wraplength=p(203), font=("Sans", 9)).pack(anchor="w", fill="x")
        ttk.Separator(left).pack(fill="x", pady=p(12))
        tk.Label(left, textvariable=self.count, fg=INK, bg="white", font=("Sans", 10, "bold")).pack(anchor="w")
        self.search = ttk.Entry(left, textvariable=self.filter)
        self.search.pack(fill="x", pady=(p(6), p(3)))
        tk.Label(left, text="输入列名筛选，单击勾选", bg="white", fg=MUTED,
                 font=("Sans", 9)).pack(anchor="w")
        self.filter.trace_add("write", self.refresh_columns)
        self.gap_button = ttk.Button(left, text="定位下一处断档", command=self.next_gap)
        self.gap_button.pack(side="bottom", fill="x", pady=(p(5),0))
        self.missing_button = ttk.Button(left, text="定位下一处缺测", command=self.next_missing)
        self.missing_button.pack(side="bottom", fill="x", pady=(p(7),0))
        self.quality_label = tk.Label(left, textvariable=self.quality, bg="#ebf4ff", fg=INK,
                                      justify="left", anchor="w", wraplength=p(179), padx=p(9), pady=p(8),
                                      font=("Sans", 9))
        self.quality_label.pack(side="bottom", fill="x", pady=(p(10),0))
        table = ttk.Frame(left)
        table.pack(fill="both", expand=True, pady=(p(7),0))
        self.columns = ttk.Treeview(table, show="tree", height=3, selectmode="browse")
        self.columns.column("#0", width=p(175), minwidth=20, stretch=True)
        bar = ttk.Scrollbar(table, command=self.columns.yview)
        bar.pack(side="right", fill="y")
        self.columns.configure(yscrollcommand=bar.set)
        self.columns.pack(expand=True, fill="both")
        for n, c in enumerate(COLORS):
            self.columns.tag_configure(str(n), foreground=c, font=("Sans", 10, "bold"))
        self.columns.bind("<Button-1>", self.toggle_event)
        self.columns.bind("<space>", lambda _: self.toggle(self.columns.focus()))
        self.columns.bind("<Return>", lambda _: self.toggle(self.columns.focus()))
        self.columns.bind("<Motion>", self.column_hint)
        self.columns.bind("<Leave>", lambda _: self.message())
        area = tk.Frame(self.body, bg="white", padx=p(9), pady=p(8))
        area.pack(side="left", expand=True, fill="both", padx=(p(10),0))
        row = tk.Frame(area, bg="white")
        row.pack(fill="x", pady=(0,p(6)))
        self.btn(row, "完整范围", self.fit)
        self.btn(row, "上一步", self.back)
        self.btn(row, "放大", lambda: self.zoom(.65))
        self.btn(row, "缩小", lambda: self.zoom(1.6))
        self.btn(row, "导出图片", lambda: self.save("png"), True, "right")
        self.btn(row, "导出选段", lambda: self.save("csv"), side="right")
        band = tk.Frame(area, bg=PALE, padx=p(10), pady=p(6))
        band.pack(fill="x")
        tk.Label(band, textvariable=self.range_title, fg=INK, bg=PALE, font=("Sans", 10, "bold"),
                 width=1, anchor="w").pack(side="left", fill="x", expand=True)
        tk.Label(band, textvariable=self.hint, fg=MUTED, bg=PALE, font=("Sans", 9)).pack(side="right")
        self.value_bar = tk.Frame(area, bg="#eaf3ff", padx=p(9), pady=p(8))
        self.value_bar.pack(side="bottom", fill="x")
        read_head = tk.Frame(self.value_bar, bg="#eaf3ff")
        read_head.pack(fill="x")
        self.pair_button = self.btn(read_head, "两点差值", self.pair_mode, side="right")
        self.marker_label = tk.Label(read_head, bg="#eaf3ff", fg=INK, textvariable=self.readout,
                                     width=1, anchor="w", font=("Sans", 10))
        self.marker_label.pack(side="left", fill="x", expand=True)
        self.readings = tk.Frame(self.value_bar, bg="#eaf3ff")
        self.readings.pack(fill="x", pady=(p(5),0))
        self.canvas = tk.Canvas(area, bg="white", width=1, height=1, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.schedule())
        self.canvas.bind("<Motion>", self.motion)
        self.canvas.bind("<Leave>", self.leave)
        for button in (1, 2, 3):
            self.canvas.bind(f"<ButtonPress-{button}>", self.press)
            self.canvas.bind(f"<ButtonRelease-{button}>", self.release)
        self.canvas.bind("<Double-Button-1>", self.fit)
        self.canvas.bind("<Button-4>", lambda e: self.zoom(.72, e.x))
        self.canvas.bind("<Button-5>", lambda e: self.zoom(1/.72, e.x))
        self.canvas.bind("<MouseWheel>", lambda e: self.zoom(.72 if e.delta > 0 else 1/.72, e.x))
        self.buttons["重读"].state(["disabled"])

    def btn(self, parent, text, command, primary=False, side="left"):
        button = ttk.Button(parent, text=text, width=-2, command=command,
                            style="Primary.TButton" if primary else "TButton")
        button.pack(side=side, padx=self.px(3))
        self.buttons[text] = button
        return button

    def message(self, value="", error=False):
        self.status.set(value or "左键框选放大    ·    滚轮缩放    ·    右键拖动平移    ·    单击固定读数，再次单击清除")
        self.statusbar.configure(fg=AMBER if error else MUTED)

    def launch(self, function, args, done, note):
        if self.job:
            self.message("请先完成当前操作，或点“取消”。", True)
            return
        output, stop = SimpleQueue(), Event()
        self.job = output, stop, done
        self.cancel_btn.pack(side="right")
        self.message(note)
        for label in ("打开日志", "试用示例", "重读", "导出图片", "导出选段"):
            self.buttons[label].state(["disabled"])
        Thread(target=_work, args=(output, stop, function, args), daemon=True).start()
        self.poll = self.after(40, self.poll_result)

    def poll_result(self):
        self.poll = None
        queue, stop, done = self.job
        try:
            result, error = queue.get_nowait()
        except Empty:
            self.poll = self.after(40, self.poll_result)
            return
        self.job = None
        self.cancel_btn.pack_forget()
        for label in ("打开日志", "试用示例", "导出图片", "导出选段"):
            self.buttons[label].state(["!disabled"])
        if self.log and self.log.source:
            self.buttons["重读"].state(["!disabled"])
        if error:
            self.message(error + (" 保留原画面。" if self.log and done == self.show else ""), True)
        elif stop.is_set() and done == self.show:
            self.message("已取消读取。")
        else:
            done(result)

    def cancel(self):
        if self.job:
            self.job[1].set()
            self.message("正在取消…")

    def drop(self, text):
        from urllib.parse import urlsplit, unquote
        if not self.job:
            try:
                paths = self.tk.splitlist(text)
                if len(paths) == 1:
                    raw = paths[0]
                    if raw.startswith("file://"):
                        uri = urlsplit(raw)
                        raw = unquote(uri.path) if uri.netloc in ("", "localhost") else ""
                    path = Path(raw)
                    if path.is_absolute() and path.suffix.lower() in (".csv", ".tsv"):
                        self.read(path)
                        return "copy"
            except (tk.TclError, ValueError, OSError):
                pass
        self.message("请一次拖入一份本机 CSV 或 TSV 日志。", True)
        return "refuse_drop"

    def choose(self):
        if not self.job:
            chosen = filedialog.askopenfilename(parent=self, title="选择本机日志",
                           filetypes=[("日志文件", "*.csv *.CSV *.tsv *.TSV"), ("全部文件", "*")])
            if chosen:
                self.read(chosen)

    def read(self, path):
        self.launch(load, (Path(path),), self.show, "正在读取本机日志…")

    def demo(self):
        if not self.job:
            self.show(example())

    def reload(self):
        if self.log and self.log.source:
            self.read(self.log.source)

    def show(self, log):
        self.log = log
        self.file_name.set(f"{log.name}     ·     {log.size:,} 行     ·     {log.encoding}")
        self.title(f"{log.name}    ·    日志曲线")
        self.intro.pack_forget()
        self.body.pack(expand=True, fill="both")
        self.buttons["重读"].state(["!disabled" if log.source else "disabled"])
        self.indices = [None] + [i for i, kind in enumerate(log.kinds) if kind]
        self.axis_box.configure(values=["按行号"]+[log.names[i] for i in self.indices[1:]])
        self.selected = []
        self.invalid = [int(np.count_nonzero(~np.isfinite(y))) for y in self.log.values]
        self.choose_axis(default=log.suggested_axis)
        self.filter.set("")

    def choose_axis(self, event=None, default=None):
        index = self.indices[self.axis_box.current()] if event else default
        axis = self.axis = axis_for(self.log, index)
        self.axis_box.current(self.indices.index(axis.index))
        self.selected = [k for k in self.selected if k != axis.index] or [
            k for k in self.log.numeric if k != axis.index][:2]
        self.history = []
        self.lo, self.hi = float(axis.x[0]), float(axis.x[-1])
        self.gap_no = -1
        self.gap_button.state(["!disabled" if len(axis.gaps) else "disabled"])
        info = ("横轴按原文件行序显示" if axis.index is None else
                f"间隔中位数   {fmt(axis.typical, 6)} {axis.unit}")
        self.info.set(info)
        self.refresh_columns()
        self.update_quality()
        self.rebuild_values()
        self.message("已改用行号。"+axis.reason+"。" if axis.reason else "", bool(axis.reason))
        self.schedule()

    def refresh_columns(self, *_):
        if not self.log or not self.axis:
            return
        self.columns.delete(*self.columns.get_children())
        self.count.set(f"显示列    {len(self.selected)} / {MAX_CURVES}")
        key = self.filter.get().casefold().strip()
        for k in self.log.numeric:
            name = self.log.names[k]
            if k == self.axis.index or key not in name.casefold():
                continue
            chosen = k in self.selected
            self.columns.insert("", "end", iid=str(k), text=("✓  " if chosen else "     ") + short(name, 17),
                                tags=[str(self.selected.index(k))] if chosen else [])

    def column_hint(self, event):
        index = self.columns.identify_row(event.y)
        if index and not self.job:
            self.message(f"{self.log.names[int(index)]}    ·    全列缺测或无效  {self.invalid[int(index)]:,} 行")

    def update_quality(self):
        a = self.axis
        total = sum(self.invalid[k] for k in self.selected)
        self.missing_no = -1
        self.missing = np.empty(0,dtype=int)
        if total:
            missing = ~np.isfinite(self.log.values[self.selected[0]])
            for k in self.selected[1:]:
                missing |= ~np.isfinite(self.log.values[k])
            self.missing = np.flatnonzero(missing & np.r_[True, ~missing[:-1]])
        self.missing_button.state(["!disabled" if total else "disabled"])
        bits = [a.reason+"，按行号显示"] if a.reason else []
        if self.log.malformed:
            bits.append(f"列数不符  {self.log.malformed:,} 行")
        if total:
            bits.append(f"所选列缺测或无效  {total:,} 格")
        if len(a.repeats):
            bits.append(f"横轴重复  {len(a.repeats):,} 处")
        if len(a.gaps):
            bits.append(f"间隔超 3 倍  {len(a.gaps):,} 处")
        self.quality.set("\n".join(bits or ["当前所选列未发现缺测或断档"]))
        self.quality_label.configure(bg="#fff4e6" if bits else "#eef6ff", fg=AMBER if bits else MUTED)

    def toggle_event(self, event):
        index = self.columns.identify_row(event.y)
        if index:
            self.toggle(index)
        return "break"

    def toggle(self, index):
        if not index:
            return "break"
        k = int(index)
        if k in self.selected:
            if len(self.selected) == 1:
                self.message("请保留至少一列。可以先勾选要看的其他列。", True)
                return "break"
            self.selected.remove(k)
        else:
            if len(self.selected) >= MAX_CURVES:
                self.message("最多同时看四条曲线，请先取消一列。", True)
                return "break"
            self.selected.append(k)
        self.refresh_columns()
        self.update_quality()
        self.columns.focus_set()
        self.columns.focus(index)
        self.columns.see(index)
        self.rebuild_values()
        self.schedule()
        self.message()
        return "break"

    def rebuild_values(self):
        for widget in self.readings.winfo_children():
            widget.destroy()
        self.boxes = []
        for n, k in enumerate(self.selected):
            box = tk.Label(self.readings, fg=COLORS[n], bg="#eaf3ff", anchor="w",
                           width=1, font=("Sans", 10, "bold"))
            box.pack(side="left", fill="x", expand=True)
            self.boxes.append(box)
        self.reset_cursor()

    def pair_mode(self):
        if not self.chart:
            return
        if self.comparing:
            self.reset_cursor()
            self.message()
            return
        self.comparing = True
        self.second = None
        self.pair_button.configure(text="清除选点")
        self.message("单击选择 A、B 两点，差值为 B 减 A。点“导出图片”保留对照表，Esc 清除。")
        if self.mark is None:
            self.canvas.delete("cursor")
            self.readout.set("请在曲线上单击第一个位置 A")
            for k, box in zip(self.selected, self.boxes):
                box.configure(text=short(self.log.names[k], 12)+"   —")
        else:
            self.show_pair()

    def show_pair(self, preview=None):
        if self.mark is None or not self.chart:
            return
        a, b = self.mark, self.second if self.second is not None else preview
        chart, axis, log = self.chart, self.axis, self.log
        self.canvas.delete("cursor")
        for n, letter, color in ((a, "A", BLUE), (b, "B", "#ad4811")):
            if n is None:
                continue
            x = chart.pos(axis.x[n])
            y0, y1 = chart.tracks[0].top, chart.bottom
            self.canvas.create_line(x, y0, x, y1, fill=color, width=self.px(1.5),
                                    dash=(self.px(5),self.px(3)), tags="cursor")
            y = y0+self.px(11) if letter=="A" else y1-self.px(11)
            r = self.px(10)
            self.canvas.create_rectangle(x-r,y-r,x+r,y+r, fill=color, outline="", tags="cursor")
            self.canvas.create_text(x,y,text=letter,fill="white",font=("Sans",9,"bold"), tags="cursor")
            r = self.px(4)
            for track in chart.tracks:
                value = log.values[track.index][n]
                if math.isfinite(value):
                    y = track.point(value)
                    self.canvas.create_oval(x-r, y-r, x+r, y+r, fill=color, outline="white", tags="cursor")
        if b is None:
            self.readout.set(f"A    {axis.label(log,a)}    ·    再单击一个位置 B")
        else:
            self.readout.set(f"A {a+1:,} 行    B {b+1:,} 行    ·    B − A    ·    {span_label(log,axis,a,b)}")
        for k, box in zip(self.selected, self.boxes):
            value = log.readout(k,a) if b is None else difference(log,k,a,b)
            box.configure(text=value+"    "+short(log.names[k],11))

    def reset_cursor(self):
        self.mark = self.second = None
        self.comparing = False
        self.pair_button.configure(text="两点差值")
        self.canvas.delete("cursor")
        self.readout.set("移动鼠标查看各列原始读数    ·    单击固定，按 Esc 清除")
        for k, box in zip(self.selected, self.boxes):
            box.configure(text=short(self.log.names[k], 12)+"   —")

    def schedule(self, ms=25):
        self.chart = None
        self.start_drag = None
        self.canvas.delete("selection", "cursor")
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(ms, self.paint)

    def paint(self):
        self.timer = None
        if not self.log:
            return
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 140 or h < 80:
            return
        # Constrain backing buffers on unusually large displays.
        ratio = min(1., 6000 / w, 3500 / h)
        args = (self.log, self.axis, self.selected, self.lo, self.hi)
        try:
            image, self.chart = render(*args, round(w*ratio), round(h*ratio), self.scale*ratio)
        except ValueError as exc:
            self.message(str(exc), True)
            return
        self.photo = ImageTk.PhotoImage(image, master=self.canvas)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        start, end = self.axis.limits(self.lo, self.hi)
        self.range_title.set(f"第 {start+1:,} 至 {end:,} 行    ·    {end-start:,} 个采样点")
        span = fmt(self.hi-self.lo, 7)
        self.hint.set(("范围内统计" if self.axis.index is None else f"跨度  {span} {self.axis.unit}    ·    范围内统计"))
        self.buttons["上一步"].state(["!disabled" if self.history else "disabled"])
        if self.comparing:
            self.show_pair()
        elif self.mark is not None:
            self.show_cursor(self.mark)

    def show_cursor(self, index):
        chart, log, axis = self.chart, self.log, self.axis
        if not chart:
            return
        x = chart.pos(axis.x[index])
        self.canvas.delete("cursor")
        if not chart.left-1 <= x <= chart.right+1:
            self.reset_cursor()
            return
        self.canvas.create_line(x, chart.tracks[0].top, x, chart.bottom, fill="#517097",
                                width=self.px(1), dash=(self.px(4), self.px(3)), tags="cursor")
        text = f"第 {index+1:,} 行"
        if axis.index is not None:
            text += "     ·     " + axis.label(log, index)
            if index > 0:
                text += f"     ·     距前一点  {fmt(axis.x[index]-axis.x[index-1])} {axis.unit}"
        self.readout.set(text + ("     ·     已固定" if self.mark is not None else ""))
        radius = self.px(4)
        for k, track, box in zip(self.selected, chart.tracks, self.boxes):
            value = log.values[k][index]
            if math.isfinite(value):
                y = track.point(value)
                self.canvas.create_oval(x-radius, y-radius, x+radius, y+radius,
                                        width=self.px(2), outline="white", fill=track.color, tags="cursor")
            name = short(log.names[k], 11)
            box.configure(text=log.readout(k, index)+"    "+name)

    def index_at(self, x):
        start, end = self.axis.limits(self.lo, self.hi)
        return max(start, min(end-1, self.axis.nearest(self.chart.x_at(x))))

    def leave(self, _=None):
        if self.comparing:
            self.show_pair()
        elif self.mark is None and not self.start_drag and self.log:
            self.reset_cursor()

    def press(self, event):
        if not self.chart:
            return
        self.canvas.focus_set()
        self.start_drag = event.x, event.num

    def motion(self, event):
        chart = self.chart
        if not chart:
            return
        if self.start_drag is not None:
            start, button = self.start_drag
            canvas = self.canvas
            canvas.delete("selection")
            if abs(event.x-start) < self.px(4):
                return
            if button == 1:
                left = max(chart.left, min(chart.right, start))
                right = max(chart.left, min(chart.right, event.x))
                canvas.create_rectangle(left, chart.tracks[0].top, right, chart.bottom,
                                        outline=BLUE, width=self.px(1), fill="#9cc8fa",
                                        stipple="gray25", tags="selection")
            else:
                canvas.create_line(start, event.y, event.x, event.y, arrow="last", fill=BLUE,
                                   width=self.px(3), tags="selection")
        elif self.comparing:
            if self.mark is not None and self.second is None:
                self.show_pair(self.index_at(event.x) if chart.left <= event.x <= chart.right else None)
        elif self.mark is None:
            if chart.left <= event.x <= chart.right:
                self.show_cursor(self.index_at(event.x))
            else:
                self.reset_cursor()

    def release(self, event):
        if not self.start_drag or not self.chart:
            return
        start, button = self.start_drag
        self.start_drag = None
        self.canvas.delete("selection")
        if abs(event.x - start) < self.px(4):
            if self.comparing:
                if button != 1 or not self.chart.left <= event.x <= self.chart.right:
                    return
                index = self.index_at(event.x)
                if self.mark is None or self.second is not None:
                    self.mark, self.second = index, None
                    self.message("已选 A，再点一个位置 B。")
                elif self.mark != index:
                    self.second = index
                    self.message("下方显示各列差值 B 减 A。导出图片可保留原始读数和差值，Esc 清除。")
                else:
                    self.message("这里仍是 A 点。请选择另一个采样点。", True)
                self.show_pair()
            elif self.mark is not None:
                self.reset_cursor()
            else:
                self.mark = self.index_at(event.x)
                self.show_cursor(self.mark)
        elif button == 1:
            lo, hi = sorted((self.chart.x_at(start), self.chart.x_at(event.x)))
            self.set_view(lo, hi)
        else:
            self.pan((start-event.x)/(self.chart.right-self.chart.left))

    def set_view(self, lo, hi, *, remember=True):
        if not self.log:
            return
        x = self.axis.x
        start, end = float(x[0]), float(x[-1])
        if lo < start:
            hi += start-lo
            lo = start
        if hi > end:
            lo = max(start, lo-(hi-end))
            hi = end
        i, j = self.axis.limits(lo, hi)
        if i >= j or not hi > lo or (j-i < 2 and (hi-lo) < self.axis.typical*.5):
            self.message("这段范围没有足够采样点，请扩大一点。", True)
            return
        if lo == self.lo and hi == self.hi:
            return
        if remember:
            self.history.append((self.lo, self.hi))
            del self.history[:-32]
        self.lo, self.hi = float(lo), float(hi)
        self.reset_cursor()
        self.message()
        self.schedule(10)

    def fit(self, _=None):
        if self.comparing and _ is not None:
            self.press(_)
            return "break"
        if self.log:
            self.set_view(float(self.axis.x[0]), float(self.axis.x[-1]))

    def back(self):
        if self.history:
            self.set_view(*self.history.pop(), remember=False)

    def zoom(self, factor, x=None):
        if not self.log:
            return
        point = self.chart.x_at(x) if self.chart and x is not None else self.lo+(self.hi-self.lo)*.5
        self.set_view(point + (self.lo-point)*factor, point+(self.hi-point)*factor)

    def key_pan(self, direction):
        if self.focus_get() is self.canvas and self.log:
            self.pan(.20*direction)

    def pan(self, fraction):
        delta = (self.hi-self.lo)*fraction
        self.set_view(self.lo+delta, self.hi+delta)

    def next_missing(self):
        if not len(self.missing):
            return
        self.missing_no = (self.missing_no+1) % len(self.missing)
        k = int(self.missing[self.missing_no])
        a = self.axis
        st, en = a.x[max(k-25,0)], a.x[min(k+24,self.log.size-1)]
        if st == en:
            st, en = st-a.typical, en+a.typical
        self.set_view(float(st),float(en))
        self.reset_cursor()
        self.mark = k
        self.show_cursor(k)
        self.message(f"缺测段 {self.missing_no+1} / {len(self.missing)}    ·    "
                     f"第 {k+1} 行起，所选列出现缺测或无效读数。", True)

    def next_gap(self):
        a = self.axis
        if not len(a.gaps):
            return
        self.gap_no = (self.gap_no + 1) % len(a.gaps)
        k = a.gaps[self.gap_no]
        st = a.x[max(k-25, 0)]
        en = a.x[min(k+24, self.log.size-1)]
        self.set_view(float(st), float(en))
        self.reset_cursor()
        self.mark = k
        self.show_cursor(k)
        self.message(f"断档 {self.gap_no+1} / {len(a.gaps)}    ·    第 {k}、{k+1} 行间隔"
                     f" {fmt(a.x[k]-a.x[k-1])} {a.unit}，超过正间隔中位数的 3 倍。", True)

    def save(self, kind):
        if self.job or not self.log:
            return
        title = "当前范围曲线" if kind == "png" else "当前范围所选数值列"
        target = filedialog.asksaveasfilename(parent=self, title="导出"+title+"，使用新文件名",
            initialfile=short(Path(self.log.name).stem, 36)+"-"+title+"."+kind,
            defaultextension="."+kind, filetypes=[(kind.upper(), "*."+kind)], confirmoverwrite=False)
        if not target:
            return
        args = (Path(target), self.log, self.axis, list(self.selected), self.lo, self.hi)
        pair = (self.mark, self.second) if self.second is not None else None
        self.launch(partial(export_png, pair=pair) if kind == "png" else export_table, args,
                    self.saved, "正在导出"+title+"…")

    def saved(self, path):
        self.message(f"已另存 {path.name}    ·    " +
                     ("仅含导出时范围内的横轴和勾选数值列，缺测留空。" if path.suffix.lower() == ".csv" else
                      "图片保留导出时范围内的曲线与统计。"))

