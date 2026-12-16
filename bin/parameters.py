"""把 Forma 脚本中独立定义的数字变成可编辑字段，保留表达式和其余文本。"""

from dataclasses import dataclass
import math
import re
import tkinter as tk
from tkinter import ttk


_LITERAL = re.compile(
    r"^(?P<indent>[ \t]*)(?P<name>[a-zA-Z][a-zA-Z0-9_]*)[ \t]*=[ \t]*"
    r"(?P<number>[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    r"[ \t]*(?:#[ \t]*(?P<comment>.*))?$"
)
_LABELS = {
    "w": "宽度", "l": "长度", "t": "厚度", "h": "高度", "r": "半径", "d": "直径",
    "bore": "中心孔直径", "bore_d": "中心孔直径", "od": "外径", "id": "内径",
    "d1": "第一段直径", "d2": "第二段直径", "d3": "第三段直径",
    "h1": "第一段高度", "h2": "第二段高度", "h3": "第三段高度",
    "seat_height": "座面高度", "seat_depth": "座面深度", "seat_y": "坐垫前后位置",
    "cushion_height": "坐垫厚度", "apron_thickness": "横撑厚度", "apron_height": "横撑高度",
    "front_x": "前腿横向位置", "front_y": "前腿纵向位置", "rear_x": "后腿横向位置",
    "rear_y": "后腿纵向位置", "back_rake": "靠背后移量", "back_spread": "靠背外扩量",
    "crest_z": "顶横梁底面高度", "crest_height": "顶横梁高度", "crest_bottom_width": "顶横梁下沿宽",
    "crest_top_width": "顶横梁上沿宽", "seat_front_width": "坐垫前宽", "seat_rear_width": "坐垫后宽",
    "front_leg_width": "前腿宽度", "rear_leg_width": "后腿宽度", "rear_leg_depth": "后腿深度",
}
_WORDS = {"plate":"板","width":"宽度","length":"长度","depth":"深度","thickness":"厚度","height":"高度",
          "bore":"中心孔","diameter":"直径","radius":"半径","hole":"孔","outer":"外","inner":"内",
          "base":"底座","shaft":"轴","hub":"轮毂","top":"顶部","rim":"外缘","leg":"支腿",
          "wall":"壁","flange":"法兰","edge":"边缘","chamfer":"倒角","fillet":"圆角","corner":"转角",
          "pitch":"间距","count":"数量","offset":"偏移","angle":"角度","gap":"间隙","slot":"槽",
          "slot_length":"槽长","x":" X","y":" Y","z":" Z","bcd":"分度圆直径","pcd":"分度圆直径"}


@dataclass(frozen=True)
class Parameter:
    line: int
    name: str
    label: str
    value: str
    start: int
    end: int


def literal_parameters(script):
    lines = script.splitlines()
    names = {}
    for line in lines:
        match = re.match(r"^\s*([a-zA-Z][a-zA-Z0-9_]*)\s*=", line)
        if match:
            key = match[1]
            names[key] = names.get(key, 0) + 1
    values = []
    for line, text in enumerate(lines):
        found = _LITERAL.match(text)
        if not found or names[found["name"]] != 1 or not math.isfinite(float(found["number"])):
            continue
        key = found["name"].lower()
        description = (found["comment"] or "").strip()
        if not re.search("[一-龥]", description):
            words = key.split("_")
            translated = "".join(_WORDS[k] for k in words) if all(k in _WORDS for k in words) else key
            description = _LABELS.get(key, translated)
        start, end = found.span("number")
        values.append(Parameter(line, found["name"], description[:26], found["number"], start, end))
    return values


def revise(script, changes):
    lines = script.splitlines(keepends=True)
    fields = {p.name:p for p in literal_parameters(script)}
    for key, value in changes.items():
        p = fields[key]
        text = value.strip()
        if text == p.value:
            continue
        try:
            if not math.isfinite(float(text)) or not re.fullmatch(
                r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text
            ):
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise ValueError("请在“" + p.label + "”中填写数字。") from exc
        old = lines[p.line]
        lines[p.line] = old[:p.start] + text + old[p.end:]
    return "".join(lines)


def parameter_dialog(app):
    script = app.editor.get("1.0", "end-1c")
    params = literal_parameters(script)
    if not params:
        app.status.set("没有独立的数字参数，可以直接用中文描述需要的修改。")
        return None
    window = tk.Toplevel(app)
    window.title("修改模型参数")
    window.transient(app)
    window.grab_set()
    scale = app.scale_ui
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="修改数值后在本机重建", style="Heading.TLabel").pack(anchor="w")
    ttk.Label(frame, text="未修改的参数和计算公式会保留。", foreground="#526783").pack(anchor="w", pady=(4, 10))
    table = tk.Canvas(frame, bg="white", highlightthickness=0, width=round(430*scale),
                      height=min(int(app.winfo_screenheight()*.46),round(min(len(params),10)*54*scale)))
    sb = ttk.Scrollbar(frame, command=table.yview)
    table.configure(yscrollcommand=sb.set)
    controls = ttk.Frame(frame)
    controls.pack(side="bottom", fill="x", pady=(10,0))
    sb.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)
    rows = ttk.Frame(table)
    item = table.create_window(0,0,window=rows,anchor="nw")
    rows.columnconfigure(0,weight=1)
    rows.bind("<Configure>", lambda event:table.configure(scrollregion=table.bbox("all")))
    table.bind("<Configure>", lambda event:table.itemconfigure(item, width=event.width))
    for event, direction in [("<Button-4>", -1), ("<Button-5>", 1)]:
        window.bind(event, lambda e, d=direction:table.yview_scroll(d,"units"))
    entries = {}
    for i, p in enumerate(params):
        labels = ttk.Frame(rows)
        labels.grid(row=i,column=0,sticky="w",pady=3)
        ttk.Label(labels,text=p.label,wraplength=round(240*scale)).pack(anchor="w")
        if p.label != p.name:
            ttk.Label(labels,text=p.name,foreground="#647a94",font=("Sans",8)).pack(anchor="w")
        entry = ttk.Entry(rows,width=12)
        entry.grid(row=i,column=1,padx=(8,10),sticky="ew",pady=4)
        entry.insert(0,p.value)
        entries[p.name]=entry

    def apply_values(_=None):
        if app.task:
            app.status.set("请等待当前任务完成。")
            return
        try:
            updated=revise(script,{key:field.get() for key,field in entries.items()})
        except ValueError as exc:
            app.error(str(exc))
            return
        window.destroy()
        if updated != script:
            app.build(updated)

    ttk.Button(controls,text="取消",command=window.destroy).pack(side="left")
    ttk.Button(controls,text="重建三维模型",style="Primary.TButton",command=apply_values).pack(side="right")
    window.bind("<Escape>", lambda e:window.destroy())
    window.bind("<Return>",apply_values)
    first=next(iter(entries.values()))
    first.focus_set()
    first.selection_range(0,"end")
    return window
