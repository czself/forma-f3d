"""用毫米尺寸驱动的零件草图，XY 原点在轮廓中心。"""

import math
import tkinter as tk
from dataclasses import replace
from tkinter import ttk

from part import Part, Hole, demo


def feature_kind(hole):
    if hole.length:
        return "长圆槽"
    return "沉孔" if hole.counterbore else "圆孔"


def feature_size(hole):
    if hole.length:
        return f"{hole.length:g} × {hole.diameter:g}  {hole.angle:g}°"
    if hole.counterbore:
        return f"Ø{hole.diameter:g} / Ø{hole.counterbore:g} 深{hole.counter_depth:g}"
    return f"Ø{hole.diameter:g}"


class Sketch(tk.Canvas):
    def __init__(self, parent, panel, *, editable=False):
        super().__init__(parent, bg="#f5f8fc", highlightthickness=0)
        self.panel = panel
        self.editable = editable
        self.dragging = None
        self.box_start = None
        self.measuring = False
        self.picks = []
        self.scale_mm = 1
        self.bind("<Configure>", lambda _: self.draw())
        if editable:
            self.bind("<ButtonPress-1>", self.press)
            self.bind("<B1-Motion>", self.drag)
            self.bind("<ButtonRelease-1>", self.release)
            self.bind("<Motion>", self.hover)
            self.bind("<Leave>", lambda _: self.delete("guide"))
            self.bind("<Escape>", self.cancel_drag)
            self.bind("<Delete>", lambda _: panel.remove())
            self.bind("<Control-a>", panel.select_all)

    def pixel(self, x, y):
        return self.cx + self.scale_mm * x, self.cy - self.scale_mm * y

    def point(self, event):
        def coordinate(distance):
            # A centre line can lie between pixels. A click on either adjacent
            # pixel should place a feature exactly on the axis.
            if abs(distance) <= 1 and self.panel.snapping.get():
                return 0.0
            return round(distance / self.scale_mm, 1)
        return coordinate(event.x - self.cx), coordinate(self.cy - event.y)

    def measure(self, enabled):
        self.dragging = self.box_start = None
        self.measuring = enabled
        self.picks.clear()
        self.configure(cursor="crosshair" if enabled else "arrow")
        self.draw()
        if enabled:
            self.panel.app.status.set("依次点击两点测距。智能吸附可捕捉孔心、槽端圆心和原点。按 Esc 退出。")

    def pick(self, x, y):
        if len(self.picks) == 2:
            self.picks.clear()
        if self.panel.snapping.get():
            points = [(0, 0)]
            for hole in self.panel.part.holes:
                points.append((hole.x, hole.y))
                if hole.length:
                    points.extend(hole.endpoints())
            nearest = min(points, key=lambda p: math.dist(p, (x, y)))
            if math.dist(nearest, (x, y)) * self.scale_mm <= 10:
                x, y = nearest
        self.picks.append((x, y))
        if len(self.picks) == 2:
            x0, y0 = self.picks[0]
            dx, dy = x-x0, y-y0
            self.panel.app.status.set(
                f"距离 {math.hypot(dx,dy):.3f} mm     ΔX {dx:g}     ΔY {dy:g}     Esc 退出测量")
        self.draw()

    def snap(self, x, y, excluded=()):
        """横纵方向独立吸附。排除移动组，容差按屏幕像素计。"""
        if not self.panel.snapping.get():
            return (x, y), (None, None)
        ignored = set(excluded)
        points = [(0, 0)] + [(h.x, h.y) for i, h in enumerate(self.panel.part.holes)
                             if i not in ignored]
        sx = min((p[0] for p in points), key=lambda a: abs(a - x))
        sy = min((p[1] for p in points), key=lambda a: abs(a - y))
        gx = sx if abs(sx - x) * self.scale_mm <= 6 else None
        gy = sy if abs(sy - y) * self.scale_mm <= 6 else None
        return (x if gx is None else gx, y if gy is None else gy), (gx, gy)

    def guides(self, gx, gy):
        self.delete("guide")
        style = dict(fill="#08807d", width=2, dash=(5, 4), tags="guide")
        if gx is not None:
            x, _ = self.pixel(gx, 0)
            self.create_line(x, 0, x, self.winfo_height(), **style)
        if gy is not None:
            _, y = self.pixel(0, gy)
            self.create_line(0, y, self.winfo_width(), y, **style)

    def hover(self, event):
        if self.panel.placing:
            (x, y), guides = self.snap(*self.point(event))
            self.guides(*guides)
            px, py = self.pixel(x, y)
            self.create_oval(px-4, py-4, px+4, py+4, fill="#08807d", outline="white", tags="guide")
            self.panel.app.status.set(f"点击放置    X {x:g}    Y {y:g} mm    Esc 取消")

    def press(self, event):
        self.focus_set()
        x, y = self.point(event)
        if self.measuring:
            self.pick(x, y)
            return
        if self.panel.placing:
            self.panel.place(*self.snap(x, y)[0])
            return
        for tag in self.gettags("current"):
            if tag.startswith("edit_"):
                name = tag[5:]
                if name in self.panel.entries or self.panel.apply():
                    self.panel.focus_dimension(name)
                return
        if not self.panel.apply():
            return
        extend = event.state & 0x5  # Shift 或 Ctrl
        for i, hole in enumerate(self.panel.part.holes):
            if hole.distance(x, y) <= max(hole.radius, 7 / self.scale_mm):
                if extend:
                    selected = self.panel.selected
                    self.panel.select_many([j for j in selected if j != i] if i in selected
                                           else (*selected, i))
                    return
                if i not in self.panel.selected:
                    self.panel.select(i)
                self.dragging = i
                self.start = event.x, event.y
                self.grab_point = ((hole.x, hole.y) if math.hypot(x-hole.x,y-hole.y)*self.scale_mm <= 2
                                   else (x, y))
                return
        self.box_start = event.x, event.y
        self.box_previous = self.panel.selected if extend else ()

    def drag_offset(self, event):
        hole = self.panel.part.holes[self.dragging]
        x, y = self.point(event)
        dx, dy = self.grab_point
        (x, y), guides = self.snap(round(hole.x + x - dx, 8), round(hole.y + y - dy, 8),
                                   self.panel.selected)
        # 纯水平或竖直拖动时保留另一轴的精确坐标，避免像素取整改变孔位。
        if event.x == self.start[0]:
            x, guides = hole.x, (None, guides[1])
        if event.y == self.start[1]:
            y, guides = hole.y, (guides[0], None)
        return (x - hole.x, y - hole.y), guides

    def drag(self, event):
        if self.box_start is not None:
            self.delete("box")
            self.create_rectangle(*self.box_start, event.x, event.y, outline="#08807d",
                                  width=2, dash=(5, 3), tags="box")
        elif self.dragging is not None and math.dist(self.start, (event.x, event.y)) > 3:
            offset, guides = self.drag_offset(event)
            self.draw(offset)
            self.guides(*guides)

    def cancel_drag(self, event):
        if self.dragging is not None or self.box_start is not None:
            self.dragging = self.box_start = None
            self.draw()
            return "break"

    def release(self, event):
        if self.box_start is not None:
            x0, y0 = self.box_start
            self.box_start = None
            self.delete("box")
            selected = list(self.box_previous)
            for i, hole in enumerate(self.panel.part.holes):
                x, y = self.pixel(hole.x, hole.y)
                if (min(x0, event.x) <= x <= max(x0, event.x)
                        and min(y0, event.y) <= y <= max(y0, event.y) and i not in selected):
                    selected.append(i)
            self.panel.select_many(selected)
            return
        if self.dragging is None:
            return
        offset, _ = self.drag_offset(event)
        i, self.dragging = self.dragging, None
        if math.dist(self.start, (event.x, event.y)) > 3:
            self.panel.translate(*offset)
        elif len(self.panel.selected) > 1:
            self.panel.select(i)
        self.draw()

    def dimension(self, x1, y1, x2, y2, label, angle=0, field=None):
        color = "#285498"
        self.create_line(x1, y1, x2, y2, fill=color, arrow="both", arrowshape=(9, 10, 3))
        edit = {"tags": "edit_" + field, "activefill": "#d46011"} if field and self.editable else {}
        text = self.create_text((x1+x2)/2, (y1+y2)/2, text=f"  {label}  ",
                                angle=angle, font=("Sans", 11, "bold"), fill=color, **edit)
        bg = self.create_rectangle(*self.bbox(text), fill=self["bg"], outline="")
        self.tag_lower(bg, text)

    def feature_dimensions(self, hole, x, y, unit):
        """画布上点尺寸值可直接选中对应的输入框。"""
        index = self.panel.index
        label = f"{feature_kind(hole)} {index+1}"
        values = [("x", f"X {x:g}"), ("y", f"Y {y:g}"),
                  ("diameter", ("宽 " if hole.length else "Ø") + f"{hole.diameter:g}")]
        if hole.length:
            values.extend([("length", f"长 {hole.length:g}"), ("angle", f"{hole.angle:g}°")])
        if hole.counterbore:
            values.extend([("counterbore", f"沉孔 Ø{hole.counterbore:g}"),
                           ("counter_depth", f"沉深 {hole.counter_depth:g}")])
        values.append(("depth", f"深 {hole.depth:g}" if hole.depth else "贯穿"))
        pos = 18
        for key, text in [("", label), *values]:
            item = self.create_text(pos, 18*unit, text=text, anchor="w",
                                    fill="#285498" if key else "#a14406",
                                    activefill="#d46011", tags="edit_" + key if key else "")
            pos = self.bbox(item)[2] + 14*unit
            if pos > self.winfo_width():
                self.delete(item)
                break

    def draw(self, moving=None):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if min(w, h) < 120:
            return
        part = self.panel.part
        circle = part.profile == "circle"
        width, height = part.width, part.width if circle else part.height
        self.cx, self.cy = w / 2 + 8, h / 2 + 5
        unit = self.panel.app.scale_ui
        self.scale_mm = min((w-150*unit)/width, (h-152*unit)/height)
        if self.scale_mm <= 0:
            self.scale_mm = 1
        step = 10 ** math.floor(math.log10(42/self.scale_mm))
        step *= next(k for k in (1, 2, 5, 10) if step*k*self.scale_mm >= 20)
        spacing = step*self.scale_mm
        for center, size, vertical in ((self.cx, w, True), (self.cy, h, False)):
            pos = center % spacing
            while pos < size:
                coords = (pos, 0, pos, h) if vertical else (0, pos, w, pos)
                self.create_line(*coords, fill="#e3eaf3")
                pos += spacing
        l, t = self.pixel(-width/2, height/2)
        r, b = self.pixel(width/2, -height/2)
        style = dict(fill="#d9eaff", outline="#2765ac", width=2)
        if circle:
            self.create_oval(l, t, r, b, **style)
        else:
            radius = part.corner * self.scale_mm
            points = []
            for x, y, start in [(r-radius, t+radius, -90), (r-radius, b-radius, 0),
                                (l+radius, b-radius, 90), (l+radius, t+radius, 180)]:
                for angle in range(start, start+91, 5):
                    a = math.radians(angle)
                    points.extend((x+radius*math.cos(a), y+radius*math.sin(a)))
            self.create_polygon(points, **style)
        for x in (l, r):
            self.create_line(x, t-44*unit, x, t-4, fill="#7491b9")
        self.dimension(l, t-32*unit, r, t-32*unit, ("Ø " if circle else "") + f"{width:g}", field="width")
        if not circle:
            for y in (t, b):
                self.create_line(l-44*unit, y, l-4, y, fill="#7491b9")
            self.dimension(l-32*unit, t, l-32*unit, b, f"{height:g}", 90, "height")
        self.create_line(l-16, self.cy, r+16, self.cy, fill="#6388ae", dash=(10, 4, 2, 4))
        self.create_line(self.cx, t-12, self.cx, b+12, fill="#6388ae", dash=(10, 4, 2, 4))
        self.create_line(self.cx, self.cy, self.cx+26, self.cy, arrow="last", fill="#cc4555", width=2)
        self.create_line(self.cx, self.cy, self.cx, self.cy-26, arrow="last", fill="#239264", width=2)
        selected = set(self.panel.selected) if self.editable else set()
        related=set()
        if part.constraints and self.editable:
            related={i for c in part.constraints if selected.intersection(c["ids"]) for i in c["ids"]}-selected
            if moving:
                try:
                    holes=[replace(h,x=h.x+moving[0],y=h.y+moving[1]) if i in selected else h
                           for i,h in enumerate(part.holes)]
                    part=part.changed(holes=holes)
                    moving=None
                except ValueError:
                    self.create_text(18,h-44*unit,anchor="w",fill="#a14406",text="此方向已约束，松开后保留原尺寸。")
                    moving=None
        for i, hole in enumerate(part.holes):
            active = i in selected
            x, y = hole.x, hole.y
            if moving and active:
                x, y = x + moving[0], y + moving[1]
            px, py = self.pixel(x, y)
            radius = max(2, self.scale_mm * hole.diameter / 2)
            ink = "#d46011" if i == self.panel.index else "#08807d" if active else "#275798"
            if i in related:
                ink="#08807d"
                distance=max(radius,self.scale_mm*hole.radius)+4*unit
                self.create_oval(px-distance,py-distance,px+distance,py+distance,outline=ink,dash=(3,3))
            style = dict(outline=ink, width=3 if active else 2,
                         fill="#a9c7ee" if hole.depth else "white")
            if hole.length:
                self.create_polygon([self.pixel(x+dx, y+dy) for dx, dy in hole.slot_outline()], **style)
                if self.measuring and self.panel.snapping.get():
                    for point in hole.endpoints():
                        ax, ay = self.pixel(*point)
                        self.create_oval(ax-3, ay-3, ax+3, ay+3, fill="#08807d",
                                         outline="white", tags="snap_target")
            else:
                if hole.counterbore:
                    outer = self.scale_mm * hole.radius
                    self.create_oval(px-outer, py-outer, px+outer, py+outer,
                                     outline=ink, width=style["width"], fill="#b6d3ef")
                self.create_oval(px-radius, py-radius, px+radius, py+radius, **style)
            self.create_line(px-5, py, px+5, py, fill=ink)
            self.create_line(px, py-5, px, py+5, fill=ink)
            if active and len(selected) == 1:
                self.feature_dimensions(hole, x, y, unit)
        if self.editable and part.constraints:
            self.create_text(w-18,18*unit,anchor="e",fill="#08807d",text=f"{len(part.constraints)} 条约束")
        if len(selected) > 1:
            self.create_text(18, 18*unit, anchor="w", fill="#a14406",
                             text=f"已选 {len(selected)} 项    橙色基准 {self.panel.index+1}    拖动任一项可整体移动")
        if moving:
            self.create_text(18, h-44*unit, anchor="w", fill="#08807d",
                             text=f"ΔX {moving[0]:g}    ΔY {moving[1]:g} mm")
        for x, y in self.picks:
            px, py = self.pixel(x, y)
            self.create_oval(px-4, py-4, px+4, py+4, fill="#e86715", outline="white")
        if len(self.picks) == 2:
            a, b = self.picks
            self.dimension(*self.pixel(*a), *self.pixel(*b), f"{math.dist(a,b):.3f} mm")
        info = self.create_text(18, h-18*unit, anchor="w", fill="#4d6582",
                                text=f"俯视  XY     网格 {step:g} mm     拉伸 {part.depth:g} mm")
        if self.editable and not self.measuring:
            tip = self.create_text(w-18, h-18*unit, anchor="e", fill="#285498",
                                   text="点尺寸修改    Ctrl 多选    拖框选中心")
            if self.bbox(tip)[0] < self.bbox(info)[2] + 10:
                self.itemconfigure(tip, text="Ctrl 多选 · 拖框选择")
                if self.bbox(tip)[0] < self.bbox(info)[2] + 10:
                    self.delete(tip)


class PartPanel(ttk.Frame):
    def __init__(self, parent, stage, app):
        super().__init__(parent, padding=(14, 6))
        self.app = app
        self.part = demo()
        self.selected = ()
        self.placing = False
        self.snapping = tk.BooleanVar(self, value=True)
        self.linked = tk.BooleanVar(self,value=True)
        self.undo_stack, self.redo_stack = [], []
        self.saved = self.part
        self.sketch = Sketch(stage, self, editable=True)
        row = ttk.Frame(self)
        row.pack(fill="x")
        ttk.Label(row, text="设计树", style="Heading.TLabel").pack(side="left")
        for label, action in [("重做", self.redo), ("撤销", self.undo)]:
            ttk.Button(row, text=label, width=4, command=action).pack(side="right", padx=1)
        tree_frame = ttk.Frame(self)
        tree_frame.pack(fill="both", expand=True, pady=6)
        self.tree = ttk.Treeview(tree_frame, show="tree", selectmode="extended", height=1)
        self.tree.column("#0", width=230, stretch=True)
        scrollbar = ttk.Scrollbar(tree_frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.tree_click)
        self.tree.bind("<Delete>", lambda _: self.remove())
        self.tree.bind("<Control-a>", self.select_all)
        self.tree.bind("<Configure>", self.keep_selection_visible)
        row = ttk.Frame(self)
        row.pack(fill="x")
        for label, action in [("添加孔槽", self.add), ("阵列", self.pattern), ("删除", self.remove)]:
            ttk.Button(row, text=label, command=action, width=7).pack(side="left", expand=True, fill="x")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="移动 / 复制", command=self.move_dialog, width=-8).pack(
            side="left", expand=True, fill="x")
        ttk.Checkbutton(row, text="智能吸附", variable=self.snapping,
                        command=self.sketch.draw).pack(side="right", padx=(8, 0))
        self.fields = ttk.Frame(self)
        self.fields.pack(fill="x", pady=(5, 2))
        ttk.Style(self).configure("Size.TEntry", padding=3)
        self.entries = {}
        self.initial = {}
        self.kind = tk.StringVar()
        self.note = tk.StringVar()
        row = ttk.Frame(self)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        self.apply_button = ttk.Button(row, text="应用尺寸", width=-4,
                                       command=lambda: self.select(self.index) if len(self.selected) > 1
                                       else self.apply())
        self.apply_button.pack(side="left", expand=True, fill="both")
        ttk.Button(row, text="重建三维模型", style="Primary.TButton", width=-6,
                   command=self.rebuild).pack(side="left", expand=True, fill="both", padx=(4,0))
        ttk.Label(self, textvariable=self.note, foreground="#526783",
                  wraplength=round(250*app.scale_ui)).pack(anchor="w")
        self.refresh()

    @property
    def index(self):
        return self.selected[0] if self.selected else None

    def select_all(self, event):
        if self.part.holes and (self.placing or self.apply()):
            self.select_many(range(len(self.part.holes)))
        return "break"

    def keep_selection_visible(self, event):
        if self.tree.selection():
            self.tree.see(self.tree.selection()[0])

    def tree_click(self, event):
        items = self.tree.selection()
        if not items and not self.selected:
            return
        # Treeview 按行号返回选择项，保留此前的点选顺序，避免基准跳动。
        indices = [int(item[1:]) for item in items if item.startswith("h")]
        order = [i for i in self.selected if i in indices]
        order.extend(i for i in indices if i not in self.selected)
        if tuple(order) != self.selected or self.placing or (indices and len(indices) < len(items)):
            # 切换选择时保留刚输入的参数。无效输入留在原处供修正。
            if self.placing or self.apply():
                self.select_many(order)
            else:
                self.sync_tree()

    def refresh(self):
        p = self.part
        self.tree.delete(*self.tree.get_children())
        profile = f"圆  Ø{p.width:g}" if p.profile == "circle" else f"矩形  {p.width:g} × {p.height:g}"
        title=p.active if p.configurations or p.active!="默认" else "草图"
        self.tree.insert("", "end", "base", text=title+"  ·  " + profile)
        self.tree.insert("", "end", "depth", text=f"拉伸凸台   {p.depth:g} mm")
        if p.profile != "circle" and p.corner:
            self.tree.insert("", "end", "corner", text=f"圆角   R{p.corner:g}")
        if p.edge:
            self.tree.insert("", "end", "edge", text=f"顶边倒角   {p.edge:g} mm")
        for i, hole in enumerate(p.holes):
            extent = f"深 {hole.depth:g}" if hole.depth else "贯穿"
            label = f"{feature_kind(hole)} {i+1}   {feature_size(hole)}   {extent}"
            if any(i in c["ids"] for c in p.constraints):
                label+="   ·  约束"
            self.tree.insert("", "end", f"h{i}", text=label)
        self.select_many(i for i in self.selected if 0 <= i < len(p.holes))

    def select(self, index):
        self.select_many(() if index is None else (index,))

    def select_many(self, indices):
        self.selected = tuple(dict.fromkeys(indices))
        self.placing = False
        self.sketch.measure(False)
        self.sync_tree()
        self.show_fields()

    def sync_tree(self):
        items = self.tree.selection()
        target = [f"h{i}" for i in self.selected]
        if not target:
            target = [items[0] if items and not items[0].startswith("h") else "base"]
        if set(items) != set(target):
            self.tree.selection_set(target)
            self.tree.focus(target[0])
            self.tree.see(target[0])

    def focus_dimension(self, name):
        if name in ("width", "height") and self.selected:
            self.select(None)
        field = self.entries.get(name)
        if field is not None:
            field.focus_set()
            field.selection_range(0, "end")
            self.app.status.set("输入尺寸后按 Enter 应用，按 Esc 恢复原值。")

    def reset_fields(self, event):
        if not self.placing and self.modified():
            self.show_fields()
            self.sketch.focus_set()
            self.app.status.set("已恢复本次输入前的尺寸。")
            return "break"

    def group_fields(self):
        ttk.Label(self.fields, text=f"选中 {len(self.selected)} 项 · 首选 {self.index+1} 为基准").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 2))
        actions = [("水平对齐", "horizontal"), ("竖直对齐", "vertical"),
                   ("等径 / 等宽", "diameter"), ("槽轴平行", "parallel"),
                   ("横向均布", "distribute_x"), ("纵向均布", "distribute_y")]
        for i, (label, relation) in enumerate(actions):
            button = ttk.Button(self.fields, text=label, width=-5, command=lambda r=relation: self.relate(r))
            button.grid(row=1+i//2, column=2*(i%2), columnspan=2, sticky="ew", padx=1, pady=1)
            if ((relation.startswith("distribute") and len(self.selected) < 3) or
                    (relation == "parallel" and any(not self.part.holes[j].length for j in self.selected))):
                button.state(["disabled"])
        ttk.Checkbutton(self.fields,text="保持关系",variable=self.linked).grid(
            row=4,column=0,columnspan=2,sticky="w")
        ttk.Button(self.fields,text="草图约束",width=-5,command=self.relations).grid(
            row=4,column=2,columnspan=2,sticky="ew")
        self.note.set("保持关系可联动尺寸，取消勾选仅调整一次。")
        self.initial = {}

    def show_fields(self, changing_kind=False):
        saved = {key: field.get() for key, field in self.entries.items()} if changing_kind else {}
        for child in self.fields.winfo_children():
            child.destroy()
        self.entries.clear()
        p = self.part
        self.apply_button.configure(text="只选基准" if len(self.selected) > 1 else "应用尺寸")
        if len(self.selected) > 1:
            self.group_fields()
            return
        if self.placing or self.index is not None:
            obj = Hole(0, 0, 8) if self.placing else p.holes[self.index]
            if not changing_kind:
                self.kind.set(feature_kind(obj))
            elif self.kind.get() != feature_kind(obj):
                try:
                    diameter = float(saved["diameter"])
                    depth = float(saved["depth"]) or p.depth
                except ValueError:
                    diameter, depth = obj.diameter, p.depth
                if self.kind.get() == "长圆槽":
                    saved["length"] = f"{diameter*3:g}"
                if self.kind.get() == "沉孔":
                    saved["counterbore"] = f"{diameter*1.75:g}"
                    saved["counter_depth"] = f"{depth/3:g}"
            picker = ttk.Combobox(self.fields, state="readonly", textvariable=self.kind,
                                  values=("圆孔", "沉孔", "长圆槽"), width=10)
            picker.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 4))
            picker.bind("<<ComboboxSelected>>", lambda _: self.show_fields(True))
            labels = [("x", "中心 X"), ("y", "中心 Y")]
            if self.kind.get() == "长圆槽":
                labels += [("diameter", "槽宽"), ("depth", "槽深"), ("length", "总长"), ("angle", "角度 °")]
                tip = "角度从 X 轴逆时针"
            else:
                labels += [("diameter", "孔径 Ø"), ("depth", "孔深")]
                tip = "点击定位" if self.placing else "可拖动移位"
                if self.kind.get() == "沉孔":
                    labels += [("counterbore", "沉孔 Ø"), ("counter_depth", "沉深")]
                    tip = "从顶面算深度"
            self.note.set(f"mm · 深度 0 贯穿 · {tip}")
        else:
            obj = p
            circle = p.profile == "circle"
            labels = [("width", "直径 Ø" if circle else "长度")]
            if not circle:
                labels += [("height", "宽度"), ("corner", "圆角 R")]
            labels += [("depth", "厚度"), ("edge", "倒角")]
            self.note.set("毫米 · Ctrl 多选孔槽后可对齐、等径或均布。")
        for i, (name, text) in enumerate(labels):
            row, col = i//2 + (obj is not p), (i%2)*2
            ttk.Label(self.fields, text=text).grid(row=row, column=col, sticky="w", pady=2)
            entry = ttk.Entry(self.fields, width=6, style="Size.TEntry")
            entry.insert(0, saved.get(name, str(getattr(obj, name))))
            entry.grid(row=row, column=col+1, sticky="ew", padx=(4, 6), pady=2)
            entry.bind("<Return>", lambda _: self.apply())
            entry.bind("<Escape>", self.reset_fields)
            self.entries[name] = entry
        if not changing_kind:
            self.initial = {name: entry.get() for name, entry in self.entries.items()}
        self.fields.columnconfigure((1, 3), weight=1)

    def commit(self, part, index=None, *, selection=None):
        try:
            part.validate()
        except ValueError as error:
            self.app.error(str(error))
            return False
        if part != self.part:
            self.undo_stack.append((self.part, self.selected))
            self.redo_stack.clear()
            self.part = part
        self.selected = tuple(selection) if selection is not None else (() if index is None else (index,))
        self.refresh()
        self.app.show_sketch()
        return True

    def apply(self):
        if not self.placing and not self.modified():
            return True
        try:
            values = {name: float(entry.get()) for name, entry in self.entries.items()}
        except ValueError:
            self.app.error("请用数字填写尺寸。")
            return False
        if self.placing or self.index is not None:
            if "length" in values and not values["length"]:
                self.app.error("长圆槽总长必须大于槽宽。")
                return False
            if "counterbore" in values and not values["counterbore"]:
                self.app.error("沉孔外径必须大于直孔直径。")
                return False
            return self.change_hole(Hole(**values))
        return self.apply_fields(**values)

    def apply_fields(self,selection=None,**updates):
        try:
            part=self.part.changed(**updates)
        except ValueError as error:
            self.app.error(str(error))
            return False
        return self.commit(part,selection=selection)

    def sizes(self):
        if self.placing:
            self.app.status.set("请先放置孔或按 Esc 结束。")
            return
        if self.apply():
            from config_panel import ConfigPanel
            return ConfigPanel(self)

    def relations(self):
        if self.placing:
            self.app.status.set("请先放置孔或按 Esc 结束。")
            return
        if self.apply():
            from sketch_constraints import Constraints
            return Constraints(self)

    def modified(self):
        return {name: entry.get() for name, entry in self.entries.items()} != self.initial

    def change_hole(self, hole):
        holes = list(self.part.holes)
        i = len(holes) if self.placing else self.index
        holes[i:i+1] = [hole]
        return self.apply_fields((i,),holes=holes)

    def add(self):
        if not self.placing and not self.apply():
            return
        self.app.show_sketch()
        self.selected = ()
        self.tree.selection_remove(self.tree.selection())
        self.placing = True
        self.sketch.measure(False)
        self.sketch.configure(cursor="crosshair")
        self.show_fields()
        self.sketch.draw()

    def measure(self):
        if self.placing:
            self.select(None)
        self.sketch.measure(not self.sketch.measuring)
        if not self.sketch.measuring:
            self.app.show_sketch()

    def place(self, x, y):
        for name, value in [("x", x), ("y", y)]:
            entry = self.entries[name]
            entry.delete(0, "end")
            entry.insert(0, str(value))
        self.apply()

    def remove(self):
        if self.placing:
            self.select(None)
        elif self.selected:
            from sketch_relations import delete_holes
            self.commit(delete_holes(self.part,self.selected))
        else:
            self.app.status.set("先在设计树或草图中选择一个孔或槽。")

    def relate(self, relation):
        try:
            action=self.part.constrain if self.linked.get() else self.part.relate
            part = action(self.selected, relation)
        except ValueError as error:
            self.app.error(str(error))
            return False
        return self.commit(part, selection=self.selected)

    def translate(self, dx, dy, *, copy=False, report=None):
        try:
            part = self.part.translate(self.selected, dx, dy, copy=copy)
        except ValueError as error:
            (report or self.app.error)(str(error))
            return False
        selection = range(len(self.part.holes), len(part.holes)) if copy else self.selected
        return self.commit(part, selection=selection)

    def move_dialog(self):
        if not self.selected:
            self.app.status.set("请先点选孔槽。按住 Ctrl 多选，或在草图上拖框选取中心。")
            return
        if not self.apply():
            return
        dialog = tk.Toplevel(self)
        dialog.title("移动 / 复制孔槽")
        dialog.transient(self.app)
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)
        source = self.part.holes[self.index]
        ttk.Label(body, text=f"已选 {len(self.selected)} 项    基准 {self.index+1}    "
                  f"({source.x:g}, {source.y:g}) mm").pack(anchor="w")
        row = ttk.Frame(body)
        row.pack(fill="x", pady=10)
        entries = []
        for label in ("ΔX", "ΔY"):
            ttk.Label(row, text=label).pack(side="left")
            field = ttk.Entry(row, width=9)
            field.insert(0, "0")
            field.pack(side="left", padx=(4, 12))
            entries.append(field)
        hint = tk.StringVar(dialog, value="正值向右、向上。复制会保留原孔槽。")
        ttk.Label(body, textvariable=hint, wraplength=round(300*self.app.scale_ui),
                  foreground="#526783").pack(anchor="w", pady=(0, 10))

        def submit(copy):
            try:
                dx, dy = (float(field.get()) for field in entries)
            except ValueError:
                hint.set("请用数字填写两个方向的偏移量，单位为毫米。")
                return
            if not dx and not dy:
                hint.set("请至少填写一个非零偏移量。")
                return
            if self.translate(dx, dy, copy=copy, report=hint.set):
                dialog.destroy()
                self.app.status.set(f"已{'复制' if copy else '移动'} {len(self.selected)} 项    "
                                    f"ΔX {dx:g}    ΔY {dy:g} mm    Ctrl + Z 撤销")

        row = ttk.Frame(body)
        row.pack(fill="x")
        for label, callback in [("移动", lambda: submit(False)), ("复制", lambda: submit(True)),
                                ("取消", dialog.destroy)]:
            ttk.Button(row, text=label, width=6, command=callback).pack(
                side="left", expand=True, fill="x", padx=2)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Return>", lambda _: submit(False))
        dialog.update_idletasks()
        dialog.grab_set()
        entries[0].focus_set()
        entries[0].selection_range(0, "end")
        return dialog

    def mirror(self):
        if self.index is None:
            self.app.status.set("请先在草图或左侧设计树中选一个孔或槽，再点“镜像孔槽”。")
            return
        if not self.apply():
            return
        source=self.part.holes[self.index]
        dialog=tk.Toplevel(self)
        dialog.title("镜像孔槽")
        dialog.transient(self.app)
        body=ttk.Frame(dialog,padding=16)
        body.pack(fill="both",expand=True)
        title = (f"{feature_kind(source)} {self.index+1}    X {source.x:g}    Y {source.y:g} mm"
                 if len(self.selected) == 1 else f"镜像选中的 {len(self.selected)} 个孔槽")
        ttk.Label(body,style="Heading.TLabel",text=title).pack(anchor="w")
        ttk.Label(body,text="保留原孔槽。镜像后的孔槽可以单独修改。").pack(anchor="w",pady=(5,11))
        first=len(self.part.holes)
        note=tk.StringVar(value="可用 Ctrl + Z 一次撤销本次镜像。")

        def create(part):
            selection = range(first, len(part.holes)) if len(self.selected) > 1 else (first,)
            if self.commit(part, selection=selection):
                dialog.destroy()
                self.app.status.set(f"已生成 {len(part.holes)-first} 个镜像副本。按 Ctrl + B 重建三维。")

        buttons={}
        problems=[]
        for name,desc in [("左右","以 Y 轴为中心线"),("上下","以 X 轴为中心线"),("四角","同时沿两条中心线复制")]:
            row=ttk.Frame(body)
            row.pack(fill="x",pady=3)
            button=buttons[name]=ttk.Button(row,text=name+"镜像",width=-6)
            button.pack(side="left",padx=(0,10))
            try:
                part=self.part.mirror(self.selected,name)
                button.configure(command=lambda p=part:create(p))
                if len(self.selected) > 1:
                    desc += f"，新增 {len(part.holes)-first} 项"
                else:
                    desc="   ".join(f"({h.x:g}, {h.y:g})" for h in part.holes[first:])+" mm"
            except ValueError as exc:
                problems.append(str(exc))
                button.state(["disabled"])
                desc+="，位置重叠或相切"
            ttk.Label(row,text=desc).pack(side="left")
        if len(problems)==len(buttons):
            note.set("没有可用的位置。"+problems[0])
        ttk.Label(body,textvariable=note,foreground="#526783",
                  wraplength=round(350*self.app.scale_ui)).pack(anchor="w",pady=(12,4))
        ttk.Button(body,text="取消",command=dialog.destroy).pack(anchor="e")
        dialog.bind("<Escape>",lambda _:dialog.destroy())
        dialog.update_idletasks()
        dialog.geometry(f"+{max(0,self.app.winfo_rootx()+(self.app.winfo_width()-dialog.winfo_width())//2)}"
                        f"+{max(0,self.app.winfo_rooty()+(self.app.winfo_height()-dialog.winfo_height())//2)}")
        dialog.grab_set()
        return buttons

    def pattern(self):
        if self.index is None:
            self.app.status.set("请先选择一个孔或槽作为阵列起点。")
            return
        if not self.apply():
            return
        dialog = tk.Toplevel(self)
        dialog.title("孔槽阵列")
        dialog.transient(self.app)
        dialog.grab_set()
        mode = tk.StringVar(value="直线")
        picker = ttk.Combobox(dialog, textvariable=mode, state="readonly", values=["直线", "绕原点整圆"])
        picker.grid(row=0, columnspan=2, padx=18, pady=12)
        inputs = []
        total = "总数（含原孔）" if len(self.selected) == 1 else f"组数（每组 {len(self.selected)} 项）"
        for row, (text, default) in enumerate([(total, "4"), ("直线间距 X", "20"), ("直线间距 Y", "0")], 1):
            ttk.Label(dialog, text=text).grid(row=row, column=0, padx=10, pady=5)
            entry = ttk.Entry(dialog, width=10)
            entry.insert(0, default)
            entry.grid(row=row, column=1, padx=10)
            inputs.append(entry)

        def change_mode(event):
            for entry in inputs[1:]:
                entry.state(["!disabled" if mode.get() == "直线" else "disabled"])

        picker.bind("<<ComboboxSelected>>", change_mode)

        def create():
            try:
                count = int(inputs[0].get())
                circular = mode.get() != "直线"
                dx, dy = (0, 0) if circular else (float(field.get()) for field in inputs[1:])
            except ValueError:
                self.app.error("请填写 2 到 64 的整数总数和有效间距。")
                return
            try:
                part = self.part.pattern(self.selected, count, dx, dy, circular=circular)
            except ValueError as error:
                self.app.error(str(error))
                return
            if self.commit(part, selection=self.selected):
                dialog.destroy()

        ttk.Button(dialog, text="生成阵列", command=create).grid(row=4, columnspan=2, pady=12)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Return>", lambda _: create())
        return dialog

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append((self.part, self.selected))
            self.part, self.selected = self.undo_stack.pop()
            self.refresh()
            self.app.show_sketch()

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append((self.part, self.selected))
            self.part, self.selected = self.redo_stack.pop()
            self.refresh()
            self.app.show_sketch()

    def new(self):
        menu = tk.Menu(self, tearoff=False)
        for label, part in [("矩形板", Part()), ("圆盘", Part(profile="circle", corner=0)), ("四孔板示例", demo())]:
            menu.add_command(label=label, command=lambda p=part: self.commit(p))
        menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def rebuild(self):
        if self.apply():
            self.app.build(self.part.script(), part=self.part)

