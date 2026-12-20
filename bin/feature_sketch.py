"""编辑单个 STEP 特征的轮廓草图和孔口。预览始终由独立的实体工具计算。"""
from __future__ import annotations

from copy import deepcopy
import math
import tkinter as tk
from tkinter import ttk

from feature_profiles import (check_path, parse_points, path_bends, points_text,
                              signed_area, sink_depth, template, template_names, valid_number)

INK = "#173653"
BLUE = "#145cc2"
TEAL = "#087f78"
MUTED = "#4b627d"
ALERT = "#a3431d"
FILL = "#cfe3ff"
GRID = "#e1eaf5"


def number_label(value):
    return f"{value:.8g}"


def set_text(entry, value):
    entry.delete(0, "end")
    entry.insert(0, str(value))


def command(frame, title, callback):
    return ttk.Button(frame, text=title, command=callback, width=-2)


def paint_line(canvas, pts, **kw):
    return canvas.create_line(*[value for p in pts for value in p], **kw)


class ProfileEditor(ttk.Frame):
    """2D editor in local coordinates. Changing faces keeps the local coordinates unchanged."""
    def __init__(self, parent, kind, xy, entries, points, scale):
        super().__init__(parent)
        self.scale = scale
        self.mode = mode = kind.split("_")[0]
        self.kind = kind
        self.coords = {
            "revolve": ("半径 R", "轴向距离"),
            "sweep": ("侧向偏移", "法向距离"),
        }.get(mode, tuple("相对 "+v.upper() for v in xy))
        self.fields = entries
        self.active = "points"
        self.indices = {"points": 0, "top_points": 0}
        self.profiles = deepcopy(points) if points else template(mode)
        self.previous = []
        self.following = []
        self.origin = self.ratio = self.dragging = None
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        title = {"sweep": "扫描路径", "revolve": "轴向截面"}.get(mode, "截面草图")
        ttk.Label(bar, text=title, style="Heading.TLabel").pack(side="left")
        self.choice = ttk.Combobox(bar, state="readonly", width=9, values=template_names(mode))
        self.choice.set("换模板" if points else template_names(mode)[0])
        self.choice.pack(side="left", padx=(10, 0))
        self.choice.bind("<<ComboboxSelected>>", self.preset)
        self.undo_btn = command(bar, "撤销", self.undo)
        self.undo_btn.pack(side="right")
        self.redo_btn = command(bar, "重做", self.redo)
        self.redo_btn.pack(side="right", padx=3)
        self.resize_btn = command(bar, "改大小", self.resize_dialog)
        self.resize_btn.pack(side="right")
        row = ttk.Frame(self)
        row.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self.info = tk.StringVar(self)
        if mode == "loft":
            self.section = tk.StringVar(self, self.active)
            for key, name in (("points", "起始"), ("top_points", "终止")):
                ttk.Radiobutton(row, text=name, value=key, variable=self.section, command=self.section_changed
                                ).pack(side="left", padx=(0, 4))
        ttk.Label(row, textvariable=self.info, foreground=BLUE).pack(side="left")
        self.snap = tk.StringVar(self, "1")
        self.spacing = ttk.Combobox(row, textvariable=self.snap, values=("1", "0.5", "0.1", "0.01", "自由"),
                                    state="readonly", width=5)
        self.spacing.pack(side="right")
        ttk.Label(row, text="吸附 mm ", foreground=MUTED).pack(side="right")
        canvas = self.canvas = tk.Canvas(self, bg="#f7faff", width=round(465*scale), height=round(218*scale),
                                         highlightbackground="#d7e2ee", highlightthickness=1,
                                         cursor="crosshair", takefocus=True)
        canvas.grid(row=2, column=0, sticky="nsew")
        canvas.bind("<Configure>", lambda _: self.redraw())
        canvas.bind("<Button-1>", self.press)
        canvas.bind("<B1-Motion>", self.motion)
        canvas.bind("<ButtonRelease-1>", self.release)
        canvas.bind("<Double-Button-1>", self.add_at_mouse)
        canvas.bind("<Button-3>", self.remove_at_mouse)
        canvas.bind("<Delete>", lambda _: self.remove_point())
        for key, move in (("Left", (-1,0)), ("Right", (1,0)), ("Up", (0,1)), ("Down", (0,-1))):
            canvas.bind("<"+key+">", lambda _, v=move:self.nudge(*v))
        row = ttk.Frame(self)
        row.grid(row=3, column=0, sticky="ew", pady=(7, 2))
        self.which = ttk.Combobox(row, state="readonly", width=4)
        self.which.pack(side="left")
        self.which.bind("<<ComboboxSelected>>", self.select_row)
        self.vertex = []
        for label in self.coords:
            ttk.Label(row, text=label, foreground=MUTED).pack(side="left", padx=(6, 3))
            e = ttk.Entry(row, width=8)
            e.pack(side="left", expand=True, fill="x")
            e.bind("<Return>", lambda _: (self.set_vertex(), "break")[-1])
            self.vertex.append(e)
        self.set_btn = command(row, "改点", self.set_vertex)
        self.set_btn.pack(side="right", padx=(5, 0))
        row = ttk.Frame(self)
        row.grid(row=4, column=0, sticky="ew", pady=(4, 5))
        self.bulk_btn = command(row, "坐标表", self.bulk)
        self.bulk_btn.pack(side="left")
        self.add_btn = command(row, "插入点", self.insert_point)
        self.add_btn.pack(side="left", padx=(4, 0))
        self.del_btn = command(row, "删点", self.remove_point)
        self.del_btn.pack(side="left", padx=4)
        self.fit_btn = command(row, "适合窗口", self.redraw)
        self.fit_btn.pack(side="right")
        if mode == "loft":
            command(row, "复制到另一面", self.copy_to_other).pack(side="right", padx=4)
        self.status = tk.StringVar(self)
        self.note = tk.Label(self, textvariable=self.status, foreground=MUTED, anchor="nw",
                             bg="white", justify="left", height=2, wraplength=round(466*scale))
        self.note.grid(row=5, column=0, sticky="ew")
        self.bind("<Configure>", lambda e: self.note.configure(wraplength=max(80,e.width-10)))
        self.toplevel = self.winfo_toplevel()
        self.update_state()
        for entry in entries.values():
            entry.bind("<KeyRelease>", lambda _: self.redraw(), add="+")

    @property
    def points(self):
        return self.profiles[self.active]

    @property
    def index(self):
        return self.indices[self.active]

    @index.setter
    def index(self, value):
        self.indices[self.active] = value

    def snapshot(self):
        return deepcopy((self.profiles, self.active, self.indices))

    def before_change(self, previous=None):
        self.previous.append(previous or self.snapshot())
        self.previous = self.previous[-60:]
        self.following.clear()

    def restore(self, snapshot):
        self.profiles, self.active, self.indices = snapshot
        if self.mode == "loft":
            self.section.set(self.active)
        self.choice.set("换模板")
        self.update_state()

    def undo(self):
        if self.previous:
            self.following.append(self.snapshot())
            self.restore(self.previous.pop())

    def redo(self):
        if self.following:
            self.previous.append(self.snapshot())
            self.restore(self.following.pop())

    def update_state(self):
        for button, enabled in [(self.undo_btn, self.previous), (self.redo_btn, self.following),
                                (self.del_btn, len(self.points)>(2 if self.mode == "sweep" else 3)),
                                (self.add_btn, len(self.points)<(24 if self.mode == "sweep" else 48))]:
            button.state(["!disabled" if enabled else "disabled"])
        if self.mode == "sweep":
            self.add_btn.configure(text="末尾加点")
        self.which["values"] = [f"{i+1}  " for i in range(len(self.points))]
        self.sync()
        self.redraw()

    def sync(self):
        self.index = min(max(0, self.index), len(self.points)-1)
        self.which.current(self.index)
        for e, v in zip(self.vertex, self.points[self.index]):
            set_text(e, v)

    def before_select(self):
        try:
            self.commit_fields()
            return True
        except ValueError as exc:
            self.input_error(str(exc))
            return False

    def section_changed(self):
        if not self.before_select():
            self.section.set(self.active)
            return
        self.active = self.section.get()
        self.update_state()

    def select_row(self, _event):
        selected = self.which.current()
        if not self.before_select():
            self.which.current(self.index)
            return
        self.index = selected
        self.sync()
        self.redraw()

    def preset(self, _=None):
        self.before_change()
        self.profiles = template(self.mode, self.choice.get())
        self.indices = {"points": 0, "top_points": 0}
        self.update_state()

    def copy_to_other(self):
        if not self.before_select():
            return
        self.before_change()
        self.profiles["top_points" if self.active == "points" else "points"] = deepcopy(self.points)
        self.update_state()

    def input_error(self, message):
        self.note.configure(foreground=ALERT)
        self.status.set(message)

    def pending(self):
        try:
            values = [float(e.get().strip()) for e in self.vertex]
            if not all(valid_number(v) for v in values):
                raise ValueError
        except (ValueError, OverflowError):
            raise ValueError("请给选中的点填写两个有限数字。") from None
        return values if values != self.points[self.index] else None

    def commit_fields(self):
        values = self.pending()
        if values:
            self.change_vertex(values)

    def set_vertex(self):
        try:
            self.commit_fields()
        except ValueError as e:
            self.input_error(str(e))
            return
        self.redraw()

    def change_vertex(self, coords):
        if self.mode == "sweep" and ((self.index == 0 and coords != [0,0]) or
                                     (self.index == 1 and coords[0] != 0)):
            raise ValueError("扫描从原点开始，第二点仅能沿法线移动。")
        self.before_change()
        self.points[self.index] = coords
        self.choice.set("换模板")
        self.update_state()

    def nudge(self, du, dv):
        step = .01 if self.snap.get() == "自由" else float(self.snap.get())
        x, y = self.points[self.index]
        try:
            self.change_vertex([round(x+du*step, 8),round(y+dv*step, 8)])
        except ValueError as e:
            self.input_error(str(e))
        return "break"

    def nearest(self, event):
        distances = [math.dist(self.view(p),(event.x,event.y)) for p in self.points]
        near = min(distances)
        return distances.index(near) if near <= max(12, self.scale*10) else None

    def press(self, event):
        near = self.nearest(event)
        if not self.before_select():
            return
        self.canvas.focus_set()
        if near is not None:
            self.index = near
            self.dragging = self.snapshot(), event.x, event.y
            self.sync()
            self.redraw(fit=False)

    def to_grid(self, event):
        values = [(event.x-self.origin[0])/self.ratio, (self.origin[1]-event.y)/self.ratio]
        if self.snap.get() != "自由":
            step = float(self.snap.get())
            values = [round(t/step)*step for t in values]
        return [round(t,6) for t in values]

    def motion(self, event):
        if self.dragging is None:
            return
        _, x, y = self.dragging
        if math.hypot(x-event.x, y-event.y)<2:
            return
        u, v = self.to_grid(event)
        if self.mode == "sweep":
            if self.index == 0:
                return
            if self.index == 1:
                u = 0
            v = max(v,0)
        elif self.mode == "revolve":
            u, v = max(u,0), max(v,0)
        if not all(valid_number(a) for a in (u,v)):
            return
        self.points[self.index] = [u,v]
        self.sync()
        self.redraw(fit=False)

    def release(self, _):
        if self.dragging:
            previous, *_ = self.dragging
            self.dragging = None
            if previous[0] != self.profiles:
                self.before_change(previous)
                self.choice.set("换模板")
                self.update_state()

    def insert_point(self, coordinates=None):
        if not self.before_select():
            return
        if len(self.points) >= (24 if self.mode == "sweep" else 48):
            self.input_error("顶点数量已达上限。")
            return
        if self.mode == "sweep":
            after = len(self.points)-1
            a, b = self.points[-2:]
            new = [b[0]+4, b[1]] if abs(a[0]-b[0])<1.e-6 else [b[0], b[1]+4]
        else:
            after = self.index
            a, b = self.points[after], self.points[(after+1) % len(self.points)]
            new = [round((x+y)/2,6) for x, y in zip(a,b)]
        self.before_change()
        self.index = after+1
        self.points.insert(self.index, coordinates if coordinates is not None else new)
        self.choice.set("换模板")
        self.update_state()
        if not coordinates:
            self.note.configure(foreground=BLUE)
            self.status.set("已插入新点，拖动它或输入坐标后按回车。")

    def add_at_mouse(self, event):
        self.dragging = None
        if self.nearest(event) is None:
            self.insert_point(self.to_grid(event))

    def remove_at_mouse(self, event):
        near = self.nearest(event)
        if near is not None:
            self.index = near
            self.remove_point()

    def remove_point(self):
        if len(self.points) <= (2 if self.mode == "sweep" else 3):
            self.input_error("需要保留足够的顶点。")
            return
        if self.mode == "sweep" and self.index == 0:
            self.input_error("扫描路径需保留起点。")
            return
        self.before_change()
        self.points.pop(self.index)
        self.choice.set("换模板")
        self.update_state()

    def popup(self, title):
        popup = tk.Toplevel(self)
        popup.title(title)
        popup.transient(self.toplevel)
        popup.grab_set()
        box = ttk.Frame(popup, padding=14)
        box.pack(fill="both", expand=True)

        def close():
            popup.destroy()
            self.toplevel.grab_set()
        popup.close = close
        popup.protocol("WM_DELETE_WINDOW", close)
        popup.bind("<Escape>", lambda _: close())
        return popup, box

    def bulk(self):
        if not self.before_select():
            return
        popup, box = self.popup("编辑坐标表")
        suffix = "点不闭合，按顺序连接。" if self.mode == "sweep" else "自动闭合，不需要重复起点。"
        ttk.Label(box, text="每行两个数字，用空格或逗号分隔。"+suffix).pack(anchor="w", pady=(0,6))
        ttk.Label(box, text="    ·    ".join(self.coords)+"     mm", foreground=BLUE).pack(anchor="w")
        line = ttk.Frame(box)
        line.pack(fill="both", expand=True, pady=6)
        popup.entry = text = tk.Text(line, width=38, height=10, wrap="none", undo=True, padx=6, pady=3,
                                     highlightthickness=1, bg="#f7faff", fg=INK, relief="flat")
        bar = ttk.Scrollbar(line, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", points_text(self.points))
        note = tk.StringVar(popup, "可以直接粘贴表格中的两列坐标。")
        ttk.Label(box, textvariable=note, foreground=MUTED, wraplength=round(370*self.scale)).pack(anchor="w")

        def apply():
            try:
                pts = parse_points(text.get("1.0", "end-1c"), self.mode)
                check_path(pts, self.mode)
            except ValueError as error:
                note.set(str(error))
                return
            self.before_change()
            self.profiles[self.active] = pts
            self.index = 0
            self.choice.set("换模板")
            self.update_state()
            popup.close()

        popup.confirm = ttk.Button(box, text="使用这些点", command=apply, style="Primary.TButton")
        popup.confirm.pack(side="right", pady=(8,0))
        command(box, "取消", popup.close).pack(side="left", pady=(8,0))
        popup.bind("<Control-Return>", lambda _: apply())
        text.focus_set()
        return popup

    def resize_dialog(self):
        if not self.before_select():
            return
        popup, box = self.popup("更改截面尺寸")
        points = self.points
        low = [min(q[i] for q in points) for i in (0,1)]
        high = [max(q[i] for q in points) for i in (0,1)]
        extents = high if self.mode == "revolve" else [b-a for a,b in zip(low,high)]
        labels = ("最大半径", "轴向距离") if self.mode == "revolve" else [coord+" 跨度" for coord in self.coords]
        popup.sizes = []
        for i, (value,label) in enumerate(zip(extents,labels)):
            row = ttk.Frame(box)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label+"   mm").pack(side="left")
            e = ttk.Entry(row, width=14)
            e.pack(side="right", padx=(12,0))
            e.insert(0, number_label(value))
            if value <= 1e-6:
                e.state(["disabled"])
            popup.sizes.append(e)
        lock = tk.BooleanVar(popup, False)
        if min(extents) > 1e-6:
            ttk.Checkbutton(box, text="等比例缩放", variable=lock).pack(anchor="w", pady=5)
        tip = tk.StringVar(popup, "以轮廓原点缩放。放样时只修改当前截面。")
        ttk.Label(box, textvariable=tip, foreground=MUTED, wraplength=round(300*self.scale)).pack(anchor="w")

        def apply():
            try:
                values = [float(e.get()) for e in popup.sizes]
                if not all(valid_number(n) for n in values):
                    raise ValueError
                factors = [v/original if original > 1e-6 else 1 for v, original in zip(values, extents)]
                if min(factors) <= 1e-8:
                    raise ValueError
                if lock.get():
                    factor = max(factors, key=lambda f: abs(f-1))
                    factors = [factor, factor]
                pts = [[round(t*f, 8) for t, f in zip(pt, factors)] for pt in points]
                check_path(pts, self.mode)
            except (ValueError, OverflowError):
                tip.set("请输入有效正数。缩放后每条边均需保留有效长度。")
                return
            self.before_change()
            self.profiles[self.active] = pts
            self.choice.set("换模板")
            self.update_state()
            popup.close()
        popup.confirm = ttk.Button(box, text="应用尺寸", command=apply, style="Primary.TButton")
        popup.confirm.pack(side="right", pady=(12,0))
        command(box, "取消", popup.close).pack(side="left", pady=(12,0))
        popup.bind("<Return>", lambda _: apply())
        focus = popup.sizes[1 if extents[0]<=1e-6 else 0]
        focus.focus_set()
        focus.selection_range(0, "end")
        return popup

    def view(self, p):
        return self.origin[0]+p[0]*self.ratio, self.origin[1]-p[1]*self.ratio

    def redraw(self, fit=True):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w<20 or h<20:
            return
        s = self.scale
        pts = [q for item in self.profiles.values() for q in item]+[[0,0]]
        if fit or not self.ratio:
            left, bottom = [min(pt[i] for pt in pts) for i in (0,1)]
            right, top = [max(pt[i] for pt in pts) for i in (0,1)]
            self.ratio = max(1e-7, min(max(20, w-102*s)/max(1,right-left),max(20,h-56*s)/max(1,top-bottom)))
            self.origin = (w/2-self.ratio*(left+right)/2,h/2+self.ratio*(bottom+top)/2)
        x0, y0 = self.origin
        c.delete("all")
        spacing = 10**math.floor(math.log10(42*s/self.ratio))
        if spacing*self.ratio<13*s:
            spacing *= 5
        elif spacing*self.ratio<23*s:
            spacing *= 2
        step = max(10,spacing*self.ratio)
        for axis, origin, stop in ((0,x0,w),(1,y0,h)):
            coordinate = origin % step
            while coordinate < stop:
                line = (coordinate,0,coordinate,h) if axis==0 else (0,coordinate,w,coordinate)
                c.create_line(*line, fill=GRID)
                coordinate += step
        active = self.points
        sweep = self.mode == "sweep"
        if self.mode == "loft":
            other = self.profiles["points" if self.active=="top_points" else "top_points"]
            polygon = [self.view(pt) for pt in other]
            paint_line(c,polygon+polygon[:1],fill=TEAL,width=max(1,round(2*s)),dash=(6,4))
            for p, q in zip(active, other):
                paint_line(c, (self.view(p),self.view(q)),fill=TEAL,dash=(2,3))
        coords = [self.view(pt) for pt in active]
        if not sweep and len(coords)>2:
            flat = [t for p in coords for t in p]
            c.create_polygon(*flat,outline=BLUE,fill=FILL,stipple="gray50",width=2*s)
        c.create_line(x0, h-6*s,x0,8*s,fill="#849cb9",arrow="last")
        c.create_line(6*s,y0,w-7*s,y0,fill="#849cb9",arrow="last")
        if self.mode == "revolve":
            c.create_line(x0,4,x0,h-4,fill=TEAL,dash=(5,4),width=1.5*s)
        error = ""
        try:
            check_path(active,self.mode)
            if sweep:
                diameter = float(self.fields["diameter"].get())
                corner = float(self.fields["corner"].get())
                if not all(valid_number(q) for q in (diameter,corner)) or diameter <= 0 or corner < 0:
                    raise ValueError("截面直径或弯曲半径无效。")
                check_path(active,self.mode,diameter)
                if len(active)>2 and corner <= diameter/2:
                    raise ValueError("弯曲半径应大于截面半径。")
                bends = path_bends(active,corner)
                trace=[coords[0]]
                for start, end, centre, turn in bends:
                    a=math.atan2(start[1]-centre[1],start[0]-centre[0])
                    for i in range(25):
                        t=a+turn*i/24
                        trace.append(self.view((centre[0]+corner*math.cos(t),centre[1]+corner*math.sin(t))))
                trace.append(coords[-1])
                paint_line(c,trace,fill="#a7d3fc",width=max(2,min(w*.28,self.ratio*diameter)),
                           joinstyle="round")
                paint_line(c,trace,fill=BLUE,width=max(1,1.25*s))
        except (ValueError, OverflowError) as exc:
            error = str(exc) if str(exc) and not str(exc)[0].isascii() else "请确认路径与截面尺寸为有效数字。"
        if sweep:
            paint_line(c,coords,fill=MUTED,dash=(4,3))
        for i,(x,y) in enumerate(coords):
            r = (5.2 if i==self.index else 4)*s
            fill = "#e37522" if i==self.index else BLUE
            c.create_oval(x-r,y-r,x+r,y+r,fill=fill,outline="white",width=max(1,s))
            if len(coords)<=16 or i==self.index:
                c.create_text(x+7*s,y-5*s,text=str(i+1),anchor="sw",fill=INK)
        for x,y,anchor,text in ((7*s,5*s,"nw","↑ "+self.coords[1]),(w-7*s,h-5*s,"se",self.coords[0]+" →")):
            tag=c.create_text(x,y,text=text,anchor=anchor,fill=MUTED)
            b=c.bbox(tag)
            bg=c.create_rectangle(b[0]-3,b[1]-1,b[2]+3,b[3]+1,fill="#f7faff",outline="")
            c.tag_lower(bg,tag)
        extents = [max(p[i] for p in active)-min(p[i] for p in active) for i in (0,1)]
        width,height=map(number_label,extents)
        self.info.set(f"{width} × {height} mm")
        help_text = ("拖动顶点或用方向键调整。双击空白处" + ("追加点" if sweep else "在选中点后加点") +
                     "，右键删点。")
        if self.mode=="loft":
            help_text = "实线为当前截面，绿虚线为另一面。两个截面的顶点按编号连接，可分别修改。"
        if self.dragging:
            help_text = "    ".join(f"{key}  {number_label(v)}" for key,v in zip(self.coords,active[self.index]))
        if not sweep:
            help_text += f"    面积 {abs(signed_area(active)):,.2f} mm²"
        self.status.set(error or help_text)
        self.note.configure(foreground=ALERT if error else MUTED)


class HoleWizard(tk.Toplevel):
    """Derive editable hole dimensions from the measured fastener and requested allowances."""
    SHAPES = ("直孔", "圆柱沉孔", "锥形沉头孔")

    def __init__(self, parent, values, accept, scale):
        super().__init__(parent)
        self.title("孔向导")
        self.transient(parent)
        self.grab_set()
        self.callback = accept
        self.scale = scale
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        self.bind("<Return>", lambda _: self.apply())
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        heading = ttk.Frame(frame)
        heading.grid(row=0,columnspan=2,sticky="ew",pady=(0,10))
        ttk.Label(heading,text="按实测尺寸配孔    ·    mm",style="Heading.TLabel").pack(side="left")
        kind = "锥形沉头孔" if values.get("type")=="countersink" else "圆柱沉孔" if values.get("counterbore") else "直孔"
        self.kind = tk.StringVar(self, kind)
        self.selector = ttk.Combobox(heading,values=self.SHAPES,textvariable=self.kind,width=12,state="readonly")
        self.selector.pack(side="right",padx=(20,0))
        left = ttk.Frame(frame)
        left.grid(row=1,column=0,sticky="nw",padx=(0,16))
        self.entries = {}
        self.labels = {}
        diameter = values.get("diameter", 4)
        head = values.get("sink_diameter") or values.get("counterbore") or max(2*diameter,1)
        fields = [("shaft","杆径",diameter),("gap","直径余量",0),
                  ("head","头部直径",head),("head_gap","头部直径余量",0),
                  ("height","沉孔深度",values.get("counter_depth") or diameter),
                  ("angle","锥面夹角 °",values.get("sink_angle") or 90),
                  ("depth","总孔深",values.get("depth",0))]
        for i,(key,label,default) in enumerate(fields):
            text=ttk.Label(left,text=label)
            text.grid(row=i,column=0,sticky="w",pady=4)
            self.labels[key]=text
            if key=="shaft":
                entry=ttk.Combobox(left,values=("2","2.5","3","4","5","6","8","10","12"),width=11)
                entry.bind("<<ComboboxSelected>>", self.draw)
            else:
                entry=ttk.Entry(left,width=13)
            entry.grid(row=i,column=1,sticky="ew",pady=3,padx=(10,0))
            entry.insert(0,default)
            entry.bind("<KeyRelease>", self.draw)
            self.entries[key]=entry
        right=ttk.Frame(frame)
        right.grid(row=1,column=1,sticky="nsew")
        self.canvas=tk.Canvas(right,width=round(236*scale),height=round(159*scale),bg="#f4f8ff",
                              highlightthickness=1,highlightbackground=GRID)
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",self.draw)
        self.tip=tk.StringVar(self)
        self.note=tk.Label(right,textvariable=self.tip,wraplength=round(248*scale),height=3,anchor="nw",
                           bg="white",justify="left",fg=BLUE)
        self.note.pack(fill="x",pady=(5,0))
        ttk.Label(frame,text="余量加在直径上，孔深从基准面量起。总孔深填 0 表示贯穿。\n头部尺寸请按实物填写，不自动套用标准件参数。",
                  foreground=MUTED,justify="left").grid(row=2,columnspan=2,sticky="w",pady=(10,8))
        bottom=ttk.Frame(frame)
        bottom.grid(row=3,columnspan=2,sticky="ew")
        self.confirm=ttk.Button(bottom,text="带回特征",style="Primary.TButton",command=self.apply)
        self.confirm.pack(side="right")
        command(bottom,"取消",self.close).pack(side="left")
        self.selector.bind("<<ComboboxSelected>>",self.refresh)
        self.refresh()
        self.entries["shaft"].focus_set()
        self.entries["shaft"].selection_range(0,"end")

    def close(self):
        self.destroy()
        self.master.grab_set()

    def refresh(self, _=None):
        kind=self.kind.get()
        for key in self.entries:
            show=(key in ("shaft","gap","depth") or
                  (key in ("head","head_gap") and kind!="直孔") or
                  (key=="height" and kind=="圆柱沉孔") or (key=="angle" and kind=="锥形沉头孔"))
            for widget in (self.entries[key],self.labels[key]):
                (widget.grid if show else widget.grid_remove)()
        self.draw()

    def read(self):
        def get(key):
            try:
                n=float(self.entries[key].get())
                if not valid_number(n) or n<0:
                    raise ValueError
            except ValueError:
                raise ValueError("尺寸和余量请填有效非负数。") from None
            return n
        straight=get("shaft")
        d=straight+get("gap")
        dep=get("depth")
        if straight<=1e-6 or not valid_number(d):
            raise ValueError("直孔尺寸超出范围。")
        op={"type":"hole","diameter":d,"depth":dep}
        kind=self.kind.get()
        if kind!="直孔":
            head=get("head")+get("head_gap")
            if get("head")<=0 or head<=d or not valid_number(head):
                raise ValueError("沉头大径应大于直孔直径。")
            if kind=="圆柱沉孔":
                h=get("height")
                op.update(counterbore=head,counter_depth=h)
            else:
                angle=get("angle")
                op.update(type="countersink",sink_diameter=head,sink_angle=angle)
                h=sink_depth(d,head,angle)
            if h<=1e-6 or (dep and dep-h<=1e-6):
                raise ValueError("沉孔深度须大于 0 且小于总孔深。")
        return op

    def draw(self, _=None):
        c=self.canvas
        w,h=c.winfo_width(),c.winfo_height()
        c.delete("all")
        try:
            data=self.read()
        except ValueError as error:
            self.tip.set(str(error))
            self.note.configure(fg=ALERT)
            self.confirm.state(["disabled"])
            return
        self.confirm.state(["!disabled"])
        d=data["diameter"]
        big=data.get("counterbore") or data.get("sink_diameter") or d
        sink="sink_angle" in data
        height=sink_depth(d,big,data["sink_angle"]) if sink else data.get("counter_depth",0)
        blind=data["depth"]
        full=blind or max(height+d,big*1.15)
        cx=w/2
        ratio=min(w*.62/big, h*.59/full)
        outer,inner=big*ratio/2,d*ratio/2
        z=h*.2
        mid=z+height*ratio
        bottom=z+full*ratio
        c.create_rectangle(.1*w,z,.9*w,bottom+(.08*h if blind else 0),fill="#bbe0f7",outline=BLUE)
        for sign in (-1,1):
            x,y=cx+sign*outer,cx+sign*inner
            points=[(x,z)]
            if not sink:
                points.append((x,mid))
            points.extend([(y,mid),(y,bottom)])
            c.create_polygon([(cx,z-1),*points,(cx,bottom+1)],fill="#f4f8ff",outline="")
            paint_line(c,points,fill=INK,width=1.8)
        if blind:
            c.create_line(cx-inner,bottom,cx+inner,bottom,fill=INK,width=1.8)
        c.create_line(cx,6,cx,h-6,dash=(4,3),fill=TEAL)
        c.create_text(cx,.09*h,text=f"Ø{big:g}",fill=INK)
        c.create_text(cx,.93*h,text=f"Ø{d:g}",fill=INK)
        title=f"直孔 Ø{d:g}    "+(f"总深 {blind:g}" if blind else "贯穿")
        if height:
            title+=f"\n大径 Ø{big:g}    "+("锥深" if sink else "沉深")+f" {height:.4g}"
        self.tip.set(title)
        self.note.configure(fg=BLUE)

    def apply(self):
        try:
            data=self.read()
        except ValueError:
            self.draw()
            return
        self.callback(data)
        self.close()
