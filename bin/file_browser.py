"""看图时按文件名中的数字浏览同类文件，或按用户拖入顺序浏览一批文件。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from threading import Event
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, ttk

from file_actions import copy_name, copy_original, launch_folder, launch_window
from references import DRAWINGS, PICTURES
from sw_import import SW_DRAWING, SW_MODEL


MODELS = SW_MODEL | {
    ".step", ".stp", ".igs", ".iges", ".brep", ".fcstd", ".stpnc", ".p21", ".210", ".xbf",
    ".obj", ".stl", ".3ds", ".3mf", ".glb", ".gltf", ".ply", ".wrl", ".vrml", ".pts",
    ".vtk", ".vtu", ".vtp", ".vti", ".vtr", ".vts", ".vtm", ".vtkhdf", ".exo", ".ex2",
    ".spz", ".splat", ".mdl", ".gml",
}
SHEETS = DRAWINGS | {SW_DRAWING}
PROJECTS = {".ffsheet",".ffmark",".ffasm",".ff3d",".fpart",".forma"}
VIEWABLE = MODELS | SHEETS | PICTURES
FILTERS = {"全部类型": VIEWABLE | PROJECTS, "工程": PROJECTS, "三维模型": MODELS, "工程图纸": SHEETS, "图片": PICTURES,
           "SolidWorks": SW_MODEL | {SW_DRAWING}, "STEP": {".step", ".stp"}}
FOLDER, TREE, BATCH, RECENT = "文件夹", "含子文件夹", "本次打开", "最近打开"


def natural(path):
    fields = re.split(r"([0-9]+)", path.name.casefold())
    return tuple((len(s.lstrip("0")), s.lstrip("0"), len(s)) if i % 2 else s
                 for i, s in enumerate(fields)), path.name


def folder_files(folder, kinds=VIEWABLE, current=None):
    """只列当前层的普通文件，不跟随链接，不扫描子目录。"""
    files = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name.startswith("~$"):
                continue
            path = Path(entry.path)
            if (path.suffix.lower() in kinds and (path == current or not entry.name.startswith("."))
                    and entry.is_file(follow_symlinks=False)):
                files.append(path)
    return sorted(files, key=natural)


def nested_files(folder,stop):
    """只在明确选择含子文件夹时递归。在工作线程中列目录，不解析文件内容。"""
    result=[]
    visited=0
    denied=0
    def skip(_):
        nonlocal denied
        denied+=1
    folder=Path(folder)
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("请选择可读取的真实文件夹。")
    for root,dirs,files in os.walk(folder,onerror=skip,followlinks=False):
        if stop.is_set():
            return [],"已取消。"
        visited+=1+len(files)
        if visited>50000:
            return result,"仅检查前 5 万项，请缩小查找范围。"
        base=Path(root)
        dirs[:]=sorted(d for d in dirs if not d.startswith((".","~$")) and not (base/d).is_symlink())
        for name in sorted(files):
            if stop.is_set():
                return [],"已取消。"
            if name.startswith((".","~$")):
                continue
            p=base/name
            if p.suffix.lower() in VIEWABLE|PROJECTS and not p.is_symlink() and p.is_file():
                result.append(p)
                if len(result)>=5000:
                    return result,"最多显示 5000 个文件，请缩小查找范围。"
    return result,f"有 {denied} 个目录未能读取。" if denied else ""


def nearby(path):
    suffix = path.suffix.lower()
    kinds = PICTURES if suffix in PICTURES else SHEETS if suffix in SHEETS else MODELS
    return folder_files(path.parent, kinds, path) if suffix in kinds else []


def filter_files(files, query="", kind="全部类型", root=None):
    words = query.casefold().split()
    kinds = FILTERS[kind]
    return [p for p in files if p.suffix.lower() in kinds
            and all(word in (str(p.relative_to(root)) if root else p.name).casefold() for word in words)]


class FileBrowser:
    def __init__(self, app):
        self.app = app
        self.batch = []
        # 只保留本次会话中的原件，不将用户的路径写入磁盘。
        self.recent = []
        self.window = self.panel = None
        self._copy = None
        self.branch=None

    def _eligible(self, path):
        cache = getattr(self.app, "reference_dir", None)
        return (path is not None and path.suffix.lower() in VIEWABLE | PROJECTS
                and not path.name.startswith("~$")
                and not (cache and path.is_relative_to(cache.name)))

    def _available(self, path):
        return self._eligible(path) and not path.is_symlink() and path.is_file()

    def set_batch(self, paths):
        paths = (Path(p).expanduser().absolute() for p in paths)
        self.branch=None
        self.batch = list(dict.fromkeys(p.resolve() for p in paths if self._available(p)))
        if len(self.batch) < 2:
            self.batch.clear()
        return self.batch

    def remember(self, path):
        path = Path(path).absolute()
        if self._available(path):
            if path in self.recent:
                self.recent.remove(path)
            self.recent.insert(0, path)
            del self.recent[24:]

    def current(self):
        app = self.app
        if app.mode != "view" or app.linked_view or not app.file:
            return None
        if app.assembly or app.measurement or app.comparison:
            return None
        return app.sw_files.get(app.file, (app.file,))[0]

    def title(self, path):
        if path in self.batch:
            return f"{path.name}    {self.batch.index(path)+1} / {len(self.batch)}"
        return path.name

    def actions(self, path):
        if not self._eligible(path):
            return []
        self.remember(path)
        word = "件" if path.suffix.lower() in MODELS else "张" if path.suffix.lower() in PICTURES else "份"
        return [("上一" + word, lambda: self.move(-1)), ("下一" + word, lambda: self.move(1)),
                ("文件列表", self.show)]

    def file_actions(self, path=None):
        commands=[("新窗口打开", partial(self.open_new, path)), ("所在目录", partial(self.open_folder, path)),
                  ("复制路径", partial(self.copy_path, path)), ("另存副本", partial(self.save_copy, path))]
        if path and path.suffix.lower()==".sldasm":
            commands.append(("打包装配",partial(self.pack,path)))
        return commands

    def pack(self,path):
        from pack_panel import PackPanel
        source=self._source(path)
        if source:
            self.app.pack_panel=PackPanel(self.app,source)
            return self.app.pack_panel

    def files(self, current):
        if current in self.batch:
            return [p for p in self.batch if self._available(p)]
        if not self._eligible(current):
            return []
        try:
            return nearby(current)
        except OSError:
            self.app.error("无法读取当前文件夹。")
            return []

    def move(self, direction):
        current = self.current()
        if not current:
            return
        if self.branch and current in self.batch:
            pos=self.batch.index(current)
            for distance in range(1,len(self.batch)):
                p=self.batch[(pos+direction*distance)%len(self.batch)]
                if self._available(p):
                    return self.open(p)
            self._status("当前筛选中没有其他可用文件。")
            return
        files = self.files(current)
        if current not in files or len(files) < 2:
            self.app.status.set("没有其他同类文件。可以将多个模型、图纸或图片一起拖入看图页。")
            return
        self.open(files[(files.index(current) + direction) % len(files)])

    def _status(self, text):
        self.app.status.set(text)
        if self.window and self.window.winfo_exists():
            self.panel.note.set(text)

    def _source(self, path):
        path = Path(path).absolute() if path else self.current()
        if self._available(path):
            return path
        self._status("找不到可用的原件，请刷新列表或重新选择文件。")

    def open(self, path):
        if self.app.task:
            self._status("正在处理文件，请等处理完成或取消后再切换。")
            return
        source = self._source(path)
        if source:
            self.app.load(source)

    def open_new(self, path=None):
        source = self._source(path)
        if source:
            try:
                process = launch_window(source)
                self._status(f"已启动新窗口    {source.name}")
                self._watch(process, "独立看图窗口")
            except OSError as exc:
                self._status(f"无法启动新窗口    {exc}")

    def open_folder(self, path=None):
        source = self._source(path)
        if source:
            try:
                process = launch_folder(source)
                self._status(f"已请求打开目录    {source.parent}")
                self._watch(process, "文件管理器")
            except OSError as exc:
                self._status(f"无法打开目录    {exc}")

    def _watch(self, process, label):
        # 子窗口可以独立运行。只在本窗口存活时回收退出状态，不阻塞看图。
        code = process.poll()
        if code is None:
            self.app.after(1000, self._watch, process, label)
        elif code:
            self._status(f"{label}未正常退出（返回码 {code}）。")

    def copy_path(self, path=None):
        source = self._source(path)
        if source:
            try:
                self.app.clipboard_clear()
                self.app.clipboard_append(str(source))
                self._status(f"已复制原件路径    {source.name}")
            except tk.TclError:
                self._status("无法访问剪贴板，请稍后再试。")

    def save_copy(self, path=None):
        if self._copy:
            self._status("正在另存副本，请稍后再试。")
            return
        source = self._source(path)
        if not source:
            return
        parent = self.window if self.window and self.window.winfo_exists() else self.app
        target = filedialog.asksaveasfilename(
            parent=parent, title="另存副本 · 只复制此文件，关联文件需另行保留",
            initialdir=str(source.parent), initialfile=copy_name(source), defaultextension=source.suffix,
            confirmoverwrite=False)
        if not target:
            return
        self._status(f"正在复制    {source.name}")
        # 大装配复制期间保持窗口响应，工作线程不访问 Tk。
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="file-copy")
        self._copy = worker.submit(copy_original, source, Path(target))
        worker.shutdown(wait=False)
        self._check_copy()

    def _check_copy(self):
        if not self._copy.done():
            self.app.after(75, self._check_copy)
            return
        task, self._copy = self._copy, None
        try:
            target = task.result()
        except FileExistsError:
            self._status("目标已存在，未覆盖任何文件。请使用新的文件名。")
        except (OSError, ValueError) as exc:
            self._status(f"另存失败    {exc}")
        else:
            if self.window and self.window.winfo_exists():
                self.panel.refresh()
            self._status(f"已另存单文件副本    {target}")

    def _choose_folder(self, current=None):
        parent = self.window if self.window and self.window.winfo_exists() else self.app
        return filedialog.askdirectory(parent=parent, title="选择看图文件夹", mustexist=True,
                                       initialdir=str(current) if current else None)

    def find_in_folder(self):
        current=self.current()
        if current is None:
            import pinned_files
            current=next((p for p in pinned_files.load() if p.is_file()),None)
        folder=self._choose_folder(current.parent if current else None)
        if folder:
            self._show(TREE,Path(folder).absolute())
            self.panel.entry.focus_set()

    def show_folder(self, folder=None):
        if folder is None:
            current = self.current()
            folder = self._choose_folder(current.parent if current else None)
        if folder:
            return self._show(FOLDER, Path(folder).absolute())

    def show_recent(self):
        return self._show(RECENT)

    def show(self):
        current = self.current()
        if not self._eligible(current):
            return self.show_recent()
        if current in self.batch and self.branch:
            return self._show(TREE,self.branch)
        return self._show(BATCH if current in self.batch else FOLDER, current.parent)

    def _show(self, scope, folder=None):
        if self.window and self.window.winfo_exists():
            self.window.lift()
            self.panel.change_scope(scope, folder)
        else:
            self.panel = _FileList(self, scope, folder)
            self.window = self.panel.win
        return self.panel.entry, self.panel.table


class _FileList:
    """搜索和筛选只影响列表，翻件仍按原有的文件夹或拖入顺序。"""

    def __init__(self, browser, scope, folder):
        self.browser = browser
        app = browser.app
        win = self.win = tk.Toplevel(app)
        win.withdraw()
        win.transient(app)
        win.title("文件列表")
        self.scale = getattr(app, "scale_ui", 1)
        self.current = browser.current()
        self.folder = folder or (self.current.parent if browser._eligible(self.current) else None)
        self.files = self.visible = []
        self.scope = tk.StringVar(win)
        self.kind = tk.StringVar(win, "全部类型")
        self.query = tk.StringVar(win)
        self.count = tk.StringVar(win)
        self.path = tk.StringVar(win)
        self.note = tk.StringVar(win)
        self.sort_by = None
        self.descending = False
        self._columns = 0
        self.searching=None
        self.search_event=None
        self.halt=None
        self.warning=""
        style = ttk.Style(win)
        style.configure("FileList.TCombobox", background="#edf3fb", bordercolor="#c5d3e4",
                        arrowcolor="#556b84", padding=4)
        style.map("FileList.TCombobox", fieldbackground=[("readonly", "#f7faff")])
        style.configure("FileList.Treeview.Heading", background="#edf3fb", foreground="#374d68",
                        relief="flat", borderwidth=0, padding=(4, 5))

        frame = ttk.Frame(win, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        header = ttk.Frame(frame)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, textvariable=self.count, style="Heading.TLabel").pack(side="left")
        ttk.Button(header, text="刷新", width=-1, command=self.refresh).pack(side="right")
        ttk.Button(header, text="选文件夹", width=-1, command=self.choose_folder).pack(side="right", padx=6)

        search = ttk.Frame(frame)
        search.grid(row=1, column=0, sticky="ew", pady=9)
        scopes = [FOLDER,TREE,BATCH,RECENT] if browser.batch and not browser.branch else [FOLDER,TREE,RECENT]
        scope_box = ttk.Combobox(search, textvariable=self.scope, values=scopes, state="readonly",
                                 style="FileList.TCombobox", width=8)
        scope_box.pack(side="left", padx=(0, 8))
        scope_box.bind("<<ComboboxSelected>>", lambda _: self.change_scope(self.scope.get()))
        kinds = ttk.Combobox(search, textvariable=self.kind, values=tuple(FILTERS), state="readonly",
                             style="FileList.TCombobox", width=10)
        kinds.pack(side="right", padx=(8, 0))
        kinds.bind("<<ComboboxSelected>>", self.filter)
        ttk.Label(search, text="搜索").pack(side="left", padx=(0, 5))
        self.entry = ttk.Entry(search, textvariable=self.query, width=4)
        self.entry.pack(side="left", fill="x", expand=True)

        body = ttk.Frame(frame)
        body.grid(row=2, column=0, sticky="nsew")
        table = self.table = ttk.Treeview(body, show="headings", selectmode="browse", height=9, style="FileList.Treeview",
                                          columns=("name", "folder", "type", "current"))
        self.headings = {"name": "文件名", "folder": "所在文件夹", "type": "格式"}
        table.heading("current", text="状态")
        for column in self.headings:
            table.heading(column, command=partial(self.sort, column), anchor="w")
        for column, width in (("current", 48), ("name", 260), ("type", 85), ("folder", 155)):
            table.column(column, width=round(width * self.scale), minwidth=10, stretch=column == "name",
                         anchor="center" if column == "current" else "w")
        table.tag_configure("current", foreground="#1463ce")
        scroll = ttk.Scrollbar(body, orient="vertical", command=table.yview)
        scroll.pack(side="right", fill="y")
        table.configure(yscrollcommand=scroll.set)
        table.pack(side="left", fill="both", expand=True)

        self.location = ttk.Entry(frame, textvariable=self.path, state="readonly", width=1)
        self.location.grid(row=3, column=0, sticky="ew", pady=(8, 3))
        info = ttk.Frame(frame)
        info.grid(row=4, column=0, sticky="ew", pady=(0, 9))
        self.hint = ttk.Label(info, text="回车打开    Ctrl + 回车新窗口    Esc 返回", foreground="#556b84")
        ttk.Label(info, textvariable=self.note, width=1, foreground="#556b84").pack(side="left", fill="x", expand=True)
        footer = ttk.Frame(frame)
        footer.grid(row=5, column=0, sticky="ew")
        self.buttons = []
        self.menu = tk.Menu(win, tearoff=False)
        for label, callback in [("打开所选", self.choose), *browser.file_actions(), ("关闭", win.destroy)]:
            if label not in ("打开所选", "关闭"):
                callback = partial(self.run, label)
            style = "Primary.TButton" if label == "打开所选" else "TButton"
            self.buttons.append(ttk.Button(footer, text=label, command=callback, style=style, width=-1))
            if label != "关闭":
                self.menu.add_command(label=label, command=callback)
        footer.bind("<Configure>", self.fit_buttons)
        table.bind("<Configure>", self.fit_table)
        table.bind("<<TreeviewSelect>>", self.details)
        table.bind("<Double-1>", self.choose)
        table.bind("<Button-3>", self.context_menu)
        table.bind("<Control-c>", lambda _: self.run("复制路径"))
        self.entry.bind("<Down>", lambda _: table.focus_set())
        self._trace = self.query.trace_add("write", self.filter)
        win.bind("<Destroy>", self.dispose)
        for widget in (self.entry, table):
            widget.bind("<Return>", self.choose)
            widget.bind("<KP_Enter>", self.choose)
            widget.bind("<Control-Return>", lambda _: self.run("新窗口打开"))
            widget.bind("<Control-Shift-S>", lambda _: self.run("另存副本"))
        win.bind("<Escape>", lambda _: win.destroy())
        win.bind("<Control-f>", self.focus_search)
        win.bind("<F5>", self.refresh)

        self.change_scope(scope)
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        width, height = min(round(710 * self.scale), sw - 24), min(round(510 * self.scale), sh - 64)
        x = max(0, min(sw - width, app.winfo_rootx() + (app.winfo_width() - width) // 2))
        y = max(0, min(sh - height, app.winfo_rooty() + (app.winfo_height() - height) // 2))
        win.minsize(min(width, round(360 * self.scale)), min(height, round(370 * self.scale)))
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.deiconify()
        win.update_idletasks()
        win.grab_set()
        self.focus_search()

    def dispose(self, event):
        if event.widget is self.win:
            self.stop_search()
            self.query.trace_remove("write", self._trace)
            if self.browser.panel is self:
                self.browser.panel = self.browser.window = None

    def fit_buttons(self, event):
        width = max(b.winfo_reqwidth() for b in self.buttons) + 6
        columns = 6 if event.width >= 6 * width else 3 if event.width >= 3 * width else 2
        if columns != self._columns:
            self._columns = columns
            for i, button in enumerate(self.buttons):
                event.widget.columnconfigure(i, weight=int(i < columns), uniform="buttons" if i < columns else "")
                button.grid(row=i // columns, column=i % columns, padx=2, pady=2, sticky="nsew")

    def fit_table(self, event=None):
        columns = ("current", "name", "type")
        if self.table.winfo_width() > 510 * self.scale:
            if self.scope.get() != FOLDER:
                columns += ("folder",)
            self.hint.pack(side="right", padx=(6, 0))
        else:
            self.hint.pack_forget()
        if self.table["displaycolumns"] != columns:
            self.table.configure(displaycolumns=columns)
        if self.table.selection():
            self.table.see(self.table.selection()[0])

    def focus_search(self, event=None):
        self.entry.focus_set()
        self.entry.selection_range(0, "end")
        return "break"

    def choose_folder(self):
        folder = self.browser._choose_folder(self.folder)
        if folder:
            self.change_scope(TREE if self.scope.get()==TREE else FOLDER, Path(folder))
        else:
            self.scope.set(self._active_scope)

    def change_scope(self, scope, folder=None):
        self.files=[]
        self.folder = folder or self.folder
        if scope in (FOLDER,TREE) and not self.folder:
            self.choose_folder()
            return
        self._active_scope = scope
        self.scope.set(scope)
        self.sort_by = "name" if scope in (FOLDER,TREE) else None
        self.hint.configure(text="输入文件名搜索    双击打开" if scope==TREE else "回车打开    Ctrl + 回车新窗口    Esc 返回")
        self.descending = False
        self.kind.set("全部类型")
        if self.query.get():
            self.query.set("")
        self.fit_table()
        self.refresh()

    def stop_search(self):
        if self.halt:
            self.halt.set()
        if self.search_event:
            self.win.after_cancel(self.search_event)
        self.halt=self.searching=self.search_event=None

    def search_nested(self):
        self.files=[]
        self.filter()
        self.note.set("查找子文件夹中的模型和图纸…")
        self.halt=Event()
        worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix="list-files")
        self.searching=worker.submit(nested_files,self.folder,self.halt)
        worker.shutdown(wait=False)
        def poll():
            self.search_event=None
            if not self.searching.done():
                self.search_event=self.win.after(40,poll)
                return
            future,self.searching=self.searching,None
            try:
                self.files,self.warning=future.result()
            except (OSError,ValueError,RecursionError):
                self.files,self.warning=[],"子文件夹不可读或层级过深，请换一个范围。"
            self.filter()
        self.search_event=self.win.after(30,poll)

    def refresh(self, event=None):
        self.stop_search()
        self.warning=""
        scope = self.scope.get()
        if scope==TREE:
            return self.search_nested()
        error = ""
        if scope == FOLDER:
            try:
                self.files = folder_files(self.folder,VIEWABLE | PROJECTS,current=self.current)
            except OSError:
                self.files = []
                error = "无法读取文件夹，请检查权限或重新选择。"
        else:
            files = self.browser.batch if scope == BATCH else self.browser.recent
            self.files = [p for p in files if self.browser._available(p)]
        self.filter()
        if error:
            self.note.set(error)

    def sort(self, column):
        self.descending = not self.descending if self.sort_by == column else False
        self.sort_by = column
        self.filter()

    def filter(self, *_):
        selected = self.selected()
        tree=self.scope.get()==TREE
        self.visible = filter_files(self.files, self.query.get(), self.kind.get(),self.folder if tree else None)
        table = self.table
        table.delete(*table.get_children())
        for column, label in self.headings.items():
            arrow = (" ↓" if self.descending else " ↑") if self.sort_by == column else ""
            table.heading(column, text=label + arrow)
        if self.sort_by:
            keys = {"name": natural, "folder": lambda p: (natural(p.parent), natural(p)),
                    "type": lambda p: (p.suffix.lower(), natural(p))}
            self.visible.sort(key=keys[self.sort_by], reverse=self.descending)
        self.count.set(f"文件列表    {len(self.visible)} / {len(self.files)}")
        if self.warning:
            self.count.set(f"已列 {len(self.visible)} 项，部分未查")
        for index, path in enumerate(self.visible):
            active = path == self.current
            parent=str(path.parent.relative_to(self.folder)) if tree else path.parent.name or str(path.parent)
            table.insert("", "end", iid=str(index), tags=("current",) if active else (),
                         values=(path.name, parent,
                                 path.suffix[1:].upper(), "当前" if active else ""))
        if self.visible:
            chosen = selected if selected in self.visible else self.current
            item = str(self.visible.index(chosen)) if chosen in self.visible else "0"
            table.selection_set(item)
            table.focus(item)
            table.see(item)
        self.details()
        if self.warning:
            self.note.set(self.warning)

    def selected(self):
        selection = self.table.selection()
        return self.visible[int(selection[0])] if selection else None

    def details(self, event=None):
        path = self.selected()
        if event is not None and getattr(self, "_shown", None) == path:
            return
        self._shown = path
        for button in self.buttons[:-1]:
            button.configure(state="normal" if path else "disabled")
        self.path.set(str(path or (self.folder if self.scope.get() == FOLDER else "") or ""))
        self.location.xview_moveto(1)
        if not path:
            if self.files:
                self.note.set("没有匹配的文件。请调整搜索词或文件类型。")
            elif self.scope.get() == RECENT:
                self.note.set("本次会话尚无可用记录，请先选择文件夹。")
            else:
                self.note.set("这里没有支持的模型、图纸或图片。")
            return
        try:
            info = path.stat()
            size = info.st_size
            unit = "B"
            for unit in ("B", "KB", "MB", "GB", "TB"):
                if size < 1024:
                    break
                size /= 1024
            stamp = datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M")
            self.note.set(f"{round(size, 1):g} {unit}    ·    {stamp}")
        except OSError:
            self.note.set("文件不可用，请按 F5 刷新。")

    def run(self, label):
        path = self.selected()
        if path:
            dict(self.browser.file_actions(path))[label]()
        return "break"

    def choose(self, event=None):
        if event and event.type == tk.EventType.ButtonPress and not self.table.identify_row(event.y):
            return
        path = self.selected()
        if not path:
            return
        if self.browser.app.task:
            self.note.set("正在处理文件，请稍后再打开。")
            return
        if not self.browser._source(path):
            return
        scope=self.scope.get()
        if scope==TREE:
            self.browser.batch=list(self.visible)
            self.browser.branch=self.folder
        elif scope!=BATCH:
            self.browser.batch.clear()
            self.browser.branch=None
        self.win.destroy()
        if path != self.current:
            self.browser.open(path)
        return "break"

    def context_menu(self, event):
        item = self.table.identify_row(event.y)
        if item:
            self.table.selection_set(item)
            self.table.focus(item)
            if self.menu.entrycget("end","label")=="打包装配":
                self.menu.delete("end")
            if self.selected().suffix.lower()==".sldasm":
                def bundle():
                    path=self.selected()
                    self.win.destroy()
                    self.browser.pack(path)
                self.menu.add_command(label="打包装配",command=bundle)
            self.menu.tk_popup(event.x_root, event.y_root)
        return "break"
