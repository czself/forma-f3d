#!/usr/bin/env python3
"""本地图片、三维查看及参数化零件工作台。"""

import json
import os
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from tkinter import filedialog, font, messagebox, simpledialog, ttk

from PIL import Image

from ai_panel import AiPanel, Examples, dimensions, inspect_window
from design_record import read_record
from comparison import Comparison
from step_features import StepFeatures
from sw_import import SW_MODEL, SW_DRAWING
from assembly import AssemblyPanel, part_label
from measurement import Measurement
from mesh_panel import MeshPanel
from file_actions import copy_original,save_data
import convert_model
from model_settings import ModelSettings
from guide import guide
from file_browser import FileBrowser
from part import Part
from picture import Picture
from project import pack_project, unpack_project
from reader import Reader
from ruler import Ruler
from references import Reference, References, DRAWINGS, PICTURES, LIMIT
from sketch import PartPanel, Sketch
from transfer import install_drop, paste_image
from viewport import Viewport
from workbench import Workbench

BIN = Path(__file__).resolve().parent
ROOT = BIN.parent
FORMA = next((path / "node_modules/forma-3d/bin/forma.mjs" for path in (ROOT, ROOT.parent)
              if (path / "node_modules/forma-3d/bin/forma.mjs").is_file()), None)
DRAW_PYTHON = Path("/usr/bin/python3") if Path("/usr/bin/python3").is_file() else Path(sys.executable)
SAMPLE = 'units("mm")\nbase = box(80, 50, 12) | bevel(vertical, 3)\n'
NAVY = "#10263f"
BLUE = "#1463ce"
MUTED = "#556b84"
PROVIDER = os.getenv("FORMA_CC_PROVIDER", "0.15")


class Studio(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Forma + F3D   ·   看图与建模")
        try:
            self.iconphoto(True,tk.PhotoImage(file=ROOT/"forma-f3d-studio.png"))
        except tk.TclError:
            pass
        # XWayland 下 Xft 字号可能比 Tk 报告的屏幕 DPI 大一倍以上。
        self.scale_ui = max(1, font.Font(family="Sans", size=10).measure("零件") / 28)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(round(1380*self.scale_ui), int(sw*.86))
        height = min(round(900*self.scale_ui), int(sh*.80))
        self.geometry(f"{width}x{height}+{(sw-width)//2}+{(sh-height)//2}")
        self.minsize(min(sw-40, round(980*self.scale_ui)), min(sh-110, round(690*self.scale_ui)))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refs = References()
        self.file = self.result = self.last_image = None
        self.ai_step = self.ai_part = self.ai_record = None
        self.ai_ready = False
        self.ai_version = 0
        self.versions = []
        self.drafts={}
        self.assembly = self.comparison = self.ruler = self.section_dialog = None
        self.mark_draft = self.markup = None
        self.measurement = None
        self.reader = None
        self.targets = []
        self.reference_dir = tempfile.TemporaryDirectory(prefix="forma-references-")
        self.multi_view = None
        self.drawing = None
        self.finder=self.layers=None
        self.drawing_info=None
        self.linked_view = None
        self.rendered_pages = {}
        self.sw_files = {}
        self.mesh_preview=self.mesh_panel=None
        self.pair=None
        self.browser = FileBrowser(self)
        self.page_serial = 0
        self.task = None
        self.mode = ""
        self.output = tk.StringVar(value=str(Path.home() / "FormaF3D"))
        self.options = tk.StringVar()
        self.status = tk.StringVar()
        self.style_ui()
        self.edit_sources={}
        self.ui=Workbench(self)
        footer = tk.Frame(self, bg=NAVY)
        footer.pack(side="bottom", fill="x")
        tk.Label(footer, textvariable=self.status, bg=NAVY, fg="white", anchor="w",
                 padx=14, pady=6).pack(side="left", fill="x", expand=True)
        self.cancel = tk.Button(footer, text="取消任务", command=self.cancel_job, bd=0)
        self.tool_buttons = []
        self.toolbar = ttk.Frame(self, padding=(10, 6))
        self.toolbar.bind("<Configure>", self.fit_tools)
        self.toolbar.pack(fill="x")
        body = tk.Frame(self, bg="#c6d3e4")
        body.pack(fill="both", expand=True)
        self.side = ttk.Frame(body, width=round(298*self.scale_ui))
        self.side.pack_propagate(False)
        self.stage = tk.Frame(body, bg="#e7edf5")
        self.stage.pack(side="right", fill="both", expand=True, padx=(1, 0))
        self.picture = Picture(self.stage)
        self.viewport = Viewport(self.stage,self.viewer_error,self.reference_dir.name,self.save_screenshot)
        self.design = PartPanel(self.side, self.stage, self)
        self.ai_sketch = Sketch(self.stage, SimpleNamespace(app=self,part=self.design.part,index=None))
        for event in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"):
            self.ai_sketch.unbind(event)
        self.model_settings = ModelSettings.initial(PROVIDER)
        self.ai = AiPanel(self.side, self, SAMPLE)
        self.prompt = self.ai.prompt
        self.editor = self.ai.editor
        self.ref_name = self.ai.ref_name
        self.empty = tk.Frame(self.stage, bg="#e7edf5")
        self.ai_empty = Examples(self.stage, self, ROOT)
        self.drop_enabled = install_drop(self)
        self.ui.attach()
        self.bind("<F1>",lambda _:guide(self))
        self.bind("<Control-o>", lambda _: self.choose())
        self.bind("<Control-f>",lambda _:self.find_drawing())
        self.bind("<Control-q>",lambda _:self.close())
        self.bind("<Control-v>", self.paste)
        self.bind("<Control-Shift-V>", lambda _:self.paste())
        self.bind("<Control-s>", lambda _: self.save())
        self.bind("<Control-z>", lambda _: self.history(False))
        self.bind("<Control-y>", lambda _: self.history(True))
        for key, step in [("<Left>", -1), ("<Right>", 1)]:
            self.bind(key, lambda _, direction=step: self.browse(direction))
        for key,step in [("<Prior>",-1),("<Next>",1)]:
            self.bind(key,lambda _, direction=step: self.browse(direction))
        for key,step in [("<Alt-Left>",-1),("<Alt-Right>",1)]:
            self.bind(key,lambda _, direction=step: self.browser.move(direction))
        self.bind("<Control-b>", lambda _: self.rebuild())
        self.bind("<F11>", lambda _: self.attributes("-fullscreen", not self.attributes("-fullscreen")))
        self.bind("<F12>",lambda _:self.measurement.save_png() if self.measurement else
                  self.ruler.save_png() if self.ruler else
                  self.pair.capture("save") if self.pair else
                  self.mesh_panel.capture("save") if self.mesh_panel else
                  self.assembly.picker.capture("save") if self.assembly and self.assembly.picker else
                  self.viewport.key("F12") if self.viewport.winfo_ismapped() else None)
        self.bind("<Escape>", lambda _: self.escape())
        self.open_view()

    def show_library(self,*,part=False,verify=False):
        from library_panel import open_dialog
        return open_dialog(self,part=part,verify=verify)

    def ask_manual(self,paths=None,*,page=None):
        from manual_qa import open_dialog
        if paths is None:
            if self.surface is self.picture and self.drawing and self.drawing[0].suffix.lower()==".pdf":
                paths=[self.drawing[0]]
                page=self.drawing[1]
            else:
                paths=[]
        return open_dialog(self,paths,page=page)

    def show_logs(self,path=None):
        try:
            from signal_log import open_dialog
        except ImportError:
            self.status.set("日志曲线需要本机 Python 支持 NumPy 和 Pillow。")
            return
        return open_dialog(self,path)

    def open_document_page(self,path,page):
        from manual_qa_data import pdf_path
        source=pdf_path(Path(path))
        if type(page) is not int or not 1<=page<=999999:
            raise ValueError("页码必须是正整数。")
        child=subprocess.Popen([sys.executable,Path(__file__).resolve(),"--pdf-page",str(page),str(source)],
                    stdin=subprocess.DEVNULL,start_new_session=True)
        self.browser._watch(child,"资料原页")
        self.status.set(f"已在新窗口打开  {source.name}    第 {page} 页")
        return child

    def start_pair(self,other=None,base=None):
        from pair_panel import start
        return start(self,other,base)

    def markup_view(self,**kw):
        from mark_panel import start
        return start(self,**kw)

    def open_example(self,key):
        if key=="layout":
            return self.load(ROOT/"docs/示例/08-收纳盒装配.ffasm")
        names = {"plate":"01-四孔板", "slot":"02-沉孔槽板", "shaft":"03-阶梯轴",
                 "chair":"04-木椅", "bosses":"05-原件加槽与凸台","stock":"06-侧孔底座","box":"07-收纳盒"}
        folder = Path.home()/"FormaF3D"/"AI示例"/names[key]
        if (folder/"design.json").is_file():
            self.open_design(folder)
            return
        offline=ROOT/"docs/示例"/(names[key]+".ff3d")
        if offline.is_file():
            self.open_project(offline)
            return
        if not self.can_replace():
            return
        if key == "shaft":
            self.build((ROOT/"examples"/"stepped.forma").read_text())
        elif key == "stock":
            self.build(operations=json.loads((ROOT/"examples/side-hole.json").read_text())["operations"],
                       stock=Part.loads((ROOT/"examples/stock.fpart").read_text()))
        elif key in ("plate","slot"):
            self.build(part=Part.loads((ROOT/"examples"/(key+".fpart")).read_text()))
        else:
            self.status.set("请先打开示例目录中的模型。")

    def style_ui(self):
        self.option_add("*Font", ("Sans", 10))
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=("Sans", 10), background="white", foreground=NAVY)
        style.configure("Heading.TLabel", font=("Sans", 12, "bold"))
        style.configure("TButton", padding=(7, 6), background="#edf3fb",
                        borderwidth=0, relief="flat", focuscolor="#aac9f0")
        style.map("TButton", background=[("active", "#d7e7fc")])
        style.configure("Primary.TButton", background=BLUE, foreground="white", padding=(8, 8))
        style.map("Primary.TButton", background=[("active", "#0f50ae")])
        style.configure("TEntry", padding=5, fieldbackground="#f7faff", bordercolor="#c5d3e4")
        style.configure("Treeview", rowheight=round(25*self.scale_ui), bordercolor="#d7e2f1", fieldbackground="#f6f9fd")
        style.map("Treeview", background=[("selected", "#d4e7ff")], foreground=[("selected", "#114f9f")])

    def save_screenshot(self,path):
        folder=Path(self.output.get()).expanduser()/"截图"
        target=folder/datetime.now().strftime("模型-%Y%m%d-%H%M%S-%f.png")
        try:
            folder.mkdir(parents=True,exist_ok=True)
            with path.open("rb") as src,target.open("xb") as dst:
                shutil.copyfileobj(src,dst)
            path.unlink()
        except OSError as exc:
            self.status.set(f"无法保存截图，请用“问当前视图”另存图片。{exc}")
            return
        self.status.set(f"已保存截图到 {target}")

    def read_view(self,path):
        if self.assembly and self.assembly.picker:
            return self.assembly.picker.capture("ask")
        if self.mesh_panel:
            return self.mesh_panel.capture("ask")
        if self.task or (self.assembly and self.assembly.proc):
            self.status.set("请等当前任务完成后再取图。")
            return
        if self.reader:
            self.reader.close()
        self.status.set("正在从 F3D 获取当前视图，仅在点“提问”后发送。")
        def ready(png):
            if not self.task and not self.reader:
                self.ask_drawing(images=[png],snapshot=path)
        self.viewport.capture(ready,self.status.set)

    def ask_drawing(self,**sources):
        if self.ruler:
            self.ruler.close()
        if self.picture.select_callback:
            self.picture.select()
        if self.reader:
            self.reader.close()
            return
        if self.task:
            self.status.set("请先等待当前任务完成，或取消后再提问。")
            return
        return Reader(self,**sources)

    def select_area(self):
        self.picture.paper.cancel_region()
        if self.ruler:
            self.ruler.close()
        if self.task:
            self.status.set("请先完成当前任务或取消。")
            return
        if self.reader:
            self.reader.close()
        if self.picture.select_callback:
            self.picture.select()
            self.status.set("已取消框选。")
            return
        self.picture.select(self.ask_area)
        self.status.set("在图上按住左键拖出矩形，只读框内内容。松开后可预览，Esc 取消。")

    def ask_area(self,box):
        if self.surface!=self.picture or self.task:
            self.picture.select()
            return
        source=self.picture.source
        def finish(crop):
            if self.picture.source is not source or self.reader or self.task or self.surface is not self.picture:
                return
            return self.finish_area(box,crop)
        if self.picture.paper.region(box,finish):
            self.status.set("正在用 PDF 原页重绘框选区域，按 Esc 取消。")
            return
        return finish(None)

    def finish_area(self,box,crop):
        target=Path(self.reference_dir.name)/f"框选-{time.monotonic_ns()}.png"
        try:
            if crop is None:
                crop=self.picture.source.crop(box)
            crop.info.clear()
            crop.thumbnail((2048,2048))
            crop.save(target)
        except (OSError, ValueError) as exc:
            self.picture.select()
            self.error(f"无法准备选中的区域\n{exc}")
            return
        return self.ask_drawing(images=[target],region=True)

    def start_ruler(self,image,info=None):
        if self.task:
            self.status.set("请先完成当前任务或取消。")
            return
        if self.ruler:
            self.ruler.close()
            return
        if self.reader:
            self.reader.close()
        self.ruler=Ruler(self,image,info or {})

    def switch(self, mode, surface, actions):
        if self.section_dialog:
            self.section_dialog.close()
        if self.finder and not self.finder.keep_for_page(surface):
            self.finder.close()
        if surface is not self.picture:
            self.picture.paper.clear()
        if self.ruler:
            self.ruler.close(restore=False)
        self.picture.select()
        if self.reader:
            self.reader.close(restore=False)
        if self.pair and self.pair is not surface:
            self.pair.finish()
        if self.comparison:
            old=self.comparison
            self.comparison=None
            self.viewport.stop()
            old.destroy()
            shutil.rmtree(old.folder,ignore_errors=True)
        if self.measurement and self.measurement is not surface:
            self.measurement.dispose()
        if self.mesh_panel and self.mesh_panel.canvas is not surface:
            self.mesh_panel.close(restore=False)
        if self.assembly:
            self.assembly.close(restore=False)
        if surface is not self.viewport:
            self.viewport.stop()
        self.mode = mode
        self.linked_view = None
        title="Forma + F3D   ·   看图与建模"
        if mode=="view" and self.file and surface in (self.viewport,self.picture):
            source=self.sw_files.get(self.file,(self.file,))[0]
            if not source.is_relative_to(self.reference_dir.name) or source.name.startswith("所选部件-"):
                title=self.browser.title(source)+"    ·    Forma + F3D"
        self.title(title)
        self.page_serial += 1
        self.side.configure(width=round((322 if mode == "ai" else 298)*self.scale_ui))
        for key, button in self.nav.items():
            button.configure(bg=BLUE if mode == key else NAVY)
        for child in self.side.pack_slaves():
            child.pack_forget()
        if mode == "view":
            self.side.pack_forget()
        else:
            self.side.pack(side="left", fill="y", before=self.stage)
            panel = self.design if mode == "part" else self.ai
            panel.pack(fill="both", expand=True)
        for child in self.stage.pack_slaves():
            child.pack_forget()
        surface.pack(fill="both", expand=True)
        self.surface = surface
        for child in self.toolbar.winfo_children():
            child.destroy()
        if (surface is self.picture or surface is self.viewport or self.mesh_panel and surface is self.mesh_panel.canvas
                or any(label=="问当前视图" for label,_ in actions)):
            actions=list(actions)+[("批注",self.markup_view)]
        if mode=="view" and surface in (self.picture,self.viewport) and self.file and not any(label.startswith("返回") for label,_ in actions):
            from pair_data import SUPPORTED
            original=self.sw_files.get(self.file,(self.file,))[0]
            if original.suffix.lower() in SUPPORTED and not original.is_relative_to(self.reference_dir.name):
                actions=list(actions)+[("同窗对照",self.start_pair)]
            if original.suffix.lower() in SW_MODEL|{".step",".stp",".pdf",".dxf",".svg"} and not original.is_relative_to(self.reference_dir.name):
                from sw_drawing import companion_actions
                actions=list(actions)+companion_actions(self,original)
            if (original.suffix.lower()==".sldasm" and
                    not any(label=="查看留存" for label,_ in actions) and
                    not self.sw_files.get(self.file,(None,{}))[1].get("retained")):
                from sw_retained import location
                if location(original.resolve()).is_file():
                    actions=list(actions)+[("查看留存",lambda:self.inspect_source(original,"sw_mesh",selection={"retained":True}))]
            if original.suffix.lower() in SW_MODEL|{SW_DRAWING}:
                from sw_inspector import inspect_document
                actions=list(actions)+[("设计树",lambda:inspect_document(self,original))]
        self.ui.switch(surface,actions)
        self.update_idletasks()

    def fit_tools(self, event=None):
        self.ui.fit_tools(event)

    @property
    def reference(self):
        return self.refs.active.image if self.refs.active else None

    def choose_measure(self):
        if self.task:
            self.status.set("请先完成当前任务。")
            return
        selected=filedialog.askopenfilename(parent=self,title="量尺寸    ·    选择 STEP 模型",
                    filetypes=[("STEP 实体","*.step *.stp *.STEP *.STP"),("全部文件","*")])
        if not selected:
            return
        path=Path(selected).absolute()
        if not path.is_file() or path.suffix.lower() not in (".step",".stp") or path.name.startswith("~$"):
            self.status.set("量尺寸请选 STEP 或 STP 文件。其他格式可先点“打开文件”查看。")
            return
        self.file=path
        self.browser.batch.clear()
        self.browser.remember(path)
        Measurement(self,path,path).start()

    def pair_demo(self):
        self.open_pair(ROOT/"docs/示例/02-沉孔槽板.step",ROOT/"docs/示例/06-侧孔底座.step")

    def choose_pair(self):
        from pair_data import SUPPORTED
        if self.task:
            self.status.set("请先完成当前任务。")
            return
        patterns=" ".join("*"+s for s in sorted(SUPPORTED|{s.upper() for s in SUPPORTED}))
        kinds=[("可对照的图纸或模型",patterns),("全部文件","*")]
        names=filedialog.askopenfilenames(parent=self,title="同窗对照    ·    选两份图，也可以先选第一份",filetypes=kinds)
        if not names:
            return
        if len(names)>2:
            self.status.set("一次只能对照两份图，请重新选择。")
            return
        second=names[1] if len(names)==2 else filedialog.askopenfilename(
            parent=self,title="同窗对照    ·    选择第二份图",initialdir=Path(names[0]).parent,filetypes=kinds)
        if second:
            self.open_pair(Path(names[0]),Path(second))

    def open_pair(self,first,second):
        from pair_data import valid_file
        try:
            base=valid_file(first)
            other=valid_file(second)
        except (OSError,ValueError) as exc:
            self.status.set("无法开始对照。"+str(exc))
            return
        self.file=base
        batch=self.browser.set_batch([base,other])
        self.ui.add_batch(batch or [base])
        if not self.start_pair(other,base):
            self.load(base)

    def receive_files(self,paths):
        if not paths:
            return
        if self.mode=="view":
            logs=[p for p in paths if p.suffix.lower() in (".csv",".tsv")]
            if logs:
                paths=[p for p in paths if p.suffix.lower() not in (".csv",".tsv")]
                self.show_logs(logs[0])
                if len(logs)>1:
                    self.status.set("日志曲线一次读取一份文件，已打开第一份。")
                if not paths:
                    return
            self.browser.batch.clear()
            if len(paths)>1:
                batch=self.browser.set_batch(paths)
                if batch:
                    self.ui.add_batch(batch)
                    self.browser.open(batch[0])
                    return
        if len(paths)==1 or self.mode!="ai" or not self.ai.compose.winfo_ismapped() or self.assembly:
            self.receive_file(paths[0])
            if len(paths)>1:
                self.status.set("已打开第一个文件。要一起参考多张图片，请切到“AI 生成”再拖入。")
            return
        self.add_references(paths)

    def receive_file(self,path):
        if self.mode == "ai" and not self.assembly and self.ai.compose.winfo_ismapped():
            if path.suffix.lower() in DRAWINGS|PICTURES|{SW_DRAWING}:
                self.add_references([path])
                return
        self.load(path)

    def paste(self,event=None):
        if event and event.widget.winfo_class() in ("Entry","TEntry","Text","TCombobox"):
            return
        try:
            path=paste_image(Path(self.reference_dir.name))
            self.receive_file(path)
        except (OSError,ValueError) as exc:
            self.status.set(str(exc))
        return "break"

    def choose(self):
        multiple=self.mode=="view"
        dialog=filedialog.askopenfilenames if multiple else filedialog.askopenfilename
        path=dialog(parent=self,title="选择图片、模型或工程"+("（可多选）" if multiple else ""),filetypes=[
            ("全部文件", "*"), ("工程图纸", "*.pdf *.dxf *.svg *.PDF *.DXF *.SVG"), ("数据日志", "*.csv *.tsv *.CSV *.TSV"), ("图片", " ".join("*"+ext for ext in PICTURES)),
            ("SolidWorks 文件", "*.sldprt *.sldasm *.slddrw *.SLDPRT *.SLDASM *.SLDDRW"),
            ("批注工程","*.ffmark *.FFMARK"), ("钣金工程","*.ffsheet *.FFSHEET"), ("装配工程", "*.ffasm *.FFASM"), ("完整工程", "*.ff3d *.FF3D"), ("生成记录", "design.json"), ("零件工程", "*.fpart"), ("Forma 脚本", "*.forma"),
            ("三维模型", "*.step *.stp *.stl *.glb *.gltf *.obj *.ply *.iges *.FCStd *.brep *.3mf *.3MF *.STEP *.STP *.STL")])
        if path and multiple:
            self.receive_files([Path(name) for name in path])
        elif path:
            self.browser.batch.clear()
            self.load(Path(path))

    def choose_image(self):
        files = filedialog.askopenfilenames(title="添加参考图，可多选", filetypes=[
            ("图片或工程图", " ".join("*"+ext for ext in PICTURES|DRAWINGS|{SW_DRAWING,".SLDDRW"})), ("全部文件", "*")])
        if files:
            self.add_references([Path(name).resolve() for name in files])

    def add_references(self,files):
        if len(files)+len(self.refs.items)>LIMIT:
            self.status.set(f"最多可使用 {LIMIT} 张参考图。可先移除一张。")
            return
        if len(files)>1:
            self.inspect_source(files,"batch")
            return
        path=files[0]
        if path.suffix.lower() in DRAWINGS:
            self.inspect_source(path,"drawing_add")
        elif path.suffix.lower()==SW_DRAWING:
            self.inspect_source(path,"sw_reference")
        else:
            self.set_reference(path,append=True)

    def choose_output(self):
        path = filedialog.askdirectory(title="每次生成将保存到单独的子目录", initialdir=self.output.get())
        if path:
            self.output.set(path)
            self.status.set(f"生成目录    {path}")

    def load(self, path):
        path = Path(path).expanduser().resolve()
        if path.is_dir():
            self.browser.show_folder(path)
            return
        if not path.is_file():
            self.error("找不到文件，请重新选择。")
            return
        try:
            suffix = path.suffix.lower()
            if suffix in (".csv",".tsv"):
                return self.show_logs(path)
            if suffix == ".ffmark":
                self.markup_view(project=path)
                return
            if suffix == ".ffsheet":
                self.start_sheet(path)
                return
            if suffix == ".ffasm":
                self.start_layout(project=path)
                return
            if suffix == ".ff3d":
                self.open_project(path)
            elif path.name == "design.json":
                self.open_design(path.parent)
            elif suffix == ".fpart":
                part = Part.loads(path.read_text())
                if (self.design.modified() or (self.design.part!=self.design.saved and self.design.part!=part)):
                    if not messagebox.askyesno("切换零件","当前零件有未保存的修改，仍要打开其他零件吗？",parent=self):
                        return
                if self.design.commit(part):
                    self.design.saved = part
                    self.edit_sources["part"]=path
                    self.browser.remember(path)
            elif suffix == ".forma":
                if path.name == "model.forma" and (path.parent/"design.json").is_file():
                    if read_record(path.parent).get("mode") == "step":
                        self.open_design(path.parent)
                        return
                script = path.read_text()
                if self.can_replace():
                    self.ai_version += 1
                    self.ai_ready = True
                    self.ai_step = self.ai_part = self.ai_record = self.result = None
                    self.refs.clear()
                    self.set_script(script)
                    self.edit_sources["ai"]=path
                    self.browser.remember(path)
                    self.ai.clear_prompt()
                    self.ai.use_base.set(True)
                    self.show_ai()
                    self.ai.show_code()
                    self.status.set("点“运行脚本”生成三维，或返回 AI 建模输入修改要求。")
            elif path in self.sw_files and suffix == ".png":
                source, info = self.sw_files[path]
                self.show_sw(source,path.parent,info)
            elif suffix in DRAWINGS:
                page = self.drawing[1] if self.drawing and self.drawing[0]==path else 1
                self.inspect_source(path, "drawing", page=page)
            elif suffix in PICTURES:
                self.show_picture(path, "view")
            elif suffix in SW_MODEL or suffix == SW_DRAWING:
                if path.name.startswith("~$"):
                    self.status.set("这是 SolidWorks 的临时锁文件，请打开同名且不带 ~$ 的文件。")
                    return
                from sw_retained import location
                quick=suffix in SW_MODEL and (path.stat().st_size>=2*1024*1024 or
                                               (suffix==".sldasm" and location(path.resolve()).is_file()))
                self.inspect_source(path, "sw_mesh" if quick else "sw", selection="auto")
            elif suffix==".3mf":
                self.inspect_source(path,"3mf")
            elif suffix == ".dwg":
                self.error("DWG 暂不支持，请另存为 PDF 或 DXF 后打开。")
            else:
                self.file = path
                self.show_model(path, "view")
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            self.error(f"无法打开文件\n{exc}")

    def open_view(self):
        if self.file:
            self.load(self.file)
        else:
            self.switch("view", self.empty, [("打开文件", self.choose),("粘贴截图",self.paste),("全屏", self.fullscreen)])
            self.status.set("本机查看    Ctrl + O 打开    Ctrl + Shift + O 选文件夹    Ctrl + K 找功能    F1 帮助")

    def fullscreen(self):
        self.attributes("-fullscreen", not self.attributes("-fullscreen"))

    def escape(self):
        if self.picture.paper.region_child:
            self.picture.paper.cancel_region()
            self.picture.select()
            self.status.set("已取消框选。")
            return
        if self.ruler:
            self.ruler.close()
            return
        if self.picture.select_callback:
            self.picture.select()
            self.status.set("已取消框选。")
            return
        if self.reader:
            self.reader.close()
            return
        if self.pair:
            self.pair.back()
            return
        if self.assembly and self.assembly.picker:
            self.assembly.picker.clear()
            return
        if self.mesh_panel:
            self.mesh_panel.escape()
            return
        if self.comparison:
            self.comparison.back()
            return
        if self.mode == "part" and self.design.placing:
            self.design.select(None)
        elif self.mode == "part" and self.design.sketch.measuring:
            self.show_sketch()
        else:
            self.attributes("-fullscreen", False)

    def browse(self, direction):
        widget=self.focus_get()
        if widget and widget.winfo_class() in ("Text","Entry","TEntry","TCombobox","TSpinbox"):
            return
        if self.linked_view:
            self.turn_page(direction)
        elif self.mode=="view" and (self.surface is self.viewport or self.assembly or self.mesh_panel):
            self.browser.move(direction)
        elif self.mode == "view" and self.surface == self.picture:
            if self.file in self.sw_files:
                from sw_drawing import browse_sheet
                if not browse_sheet(self,direction):
                    self.browser.move(direction)
            elif self.file.suffix.lower() in DRAWINGS and self.drawing and self.drawing[2]>1:
                self.turn_page(direction)
            else:
                self.browser.move(direction)

    def turn_page(self, direction=None, reference=False):
        if reference:
            path, page, total = self.rendered_pages[self.reference]
        else:
            path, page, total = self.drawing
        if direction is None:
            target = simpledialog.askinteger("跳转页面",f"输入页码（1 到 {total}）",initialvalue=page,
                                             minvalue=1,maxvalue=total,parent=self)
        else:
            target = max(1,min(total,page+direction))
        if target and target != page:
            if self.linked_view and not reference:
                self.inspect_source(path,"sheet",self.linked_view,page=target)
            else:
                self.inspect_source(path, "drawing_ai" if reference else "drawing", page=target)

    def prune_sw_meshes(self, current):
        # Only unlink previews made by this Studio instance once the old viewer has stopped.
        for old,(_,data) in tuple(self.sw_files.items()):
            if old==current or data.get("type")!="mesh":
                continue
            if (old.name!="view.glb" or old.parent.parent!=Path(self.reference_dir.name)
                    or not old.parent.name.startswith("SolidWorks-") or old.parent.is_symlink()):
                continue
            try:
                old.unlink(missing_ok=True)
                del self.sw_files[old]
                old.parent.rmdir()
            except OSError:
                pass

    def load_mesh_selection(self,path):
        from mesh_scene import Index
        index=Index(path)
        count=len(index.drawable)
        notes=["仅含所选网格，尺寸为近似值。"]
        if index.partial:
            notes.append(f"{len(index.partial)} 个实例的网格不全。")
        if index.recovered:
            notes.append(f"{len(index.recovered)} 个实例为补显件。")
        info=dict(type="mesh",selection=True,complete=False,count=count,expected=count,missing=0,
                  notices=notes,gaps=len(index.partial),recovered=len(index.recovered))
        self.sw_files[path]=(path,info)
        self.file=path
        self.show_model(path,"view")

    def show_mesh_parts(self,path,source,measuring=False):
        if self.task:
            self.status.set("请等待当前任务完成。")
            return
        try:
            panel=MeshPanel(self,path,source)
        except (ValueError,OSError,TypeError,KeyError,struct.error,IndexError,OverflowError) as exc:
            self.error(f"无法读取装配树。请重新读取原件或使用普通看图模式。\n{exc}")
            return
        panel.start()
        if measuring:
            panel.measure()

    def show_sw(self, source, folder, info, reference=False):
        if info["type"]=="mesh":
            path=folder/"view.glb"
            self.sw_files[path]=source,info
            self.file=path
            self.show_model(path,"view")
            self.prune_sw_meshes(path)
            return
        if info["type"]=="step":
            path = folder/"model.step"
            self.sw_files[path] = source,info
            self.file = path
            self.show_model(path,"view")
            return
        if not reference and source.suffix.lower()==SW_DRAWING:
            from sw_drawing import show_drawing
            return show_drawing(self,source,folder,info)
        path = folder/"preview.png"
        self.sw_files[path] = source,info
        if reference:
            self.set_reference(path,append=True)
            return
        self.picture.open(path)
        self.file = path
        quick=info.get("quick")
        load_3d=[("快速三维",lambda:self.inspect_source(source,"sw_mesh")),
                 ("转为实体",lambda:self.inspect_source(source,"sw"))] if source.suffix.lower() in SW_MODEL else []
        self.switch("view", self.picture, self.browser.actions(source)+[
            ("适合窗口",self.picture.fit),("放大",lambda:self.picture.zoom(1.25)),
            ("缩小",lambda:self.picture.zoom(.8)),("全屏",self.fullscreen)]+load_3d+[
            ("AI 读图",lambda:self.ask_drawing(images=[path])),
            ("框选读图",self.select_area),("图上测距",lambda:self.start_ruler(path)),("用预览图建模",lambda:self.show_ai(path)),("重新导入",lambda:self.load(source))])
        note = " ".join(info["notices"])
        if quick:
            self.status.set(f"{source.name}    没有读到可用的三维显示数据。当前为缩略图，可尝试“转为实体”。")
            return
        self.status.set(f"{source.name}    {note}    仅显示内嵌图片。三维测量请打开 STEP，清晰图纸请另存 PDF。")

    def retain_view(self,source,path,info):
        from sw_retained import location
        if self.task:
            return
        replace=location(source.resolve()).exists()
        detail="将替换这份装配的上次留存视图。" if replace else "可在引用文件丢失后单独查看。"
        if messagebox.askyesno("留存三维",f"把当前三维网格和装配树保存到本机？{detail}\n"
                    "不会包含原零件、精确实体或已有网格中缺少的内容。",parent=self):
            self.inspect_source(path,"retain",display_path=source,selection=info)

    def sw_copy(self, path):
        source,info = self.sw_files[path]
        if not info["complete"] or info["type"] != "step":
            self.status.set("当前仅能预览，请补齐装配文件或在 SolidWorks 中另存 STEP。")
            return
        name = filedialog.asksaveasfilename(title="另存转换后的三维实体", initialfile=source.stem+".step",
                                           defaultextension=".step",filetypes=[("STEP 实体","*.step *.stp")])
        if name:
            target = Path(name)
            if target.suffix.lower() not in (".step",".stp"):
                self.error("请选择 STEP 或 STP 扩展名，以免覆盖原件。")
                return
            try:
                save_data(target,(".step",".stp"),source=path)
                self.status.set(f"已另存 STEP    {target}")
            except (OSError,ValueError) as exc:
                self.error(f"保存失败\n{exc}")

    def find_drawing(self):
        if self.surface is not self.picture or self.task or self.reader:
            return
        actions=dict(self.ui.commands)
        if "查图中文字" in actions:
            actions["查图中文字"]()
        elif "图层" in actions:
            actions["图层"]()
        elif "查找文字" in actions:
            if self.finder:
                self.finder.lift()
                self.finder.entry.focus_set()
                self.finder.entry.selection_range(0,"end")
            else:
                from paper_tools import PaperFind
                self.finder=PaperFind(self)
        return "break"

    def manage_layers(self,path,info):
        if self.task:
            self.status.set("请先完成当前操作。")
            return
        if self.reader:
            self.reader.close()
        if self.ruler:
            self.ruler.close()
        from paper_tools import Layers
        self.layers=Layers(self,path,info)
        return self.layers

    def show_drawing(self, path, preview, info, reference, linked=None, append=False):
        page,total = info["page"],info["pages"]
        self.rendered_pages[preview] = (path,page,total)
        if reference:
            self.set_reference(preview,append=append)
            return
        self.picture.open(preview)
        if info["type"]=="PDF":
            self.picture.paper.open(path,page)
        self.drawing = path, page, total
        self.drawing_info=info
        if not linked:
            self.file = path
        actions = [("适合窗口",self.picture.fit),("放大",lambda:self.picture.zoom(1.25)),
                   ("缩小",lambda:self.picture.zoom(.8)),("全屏",self.fullscreen)]
        if info["type"]=="PDF":
            actions.extend([("查找文字",self.find_drawing),("资料问答",self.ask_manual)])
        if info["type"]=="DXF" and info.get("layers") and not linked:
            from paper_tools import export_visible
            actions.append(("图层",lambda:self.manage_layers(path,info)))
            actions.append(("保存当前图层图片",lambda:export_visible(self,preview)))
        if total>1:
            actions.extend([("上一页",lambda:self.turn_page(-1)),(f"{page} / {total}",self.turn_page),
                            ("下一页",lambda:self.turn_page(1))])
        actions.append(("AI 读图",lambda:self.ask_drawing(images=[preview],page=page)))
        actions.append(("框选读图",self.select_area))
        actions.append(("图上测距",lambda:self.start_ruler(preview,info)))
        if linked:
            mode = self.mode
            actions.insert(0, ("返回三维", lambda:self.show_model(linked,mode)))
            actions.append(("另存图纸", lambda:self.save_sheet(path)))
            self.switch(mode,self.picture,actions)
            self.linked_view = linked
        else:
            actions[:0]=self.browser.actions(path)
            actions.append(("用此页建模",lambda:self.show_ai(preview)))
            if path.name in ("dimensions.pdf","blueprint.svg","outline.dxf") and (path.parent/"design.json").is_file():
                actions.insert(0,("打开对应模型",lambda:self.open_design(path.parent)))
            self.switch("view",self.picture,actions)
        detail = f"{info['title']}   {info['entities']} 个图元   {info['units']}" if "title" in info else info["type"]
        if info["type"]=="DXF" and info.get("layers"):
            detail=f"{info['title']}    显示 {info['shown']} / {info['entities']} 个图元    {info['units']}    Ctrl + F 图层"
        if info["type"]=="PDF":
            detail="PDF    Ctrl + F 查找本页或全文"
        self.status.set(f"{path.name}    {detail}    第 {page} / {total} 页    滚轮缩放    拖动平移    双击复位")

    def save_sheet(self, source):
        name = filedialog.asksaveasfilename(title="另存图纸", initialfile=source.name, defaultextension=source.suffix)
        if not name:
            return
        try:
            if Path(name).suffix.lower()!=source.suffix.lower():
                raise ValueError("请保留文件扩展名 "+source.suffix)
            save_data(name,(source.suffix.lower(),),source=source)
            self.status.set(f"已另存图纸    {name}")
        except (OSError, ValueError) as exc:
            self.error(f"未能另存图纸\n{exc}")

    def show_picture(self, path, mode, opened=False):
        if not opened:
            self.picture.open(path)
        actions = [("适合窗口", self.picture.fit), ("放大", lambda: self.picture.zoom(1.25)),
                   ("缩小", lambda: self.picture.zoom(.8)), ("全屏", self.fullscreen)]
        actions.append(("AI 读图",lambda:self.ask_drawing(images=self.refs.images if mode=="ai" else [path])))
        actions.append(("框选读图",self.select_area))
        actions.append(("图上测距",lambda:self.start_ruler(path)))
        if mode == "view":
            self.file=path
            actions[:0]=self.browser.actions(path)
            actions += [("用此图建模", lambda: self.show_ai(path)), ("独立 F3D", lambda: self.external(path))]
        elif mode == "ai" and self.result and path == self.reference:
            actions += [("三维模型", lambda: self.show_model(self.result/"model.glb", "ai"))]
        if mode=="ai" and len(self.refs.items)>1:
            pos = self.refs.position
            actions[0:0] = [("上一张",lambda:self.change_reference(-1)),
                            (f"图 {pos+1} / {len(self.refs.items)}",self.reference_list),
                            ("下一张",lambda:self.change_reference(1))]
        if mode=="ai" and path in self.rendered_pages:
            source, page, total = self.rendered_pages[path]
            if total>1:
                actions.extend([("上一页",lambda:self.turn_page(-1,True)),
                                (f"{page} / {total}",lambda:self.turn_page(None,True)),
                                ("下一页",lambda:self.turn_page(1,True)),
                                ("再选一页",self.add_page)])
        self.switch(mode, self.picture, actions)
        if mode=="ai" and len(self.refs.items)>1:
            self.status.set(f"参考图 {self.refs.position+1} / {len(self.refs.items)}    {self.refs.active.label}    生成时发送列表中的全部参考图。")
            return
        if mode=="ai" and path in self.rendered_pages:
            self.status.set(f"{source.name}    第 {page} / {total} 页    生成时只发送当前页图像。")
            return
        if mode=="ai" and path in self.sw_files:
            self.status.set("参考图为 SolidWorks 内嵌图片，尺寸需自行补充。生成时只发送预览图片。")
            return
        w, h = self.picture.source.size
        self.status.set(f"{path.name}    {w} × {h}    滚轮缩放    拖动平移    双击复位")

    def history(self, redo):
        if self.measurement or self.ruler:
            return (self.measurement or self.ruler).change("redo" if redo else "undo")
        if self.mesh_panel and self.mesh_panel.measuring and not self.reader:
            return self.mesh_panel.dims.change("redo" if redo else "undo")
        if self.mesh_panel and not redo and not self.reader and self.focus_get() not in (self.mesh_panel.entry,self.mesh_panel.filter):
            self.mesh_panel.undo()
        if self.mode == "part":
            if redo:
                self.design.redo()
            else:
                self.design.undo()

    def show_sketch(self):
        self.design.sketch.measure(False)
        if self.design.placing:
            self.design.sketch.configure(cursor="crosshair")
        self.switch("part", self.design.sketch, [
            ("新建草图", self.design.new), ("AI 修改", self.ask_part_ai), ("镜像孔槽", self.design.mirror),
            ("重建三维",self.design.rebuild),("草图约束",self.design.relations),("尺寸配置",self.design.sizes),("移动复制",self.design.move_dialog),("阵列",self.design.pattern),
            ("撤销",self.design.undo),("重做",self.design.redo),
            ("两点测距", self.design.measure),
            ("导出 STEP", lambda: self.export(".step")), ("导出 STL", lambda: self.export(".stl")),
            ("尺寸图 PDF",lambda:self.export(".pdf")),("轮廓 DXF",lambda:self.export(".dxf")),
            ("工程图", lambda: self.export(".svg"))])
        self.design.sketch.draw()
        self.status.set("点尺寸修改    Ctrl 多选    拖框选择    Ctrl + B 重建三维    Ctrl + S 保存")

    def choose_compare(self,display,current):
        path=filedialog.askopenfilename(parent=self,title="选择旧版 STEP，当前打开的模型作为新版",
                                        initialdir=str(current.parent),filetypes=[("STEP 单件","*.step *.stp *.STEP *.STP")])
        if path:
            self.inspect_source(current,"compare",display_path=display,selection=Path(path))

    def compare_prior(self,display,current):
        previous=self.prior_folder()
        source=previous/"model.step" if previous else None
        if not source or not source.is_file():
            if self.ai_record and "source.step" in self.ai_record.get("outputs",[]):
                source=current.parent/"source.step"
        if not source or not source.is_file() or source.is_symlink():
            self.choose_compare(display,current)
            return
        self.inspect_source(current,"compare",display_path=display,selection=source)

    def show_model(self, path, mode):
        keys = [("正视", "1"), ("右视", "3"), ("俯视", "7"), ("轴测", "9"), ("正交", "5"),
                ("边线", "e"), ("层级", "h"), ("剖切", "c"), ("−", "bracketleft"), ("+", "bracketright"), ("复位", "Return")]
        actions = [(label, lambda k=key: self.viewport.key(k)) for label, key in keys]
        if mode == "part":
            actions.insert(0, ("草图", self.show_sketch))
            actions.insert(1, ("AI 修改", self.ask_part_ai))
        imported = self.sw_files.get(path)
        if imported and not imported[1]["complete"]:
            source,info = imported
            if info["type"]=="mesh":
                if info.get("selection"):
                    actions=[("部件",lambda:self.show_mesh_parts(path,source)),
                             ("近似测距",lambda:self.show_mesh_parts(path,source,True)),
                             ("高清图册",lambda:self.inspect_source(path,"album",path)),
                             ("另存 GLB",self.export),*actions,("全屏",self.fullscreen),
                             ("问当前视图",lambda:self.read_view(path))]
                    self.switch("view",self.viewport,actions)
                    self.title(f"{path.stem}   ·   三维网格   ·   Forma + F3D")
                    self.status.set(f"单独查看 {info['count']} 个部件    "+"   ".join(info["notices"]))
                    self.viewport.open(path,assembly=info["count"]>1)
                    return
                hidden=info.get("hiddenCount",0)
                all_parts=info.get("hiddenShown",False)
                label="三维看图"
                retained=info.get("retained")
                config=info.get("configuration") if info.get("alternate") else None
                def reload_mesh(show,refresh=False):
                    self.inspect_source(source,"sw_mesh",selection={"configuration":config,"saved":not show,
                                        "refresh":refresh,"original":not bool(retained) or refresh,"retained":bool(retained) and not refresh})
                totals=f"{info['count']} / {info['expected']} 个实例"
                if hidden:
                    label="含隐藏件" if all_parts else "原图显示"
                    if all_parts:
                        visible=info['expected']-hidden
                        shown=hidden-info["hiddenMissing"]
                        totals=f"原图 {info['count']-shown}/{visible}    隐藏件 {shown}/{hidden}"
                    else:
                        totals=f"原图 {info['count']}/{info['expected']}    已隐藏 {hidden} 个"
                    actions.insert(0,("按原图显示" if all_parts else "显示隐藏件",
                        lambda:reload_mesh(not all_parts)))
                actions.insert(int(bool(hidden)),("高清图册",lambda:self.inspect_source(path,"album",path)))
                actions.insert(0,("近似测距",lambda:self.show_mesh_parts(path,source,True)))
                if source.suffix.lower()==".sldasm":
                    from sw_inspector import inspect_document
                    actions.insert(0,("部件",lambda:self.show_mesh_parts(path,source)))
                    actions.insert(1,("装配明细",lambda:inspect_document(self,source,"bom")))
                actions=self.browser.actions(source)+actions+[
                    ("全屏",self.fullscreen),("问当前视图",lambda:self.read_view(path)),
                    ("独立 F3D",lambda:self.external(path)),
                    ("重新读取",lambda:reload_mesh(all_parts,True))]
                if info.get("deferred"):
                    actions.insert(0,("补查引用",lambda:reload_mesh(all_parts,True)))
                if source.suffix.lower()==".sldasm" and not config:
                    if retained:
                        label="留存三维 "+retained
                        totals=("历史三维 " if info.get("stale") else "留存三维 ")+retained+"    "+totals
                        actions.insert(0,("看原文件",lambda:reload_mesh(all_parts,True)))
                    else:
                        if info.get("sourceStamp") and (all_parts or not hidden):
                            actions.append(("留存三维",lambda:self.retain_view(source,path,info)))
                if config:
                    label=f"配置 {config}    ·    {label}"
                    actions.insert(0,("保存时的配置",lambda:self.inspect_source(source,"sw_mesh",selection="all")))
                else:
                    actions.append(("转为实体",lambda:self.inspect_source(source,"sw")))
                self.switch("view",self.viewport,actions)
                self.title(f"{source.name}   ·   {label}   ·   Forma + F3D")
                self.status.set(f"{totals}    左键旋转    滚轮缩放    "+"   ".join(info["notices"]))
                self.viewport.open(path,assembly=source.suffix.lower()==".sldasm")
                return
            actions.insert(0, ("重新导入", lambda:self.load(source)))
            if source.suffix.lower() in SW_MODEL:
                actions.insert(0, ("快速三维",lambda:self.inspect_source(source,"sw_mesh")))
            actions[:0]=self.browser.actions(source)
            self.switch("view", self.viewport, actions)
            self.status.set("仅供预览    "+" ".join(info["notices"]))
            self.viewport.open(path)
            return
        record=None
        if path.name in ("model.glb","model.step") and (path.parent/"design.json").is_file():
            try:
                record=read_record(path.parent)
            except (OSError,ValueError):
                pass
        if mode == "view" and path.suffix.lower() in (".step", ".stp"):
            actions[0:0] = [("检查模型", lambda: self.inspect_source(path, "inspect")),
                            ("提取草图", lambda: self.inspect_source(path, "recover")),
                            ("AI 修改", lambda: self.inspect_source(path, "edit")),
                            ("添加特征", lambda:self.inspect_source(path, "feature"))]
        elif mode == "view" and record:
            actions.insert(0, ("AI 修改", lambda: self.open_design(path.parent)))
        if mode == "view":
            actions.insert(0 if path.suffix.lower() not in (".step", ".stp") else 4,
                           ("AI 参考建模", lambda: self.inspect_source(path, "reference")))
        step = path if path.suffix.lower() in (".step",".stp") else path.with_suffix(".step")
        linked = bool(record and path.name=="model.glb" and "model.step" in record["outputs"] and step.is_file())
        read_source = step if step==path or linked else path
        actions.insert(0, ("问当前视图",lambda:self.read_view(read_source)))
        actions.insert(0, ("AI 读图",lambda:self.ask_drawing(model=read_source)))
        if (step==path or linked) and not (imported and imported[1]["bodies"]!=1):
            history=mode=="ai" and self.result and self.ai_record and self.ai_record["metrics"]["bodies"]==1 and (
                self.ai_record.get("parent") or "source.step" in self.ai_record["outputs"])
            if history:
                actions.insert(1,("对比上一版",lambda:self.compare_prior(path,step)))
            elif mode!="ai" or not self.ai_record or self.ai_record["metrics"]["bodies"]==1:
                actions.insert(1,("版本对比",lambda:self.choose_compare(path,step)))
        has_step=step==path or linked
        if has_step:
            if ((not imported or (imported[1]["bodies"]==1 and imported[1].get("complete"))) and
                    (not record or record["metrics"]["bodies"]==1)):
                actions.insert(0, ("静力分析",lambda:self.start_static(step)))
            actions.insert(0, ("剖面图",lambda:self.inspect_source(step,"section",path)))
            actions.insert(0, ("质量属性",lambda:self.inspect_source(step,"properties",path)))
            actions.insert(0, ("测量",lambda:Measurement(self,path,step).start()))
        if linked and mode=="ai" and self.ai_record:
            linked = self.ai_record["metrics"]["bodies"]>1
        if step == path or (linked and mode!="part"):
            actions.insert(0, ("部件", lambda: self.inspect_source(step, "assembly", path)))
        if mode=="ai" and self.ai_step:
            actions.insert(0, ("添加特征",self.add_step_feature))
        if mode=="ai" and self.result and self.ai_record:
            actions.insert(0, ("核对结果", self.review_design))
        if mode == "ai" and self.reference:
            actions.insert(0, ("原图" if len(self.refs.items)==1 else f"原图 {len(self.refs.items)} 张",
                               lambda:self.show_ai(self.reference)))
        pdf=path.with_name("dimensions.pdf")
        svg=path.with_name("blueprint.svg")
        if record and "dimensions.pdf" in record["outputs"] and pdf.is_file():
            label="三视图" if record["mode"]=="step" else "尺寸图"
            actions.insert(1, (label,lambda:self.inspect_source(pdf,"sheet",path)))
        elif (has_step and (not imported or imported[1]["bodies"]==1) and
              (not record or record["metrics"]["bodies"]==1)):
            actions.insert(1, ("三视图",lambda:self.inspect_source(step,"project",path)))
        if record and "dimensions.pdf" not in record["outputs"] and "blueprint.svg" in record["outputs"] and svg.is_file():
            actions.insert(1, ("工程图",lambda:self.inspect_source(svg,"sheet",path)))
        if mode != "view":
            if mode != "ai" or self.result:
                actions.append(("四视图", lambda: self.quad(path, mode)))
            if not imported and path.parent!=Path(self.reference_dir.name):
                actions.append(("目录", lambda: subprocess.Popen(["xdg-open", str(path.parent)])))
        if imported:
            source,info = imported
            if info["bodies"] > 1:
                actions = [(name,fn) for name,fn in actions if name not in ("提取草图","添加特征","AI 修改")]
            actions.insert(0, ("另存 STEP", lambda:self.sw_copy(path)))
            if source.suffix.lower()==".sldasm":
                actions.insert(0, ("快速三维",lambda:self.inspect_source(source,"sw_mesh")))
            actions.append(("重新导入", lambda:self.load(source)))
        view=path
        if path.suffix.lower()==".3mf" and self.mesh_preview and self.mesh_preview[0]==path:
            view=self.mesh_preview[1]
        if has_step and (not imported or (imported[1].get("complete") and imported[1]["type"]=="step")):
            actions.append(("加入装配",lambda:self.start_layout(source=step)))
        if mode=="view" and convert_model.formats(path):
            actions.append(("转换格式",lambda:self.convert_files(path)))
        actions.append(("独立 F3D", lambda: self.external(view)))
        if mode=="view":
            # Keep the viewing controls together when the toolbar wraps.
            editing={"提取草图","添加特征","AI 修改","AI 参考建模","检查模型","重新导入","另存 STEP","独立 F3D"}
            actions.sort(key=lambda action:action[0] in editing)
            actions[:0]=self.browser.actions(imported[0] if imported else path)
        self.switch(mode, self.viewport, actions)
        if imported:
            size = " × ".join(f"{v:g}" for v in info["size"])
            hint = " ".join(info["notices"]) or ("点“部件”选择单件" if info["bodies"]>1 else "可测量、添加特征或 AI 修改")
            self.status.set(f"{source.name}    本机转 STEP    {info['bodies']} 个实体    {size} mm    {hint}")
        else:
            self.status.set(f"{path.name}    左键旋转    滚轮缩放    剖切切换轴向，− / + 移动剖面    “问当前视图”可另存图片")
        self.viewport.open(view)

    def quad(self, path, mode):
        try:
            self.picture.open(path.with_name("forma.png"))
        except OSError as error:
            self.error(f"四视图读取失败\n{error}")
            return
        self.switch(mode, self.picture, [("返回三维", lambda: self.show_model(path, mode)),
                                         ("适合窗口", self.picture.fit),("框选读图",self.select_area),
                                         ("图上测距",lambda:self.start_ruler(path.with_name("forma.png")))])
        self.status.set("正视、右视、俯视和轴测    滚轮缩放    拖动平移")

    def viewer_error(self, message):
        self.status.set(message)

    def external(self, path):
        from tkinter.simpledialog import askstring
        options = askstring("独立 F3D", "附加参数可留空，点击确定打开", initialvalue=self.options.get(), parent=self)
        if options is None:
            return
        try:
            subprocess.Popen(["f3d-clip", *shlex.split(options), str(path)])
            self.options.set(options)
        except (OSError, ValueError) as exc:
            self.error(str(exc))

    def can_replace(self):
        return not self.editor.edit_modified() or messagebox.askyesno(
            "替换脚本", "编辑器里有尚未保存的修改，确定替换吗？", parent=self)

    def set_script(self, script):
        self.edit_sources.pop("ai",None)
        self.targets = []
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", script)
        self.editor.edit_reset()
        self.editor.edit_modified(False)

    def new_ai(self):
        if not self.can_replace():
            return
        self.edit_sources.pop("ai",None)
        self.ai_version += 1
        self.ai_step = self.ai_part = self.ai_record = self.result = None
        self.refs.clear()
        self.ai_ready = False
        self.set_script(SAMPLE)
        self.ai.clear_prompt()
        self.ai.use_base.set(False)
        self.show_ai()
        return True

    def show_ai(self, reference=None):
        if reference is not None:
            if not self.set_reference(reference, new=reference != self.reference):
                return
        elif self.result:
            self.show_model(self.result/"model.glb", "ai")
        elif self.reference:
            self.set_reference(self.reference)
        elif self.ai_step:
            self.show_model(self.ai_step, "ai")
            self.status.set("可用中文说明方向、位置和尺寸。AI 获取几何摘要，原件留在本机。")
        elif self.ai_part:
            self.ai_sketch.panel.part = self.ai_part
            self.switch("ai", self.ai_sketch, [("返回零件设计", self.edit_part),
                                               ("选择参考图", self.choose_image)])
            self.ai_sketch.draw()
            self.status.set("描述需要的修改，生成后原零件仍可从“零件设计”打开。")
        else:
            self.switch("ai", self.ai_empty, [("打开工程或脚本", self.choose), ("粘贴截图",self.paste),
                                               ("历史记录", self.design_history)])
            self.status.set("输入中文要求，按 Ctrl + Enter 生成。只会在生成时发送描述和选中的参考内容。")
        self.ai.show_compose()

    def set_reference(self,path,new=False,append=False):
        ref = Reference(path,*self.rendered_pages[path]) if path in self.rendered_pages else Reference(path,self.sw_files.get(path,(path,))[0])
        return self.show_references([ref],new,append)

    def show_references(self,items,new=False,append=True):
        if new and not self.can_replace():
            return False
        before = (self.refs.items, self.refs.position)
        try:
            self.refs.update(items,reset=new,append=append)
            self.picture.open(self.reference)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            self.refs.items,self.refs.position = before
            self.error(f"未能添加参考图\n{exc}")
            return False
        if new:
            self.ai_step = self.ai_part = self.ai_record = self.result = None
            self.ai_ready = False
            self.set_script(SAMPLE)
            self.ai.clear_prompt()
            self.ai.use_base.set(False)
        if self.refs.items != before[0]:
            self.ai_version += 1
        self.show_picture(self.reference, "ai", opened=True)
        self.ai.show_compose()
        return True

    def change_reference(self,offset):
        if not self.refs.items:
            return
        i=(self.refs.position+offset)%len(self.refs.items)
        try:
            self.picture.open(self.refs.items[i].image)
        except (OSError,ValueError,Image.DecompressionBombError):
            self.status.set("这张图已移动或无法打开，请在列表中移除。")
            return
        self.refs.position=i
        self.show_picture(self.reference,"ai",opened=True)
        self.ai.refresh()

    def reference_list(self):
        from references_dialog import show_list
        show_list(self)

    def add_page(self):
        ref=self.refs.active
        if not ref or ref.total<=1:
            return
        page=simpledialog.askinteger("再选一页","保留当前页，再添加一页作为参考",minvalue=1,maxvalue=ref.total,
                                   initialvalue=ref.page%ref.total+1,parent=self)
        if page:
            self.inspect_source(ref.source,"drawing_add",page=page)

    def remove_reference(self):
        self.refs.remove()
        self.ai_version += 1
        if self.refs.items:
            self.change_reference(0)
        else:
            self.show_ai()

    def ask_part_ai(self):
        if not self.design.apply() or not self.can_replace():
            return
        self.compose_part_ai()

    def compose_part_ai(self):
        self.ai_version += 1
        self.result = self.ai_record = self.ai_step = None
        self.refs.clear()
        self.ai_part = self.design.part
        self.ai_ready = True
        self.set_script(self.ai_part.script())
        self.ai.clear_prompt()
        self.ai.use_base.set(True)
        self.show_ai()

    def edit_part(self):
        if not self.ai_part or self.editor.edit_modified():
            self.status.set("当前脚本已经变化，请运行脚本查看结果。")
            return
        if (self.design.modified() or (self.design.part != self.design.saved and
                                      self.design.part != self.ai_part)):
            if not messagebox.askyesno("切换零件", "零件设计中有尚未保存的修改，确定切换到 AI 零件吗？", parent=self):
                return
        if self.design.commit(self.ai_part) and self.result:
            self.design.saved = self.ai_part

    def focus_parts(self, folder, names):
        if self.result == folder and self.editor.edit_modified():
            self.status.set("请先运行或保存改过的脚本，再选中部件。")
            return
        if self.result != folder:
            if not self.open_design(folder):
                return
        else:
            self.show_model(folder/"model.glb","ai")
        self.ai_version += 1
        self.targets = list(names)
        self.ai.use_base.set(True)
        self.ai.show_compose()
        self.status.set("仅修改 " + "、".join(part_label(n) for n in names) + "    生成后会核对其他部件的网格和颜色")

    def clear_targets(self):
        self.targets = []
        self.ai_version += 1
        self.ai.refresh()
        self.status.set("已解除部件选择，可修改整个模型。")

    def inspect_source(self, path, action, display_path=None, page=1, selection=None):
        if self.reader:
            self.reader.close()
        if self.assembly and action=="assembly":
            self.assembly.close()
            return
        if self.task:
            self.status.set("正在处理另一个任务，请先等待完成或取消。")
            return
        scratch = tempfile.TemporaryDirectory(prefix="forma-step-check-")
        log = tempfile.TemporaryFile()
        work = Path(scratch.name)
        command = ([sys.executable, BIN/"step_design.py", path] if action == "recover"
                   else [BIN/"step-tool", "inspect", path])
        is_reference = action == "reference"
        is_drawing = action in ("drawing", "drawing_ai","sheet","drawing_add","project","album")
        if action=="compare":
            compared=Path(self.reference_dir.name)/f"版本对比-{time.monotonic_ns()}"
            command=[sys.executable,BIN/"comparison.py",selection,path,compared]
        if action=="batch":
            (work/"refs.json").write_text(json.dumps(list(map(str,path))))
            command = [DRAW_PYTHON, BIN/"references.py",work/"refs.json",self.reference_dir.name]
        if is_drawing:
            preview = Path(self.reference_dir.name)/f"图纸-{time.monotonic_ns()}-{page}.png"
            if action=="album":
                source,meta=self.sw_files[path]
                sheet=Path(self.reference_dir.name)/f"{source.stem[:60]}-高清图册-{time.monotonic_ns()}.pdf"
                colors=work/"summary.json"
                colors.write_text(json.dumps(dict(meta,label=source.stem),ensure_ascii=False))
                command=[DRAW_PYTHON,BIN/"view_album.py",path,sheet,preview,colors]
            elif action=="project":
                sheet=Path(self.reference_dir.name)/f"三视图-{time.monotonic_ns()}.pdf"
                command=[DRAW_PYTHON,BIN/"drawing.py","sheet",path,sheet,preview]
            else:
                command = [DRAW_PYTHON, BIN/"drawing.py", "preview", path, preview, str(page)]
                if action=="drawing" and isinstance(selection,list) and path.suffix.lower()==".dxf":
                    (work/"layers.json").write_text(json.dumps(selection,ensure_ascii=False))
                    command.append(work/"layers.json")
        is_sw = action in ("sw","sw_reference","sw_preview","sw_mesh")
        fallback = action=="sw" and selection=="auto" and path.suffix.lower() in SW_MODEL
        if action=="retain":
            metadata=work/"meta.json"
            metadata.write_text(json.dumps(selection,ensure_ascii=False),encoding="utf-8")
            command=[DRAW_PYTHON,"-I",BIN/"sw_retained.py",display_path.resolve(),path,metadata]
        if is_sw:
            imported = Path(self.reference_dir.name)/f"SolidWorks-{time.monotonic_ns()}"
            command = [DRAW_PYTHON, BIN/"sw_import.py",path,imported,
                       "preview" if action in ("sw_reference","sw_preview") else "open" if fallback else "auto"]
            if action=="sw_mesh":
                command = [DRAW_PYTHON,"-I",BIN/"sw_mesh.py",path,imported]
                if selection in ("auto","fallback"):
                    command.append("--fast")
                if isinstance(selection,dict) and selection.get("refresh"):
                    command.append("--refresh")
                if isinstance(selection,dict) and selection.get("original"):
                    command.append("--original")
                if isinstance(selection,dict) and selection.get("retained"):
                    command.append("--retained")
                if selection=="saved" or (isinstance(selection,dict) and selection.get("saved")):
                    command.append("--saved")
                if isinstance(selection,dict) and selection.get("configuration"):
                    command.append("--configuration="+selection["configuration"])
        if action=="3mf":
            mesh=Path(self.reference_dir.name)/f"打印预览-{time.monotonic_ns()}.stl"
            command=[DRAW_PYTHON,BIN/"three_mf.py",path,mesh]
        if is_reference:
            preview = Path(self.reference_dir.name)/("模型四视图" + datetime.now().strftime("-%H%M%S-%f.png"))
            command = [sys.executable, BIN/"model-views.py", path, preview]
        try:
            env = os.environ.copy()
            env.pop("OPENAI_API_KEY", None)
            env.pop("FORMA_AI_COMMAND", None)
            with (work/"progress.log").open("wb") as progress:
                process = subprocess.Popen(command, stdout=log, stderr=progress, env=env,
                                           cwd=ROOT, start_new_session=True)
        except OSError as exc:
            scratch.cleanup()
            log.close()
            self.error(f"无法启动文件处理工具，请检查安装。\n{exc}")
            return
        self.task = process, log, scratch
        self.cancel.pack(side="right", padx=10)
        start = time.monotonic()
        label = "正在提取并核对草图" if action == "recover" else "正在本机检查 STEP 实体"
        if is_reference:
            label = "正在渲染四个角度的参考图"
        if is_drawing:
            label = "正在从实体生成三视图和隐藏线" if action=="project" else f"正在本机打开图纸第 {page} 页"
        if is_sw:
            label = "正在本机读取 SolidWorks 文件并检查实体"
        if action=="3mf":
            label="正在本机展开 3MF 打印网格"
        if action=="sw_mesh":
            label="正在读取 SolidWorks 三维显示数据"
        if action=="retain":
            label="正在本机留存可旋转的三维副本"
        if action=="album":
            label="正在本机生成高清图册"
        if action=="compare":
            label = "正在本机比较两个 STEP 实体的新增与切除区域"
        if action=="batch":
            label = "正在本机准备参考图"
        view = self.page_serial
        initial = self.file
        version = self.ai_version

        def poll():
            elapsed = int(time.monotonic() - start)
            if process.poll() is None:
                if elapsed > (310 if action=="album" else 215 if is_sw else 175 if is_reference else 100):
                    self.cancel_job()
                    self.error("处理超时，仍可用 F3D 浏览。")
                    return
                current = label
                if is_reference or action in ("sw_mesh","album"):
                    lines = (work/"progress.log").read_text(errors="replace").splitlines()
                    if lines:
                        current = lines[-1]
                self.status.set(f"{current}   ·   {elapsed} 秒")
                self.timer = self.after(200, poll)
                return
            log.seek(0)
            output = log.read().decode(errors="replace")
            reason = (work/"progress.log").read_text(errors="replace").strip()
            self.finish_job()
            if self.file != initial or self.page_serial != view or version != self.ai_version:
                return
            if process.returncode:
                if action=="sw" and path.suffix.lower()==SW_DRAWING:
                    from sw_drawing import missing_drawing
                    return missing_drawing(self,path,reason[-250:])
                if fallback:
                    return self.inspect_source(path,"sw_mesh",selection="fallback")
                if action=="sw_mesh":
                    if isinstance(selection,dict) and selection.get("retained"):
                        self.status.set("留存视图无法打开，请检查本机存储或重新留存。")
                        return
                    if selection=="auto" and path.suffix.lower()==".sldprt":
                        return self.inspect_source(path,"sw",selection="retry")
                    if isinstance(selection,dict) and selection.get("configuration"):
                        self.status.set("所选配置没有可核对的三维数据，已保留原视图。请检查引用和配置更新状态。")
                        return
                    if (self.file in self.sw_files and self.sw_files[self.file][0]==path
                            and self.sw_files[self.file][1]["type"] in ("mesh","step")):
                        self.status.set("未能切换显示，已保留当前三维视图。")
                        return
                    self.inspect_source(path,"sw_preview",selection=selection)
                    return
                if action=="sw_preview" and selection!="fallback":
                    self.inspect_source(path,"sw",selection="retry")
                    return
                self.error(reason[-350:] or ("未能读取三维数据和内嵌图片。" if is_sw else
                           "无法渲染图纸。" if is_drawing else "无法检查此 STEP 文件。"))
                return
            try:
                if action=="3mf":
                    data=json.loads(output)
                    self.mesh_preview=path,mesh
                    self.file=path
                    self.show_model(path,"view")
                    size=" × ".join(f"{x:g}" for x in data["size"])
                    self.status.set(f"{path.name}    3MF 网格    {size} mm    {data['parts']} 个实例    "
                                    f"{data['count']} 个三角面    只显示几何，不含耗材和颜色")
                    return
                if action=="compare":
                    Comparison(self,display_path or path,selection,path,compared,json.loads(output)).start()
                    return
                if action=="batch":
                    refs=[Reference(Path(pic),Path(src),p,n) for pic,src,p,n in json.loads(output)]
                    for ref in refs:
                        if ref.page:
                            self.rendered_pages[ref.image]=(ref.source,ref.page,ref.total)
                    self.show_references(refs)
                    return
                if action=="retain":
                    size=json.loads(output)["size"]
                    self.show_model(path,"view")
                    self.status.set(f"已留存三维视图，约 {size/1024/1024:.1f} MiB。原文件未改。")
                    return
                if is_sw:
                    info=json.loads(output)
                    if (action=="sw" and not info["complete"] and self.file in self.sw_files
                            and self.sw_files[self.file][0]==path and self.sw_files[self.file][1]["type"]=="mesh"):
                        self.status.set("实体转换未完成，已保留可以旋转的三维预览。")
                        return
                    if fallback and info["type"]=="picture":
                        return self.inspect_source(path,"sw_mesh",selection="fallback")
                    info["quick"]=action=="sw_preview" and selection!="fallback"
                    self.show_sw(path,imported,info,action=="sw_reference")
                    if (action=="sw_mesh" and isinstance(selection,dict) and selection.get("focus")):
                        from sw_inspector import select_in_mesh
                        self.show_mesh_parts(self.file,path)
                        select_in_mesh(self,selection["focus"])
                    return
                if is_drawing:
                    self.show_drawing(sheet if action in ("project","album") else path,preview,json.loads(output),
                                      action in ("drawing_ai","drawing_add"),
                                      display_path if action in ("sheet","project","album") else None,append=action=="drawing_add")
                    return
                if is_reference:
                    if not self.can_replace():
                        return
                    self.ai_step = self.ai_part = self.ai_record = self.result = None
                    self.ai_ready = False
                    self.set_script(SAMPLE)
                    self.ai.clear_prompt()
                    self.multi_view = preview
                    self.show_ai(preview)
                    if selection:
                        self.prompt.insert("1.0",selection)
                        self.prompt.mark_set("insert","end-1c")
                        self.prompt.see("end")
                        self.status.set("已带入读图回答。请补充要求并核对尺寸。")
                    else:
                        self.status.set("仅发送这张四视图作参考。请补充关键尺寸，AI 会另建相似模型。")
                    return
                if action == "recover":
                    part = Part.loads(output)
                    if self.design.modified() or self.design.part != self.design.saved:
                        if not messagebox.askyesno("载入草图", "零件设计里有尚未保存的修改，仍要载入提取的参数吗？", parent=self):
                            return
                    if self.design.commit(part):
                        self.status.set("已核对实体形状，草图以底面中心为原点。点“AI 修改”或直接改尺寸。")
                    return
                record = json.loads(output)
                metrics = record["metrics"]
                self.status.set(f"{dimensions(metrics)}    {metrics['bodies']} 个实体    体积合计 {metrics['volume']:,.2f} mm³")
                if action=="section":
                    from section_panel import begin
                    begin(self,path,record)
                    return
                if action=="properties":
                    self.properties(record,path)
                    return
                if action == "assembly" or (action=="edit" and metrics["bodies"]>1):
                    if metrics["bodies"]==1:
                        self.status.set("这个模型只有一个实体。可查看尺寸和孔位，或直接点 AI 修改。")
                        inspect_window(self, record,path)
                        return
                    if self.assembly:
                        self.assembly.close(restore=False)
                    panel = AssemblyPanel(self, display_path or path, path, record)
                    panel.selection_note=selection
                    self.assembly = panel
                    for child in self.side.pack_slaves():
                        child.pack_forget()
                    self.side.configure(width=round(354*self.scale_ui))
                    self.side.pack(side="left", fill="y", before=self.stage)
                    panel.pack(fill="both", expand=True)
                    panel.start_picker()
                    if action=="edit":
                        self.status.set("装配体中有多个实体。选中一个，再点“修改并放回”或“AI 单独加工”。")
                    else:
                        self.status.set("双击可单独查看部件    按住 Ctrl 选择两个部件，再点“测距 / 干涉”")
                    return
                if action in ("edit","feature"):
                    if metrics["bodies"] != 1 or not metrics.get("valid"):
                        self.error("AI 加工需要一个有效的实体。你可以点“检查模型”查看零件信息。")
                        return
                    if not self.can_replace():
                        return
                    self.ai_version += 1
                    self.ai_step = path
                    self.ai_record = record
                    self.ai_part = self.result = None
                    self.refs.clear()
                    self.ai_ready = True
                    self.set_script("")
                    self.ai.clear_prompt()
                    self.ai.use_base.set(True)
                    self.show_ai()
                    if selection:
                        self.prompt.insert("1.0",selection+"\n")
                        self.prompt.mark_set("insert","end-1c")
                        self.prompt.see("end")
                        self.status.set("已带入参考信息，请补充修改要求后生成。")
                    if action=="feature":
                        StepFeatures(self,path,[],metrics)
                else:
                    inspect_window(self, record,path)
            except (ValueError, TypeError, KeyError, OSError) as exc:
                self.error(f"读取处理结果失败\n{exc}")

        self.timer = self.after(80, poll)

    def save_step_copy(self):
        if not self.ai_step:
            return
        name = filedialog.asksaveasfilename(title="另存 STEP 实体", defaultextension=".step",
                                           filetypes=[("STEP 实体", "*.step *.stp")])
        if name:
            try:
                save_data(name,(".step",".stp"),source=self.ai_step)
                self.status.set(f"已保存    {name}")
            except (OSError,ValueError) as exc:
                self.error(f"无法保存副本\n{exc}")

    def add_step_feature(self):
        if self.result and self.ai_record and "source.step" in self.ai_record["outputs"]:
            dialog = self.step_actions()
            if dialog:
                dialog.after_idle(lambda:dialog.edit(new=True))
            return
        StepFeatures(self,self.ai_step,[],self.ai_record["metrics"])

    def step_actions(self):
        if self.ai_step and self.result and (self.result/"operations.json").is_file():
            try:
                record_path=self.result/"operations.json"
                if record_path.is_symlink() or record_path.stat().st_size>256*1024:
                    raise ValueError("特征记录不正确。")
                info=json.loads(record_path.read_text())
                source=self.result/"source.step"
                return StepFeatures(self,source if source.is_file() and "source.step" in self.ai_record["outputs"] else None,
                                    info["operations"],info.get("originalBounds",self.ai_record["metrics"]),stock=info.get("stock"))
            except (ValueError, KeyError, TypeError, OSError, RecursionError, AttributeError, OverflowError):
                self.error("无法读取本版操作。")
        elif self.ai_step:
            self.inspect_source(self.ai_step, "recover")
        else:
            self.ai.show_code()


    def properties(self,record,path,selection=None):
        from properties_panel import Properties
        self.physical=Properties(self,record,path,selection)
        return self.physical

    def review_design(self):
        if not self.result or not self.ai_record or self.task or self.editor.edit_modified():
            self.status.set("请先完成建模或运行已编辑的脚本。")
            return
        from review import Review
        self.review=Review(self)
        return self.review

    def inspect_design(self):
        if self.ai_record:
            source=self.ai_step
            if not source and self.result and "model.step" in self.ai_record.get("outputs",[]):
                source=self.result/"model.step"
            return inspect_window(self, self.ai_record,source)

    def remember(self, folder):
        if folder in self.versions:
            self.versions.remove(folder)
        self.versions.append(folder)
        self.versions = self.versions[-100:]

    def prior_folder(self):
        if not self.result or not self.ai_record or not self.ai_record.get("parent"):
            return None
        # No absolute paths in the manifest. Resolve only a previous record's creation time.
        parent=self.ai_record["parent"]
        for path in self.folders():
            if path == self.result:
                continue
            try:
                if read_record(path).get("created")==parent:
                    return path
            except (OSError,ValueError):
                pass
        return None

    def has_previous(self):
        return bool((self.ai_record and self.ai_record.get("parent")) or
                    (self.versions and self.versions[0] != self.result))

    def previous_design(self):
        if self.ai_record and self.ai_record.get("parent"):
            folder=self.prior_folder()
            if folder:
                self.open_design(folder)
            else:
                self.status.set("找不到对应的上一版，可能已移动。请从“历史记录”选择。")
            return
        if self.result in self.versions:
            index = self.versions.index(self.result)
            if index > 0:
                self.open_design(self.versions[index-1])
                return
        elif self.versions:
            self.open_design(self.versions[-1])
            return
        self.status.set("已经是第一版，可从“历史记录”选择其他版本。")

    def folders(self):
        known = list(reversed(self.versions))
        try:
            root = Path(self.output.get()).expanduser()
            candidates = [path.parent for path in root.glob("*/design.json")]
            candidates.extend(path.parent for path in root.glob("AI示例/*/design.json"))
            for path in sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True):
                if path not in known:
                    known.append(path)
        except OSError:
            pass
        return known

    def design_history(self):
        window = tk.Toplevel(self)
        window.title("生成历史")
        window.transient(self)
        frame = ttk.Frame(window, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="双击打开一版，继续用 AI 修改", style="Heading.TLabel").pack(anchor="w", pady=(0, 10))
        table = ttk.Treeview(frame, columns=("name", "shape", "type"), show="headings", height=11)
        for key, label, width in [("name", "版本", 230), ("shape", "外形尺寸", 180), ("type", "可编辑内容", 120)]:
            table.heading(key, text=label)
            table.column(key, width=round(width*self.scale_ui))
        scroll = ttk.Scrollbar(frame, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        items = {}
        for folder in self.folders()[:150]:
            try:
                data = read_record(folder)
            except (ValueError, OSError):
                continue
            kind = "STEP 实体" if data["mode"] == "step" else (
                "参数与脚本" if "model.fpart" in data["outputs"] else "脚本")
            item = table.insert("", "end", values=(folder.name, dimensions(data["metrics"]), kind))
            items[item] = folder
        if items:
            table.selection_set(next(iter(items)))
        else:
            ttk.Label(frame, text="当前生成目录还没有可打开的版本。", foreground=MUTED).pack(pady=12)

        def load_selected(_=None):
            if table.selection():
                path = items[table.selection()[0]]
                window.destroy()
                self.open_design(path)

        ttk.Button(frame, text="打开所选版本", command=load_selected, style="Primary.TButton").pack(
            side="bottom", fill="x", pady=(10, 0))
        table.bind("<Double-1>", load_selected)
        table.bind("<Return>", load_selected)
        window.bind("<Escape>", lambda _: window.destroy())
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        return window

    def open_project(self,path):
        if self.task:
            self.status.set("请先等待当前任务完成或取消后再打开工程。")
            return
        if not self.can_replace():
            return
        folder=Path(self.reference_dir.name)/f"打开-{path.stem[:45]}-{time.monotonic_ns()}"
        try:
            data=unpack_project(path,folder)
            if self.open_design(folder,record=data,approved=True):
                self.browser.remember(path)
                self.edit_sources["ai"]=path
                self.status.set(f"{path.name}    {dimensions(data['metrics'])}    原文件保留，修改后将生成新版本")
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
            self.error(f"无法打开工程，请检查文件是否完整。\n{exc}")

    def open_design(self, folder, *, generated=False, record=None, keep_reference=False, approved=False):
        try:
            data = record or read_record(folder)
            script = (folder/"model.forma").read_text()
            project = Part.loads((folder/"model.fpart").read_text()) if "model.fpart" in data["outputs"] else None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.error(f"无法打开设计\n{exc}")
            return False
        if not generated and not approved and not self.can_replace():
            return False
        if not keep_reference:
            self.refs.clear()
        if not generated:
            self.ai.clear_prompt()
        self.set_script(script)
        self.ai_version += 1
        self.ai_ready = True
        self.ai_part, self.ai_record = project, data
        self.ai_step = folder/"model.step" if data["mode"] == "step" else None
        self.ai.use_base.set(True)
        self.edit_sources.pop("ai",None)
        self.result = folder
        self.file = folder/"model.glb"
        if folder not in self.versions:
            self.remember(folder)
        self.show_model(self.file, "ai")
        self.ai.show_compose()
        detail = "可点“改尺寸”编辑孔槽" if project else "可用中文继续修改"
        if "f3d.png" not in data["outputs"]:
            low_memory=any(str(w).startswith("可用内存不足") for w in data["metrics"].get("warnings",[]))
            detail = ("可用内存不足，已跳过 F3D 缩略图。模型已保存，可点“四视图”预览" if low_memory else
                      "已保存模型，F3D 缩略图未生成，可点“四视图”预览")
        if generated and self.result in self.drafts:
            from review import check
            issues=[item for item in check(data["metrics"],project,self.drafts[self.result][0]) if item.state=="有差异"]
            if issues:
                detail=f"有 {len(issues)} 项与要求不一致，请点“核对结果”"
            else:
                detail+="    点“核对结果”查看本机检查"
        self.status.set(f"{dimensions(data['metrics'])}    {detail}    左键旋转    滚轮缩放")
        return True

    def rebuild(self):
        if self.mode == "part":
            self.design.rebuild()
        elif self.mode == "ai":
            if self.ai_step:
                self.show_ai()
                return
            self.build(self.editor.get("1.0", "end-1c"))

    def generate(self):
        prompt = self.prompt.get("1.0", "end-1c").strip()
        if any(not pic.is_file() for pic in self.refs.images):
            self.error("参考图已移动或删除，请移除或重新选择。")
            return
        if not prompt and not self.reference:
            self.status.set("请在左侧输入一句描述，或点击右侧示例。")
            self.prompt.focus_set()
            return
        use_base = self.ai.use_base.get()
        if use_base and not prompt and self.refs.images == self.last_image and self.result:
            self.status.set("请输入修改要求，或点“新建”从头生成。")
            self.prompt.focus_set()
            return
        if self.editor.edit_modified() and not use_base and not self.can_replace():
            return
        base = None
        if use_base:
            if self.ai_step:
                if not prompt:
                    self.status.set("请描述需要在原件上添加的孔槽或凸台。")
                    return
                base = (".step", self.ai_step)
            elif self.ai_part and not self.editor.edit_modified():
                base = (".fpart", self.ai_part.dumps())
            else:
                source = self.editor.get("1.0", "end-1c")
                if not source.strip():
                    self.error("当前脚本为空，请取消“在当前模型上修改”或输入脚本。")
                    return
                base = (".forma", source)
        prompt = self.refs.instructions(prompt,self.multi_view,self.sw_files)
        self.build(image=self.refs.images or None, request=prompt, context=base)

    def build(self, script=None, part=None, image=None, request=None, context=None, operations=None, stock=None):
        if self.task:
            self.status.set("正在生成，请等待完成或取消任务。")
            return
        ai_request = request is not None or image is not None
        if not ai_request and not operations and not (script or "").strip():
            self.error("请输入建模脚本。")
            return
        scratch = log = progress = None
        try:
            base = Path(self.output.get()).expanduser().resolve()
            base.mkdir(parents=True, exist_ok=True)
            name = "零件" if part else ("AI修改" if context else "AI生成") if ai_request else "模型"
            if operations:
                name="特征重建"
            out = base / (name + datetime.now().strftime("-%Y%m%d-%H%M%S-%f"))
            scratch = tempfile.TemporaryDirectory(prefix="forma-input-")
            work = Path(scratch.name)
            cmd = ["node", BIN/"forma-f3d.mjs", "generate"]
            env = self.model_settings.environment() if ai_request else os.environ.copy()
            if not ai_request:
                env.pop("OPENAI_API_KEY", None)
                env.pop("FORMA_AI_COMMAND", None)
            if ai_request:
                if self.model_settings.source == "cc" and not env.get("FORMA_AI_COMMAND"):
                    cmd = [sys.executable, BIN/"forma-f3d-cc-switch.py", "generate"]
                if image:
                    for prepared in self.refs.prepare(image,work):
                        cmd.extend(["--image",prepared])
                if request:
                    (work/"prompt.txt").write_text(request)
                    cmd.extend(["--prompt-file", work/"prompt.txt"])
                if context:
                    ext, text = context
                    if ext == ".step":
                        path = text
                        if not path.is_file():
                            raise ValueError("原 STEP 已移动或删除。")
                    else:
                        path = work/("current" + ext)
                        path.write_text(text)
                    cmd.extend(["--base", path])
                    if (ext == ".step" and self.result and self.ai_record and
                            path == self.result/"model.step" and "source.step" in self.ai_record["outputs"]):
                        cmd.extend(["--history",self.result/"operations.json"])
                    if self.targets and ext == ".forma":
                        cmd.extend(["--targets", ",".join(self.targets)])
            elif operations:
                (work/"operations.json").write_text(json.dumps({"operations":operations},allow_nan=False))
                if stock:
                    (work/"stock.fpart").write_text(stock.dumps())
                    cmd.extend(["--part",work/"stock.fpart"])
                else:
                    cmd.extend(["--base",context[1]])
                cmd.extend(["--operations",work/"operations.json"])
            elif part:
                (work/"source.fpart").write_text(part.dumps())
                cmd.extend(["--part", work/"source.fpart"])
            else:
                (work/"source.forma").write_text(script)
                cmd.extend(["--script", work/"source.forma"])
            if (self.result and self.ai_record and self.ai_record.get("created")
                    and (context or (script and not part))):
                cmd.extend(["--parent",self.ai_record["created"]])
            cmd.extend(["--out-dir", out, "--progress"])
            log = tempfile.TemporaryFile()
            progress = (work/"progress.log").open("wb")
            process = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=progress,
                                       start_new_session=True, env=env)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            if log:
                log.close()
            if progress:
                progress.close()
            if scratch:
                scratch.cleanup()
            self.error(f"无法开始建模\n{exc}")
            return
        progress.close()
        self.task = process, log, scratch
        source_page = self.page_serial
        revision = self.ai_version
        initial_script = self.editor.get("1.0", "end-1c")
        initial_prompt = self.prompt.get("1.0", "end-1c")
        previous=self.ai_record["metrics"] if context and self.ai_record and not self.editor.edit_modified() else None
        self.cancel.pack(side="right", padx=10)
        self.ai.set_busy(True)
        start = time.monotonic()
        label = "正在连接 AI" if ai_request else "正在重建并检查零件"

        def poll():
            elapsed = int(time.monotonic() - start)
            try:
                messages = (work/"progress.log").read_text(errors="replace").strip().splitlines()
            except OSError:
                messages = []
            if process.poll() is None:
                if elapsed >= (670 if ai_request else 210):
                    self.cancel_job()
                    self.error("生成超时，请稍后重试。")
                    return
                step = messages[-1][:100] if messages else label
                self.status.set(f"{step}   ·   {elapsed} 秒")
                self.timer = self.after(200, poll)
                return
            log.seek(0)
            output = log.read().decode(errors="replace")
            self.finish_job()
            if process.returncode:
                reason = "\n".join(messages).split("forma-f3d: ")[-1].strip()[:650] or f"程序已退出（{process.returncode}）"
                self.error("模型生成失败，原设计仍保留。\n" + reason)
                return
            try:
                info = json.loads(output)
                data = read_record(out)
                if part:
                    (out/"零件.fpart").write_text(part.dumps())
                self.remember(out)
                if ai_request:
                    # Prompt drafts are deliberately absent from design.json, project archives and exports.
                    self.drafts[out]=(initial_prompt.strip()[:4000],previous)
                    while len(self.drafts)>24:
                        self.drafts.pop(next(iter(self.drafts)))
                if (self.page_serial != source_page or revision != self.ai_version
                        or (not part and self.editor.get("1.0", "end-1c") != initial_script)):
                    self.ai.refresh()
                    self.status.set(f"生成完成，可从 AI 生成的历史记录打开    {out.name}")
                    return
                if part:
                    if self.design.part != part or self.design.modified():
                        self.status.set(f"已保留当前修改，旧版重建结果保存在 {out.name}")
                        return
                    self.file = out/"model.glb"
                    self.show_model(self.file, "part")
                    shape = info["parts"]["part"]
                    self.status.set(f"{dimensions(data['metrics'])}    体积 {shape['volume']:,.2f} mm³    左键旋转    滚轮缩放")
                    return
                if ai_request:
                    self.last_image = image
                    if self.prompt.get("1.0", "end-1c") == initial_prompt:
                        self.ai.clear_prompt()
                self.open_design(out, generated=True, record=data, keep_reference=True)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.error(f"读取建模结果失败\n{exc}")

        self.timer = self.after(80, poll)

    def finish_job(self):
        _, log, scratch = self.task
        log.close()
        scratch.cleanup()
        self.cancel.pack_forget()
        self.task = None
        self.ai.set_busy(False)
        if self.reader and self.reader.busy:
            self.reader.finish()

    def cancel_job(self):
        if self.task:
            self.after_cancel(self.timer)
            process = self.task[0]
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=.5)
                except ProcessLookupError:
                    pass
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            self.finish_job()
            self.status.set("已取消任务")

    def save(self, script_only=False):
        if self.comparison:
            self.comparison.csv()
            return
        if self.linked_view and not script_only:
            self.save_sheet(self.drawing[0])
            return
        if self.mode == "view":
            self.export()
            return
        if self.mode == "part" and not self.design.apply():
            return
        if self.mode=="ai" and not script_only and self.result and not self.editor.edit_modified():
            kinds=[("完整工程，含当前版本和可编辑数据","*.ff3d")]
            if self.ai_step:
                kinds.append(("仅 STEP 实体","*.step *.stp"))
            elif self.ai_part:
                kinds.append(("零件参数","*.fpart"))
            else:
                kinds.append(("Forma 脚本","*.forma"))
            name=filedialog.asksaveasfilename(title="保存当前版本",filetypes=kinds,defaultextension=".ff3d")
            if not name:
                return
            target=Path(name)
            ext=target.suffix.lower()
            try:
                if ext==".ff3d":
                    pack_project(self.result,target)
                elif ext in (".step",".stp") and self.ai_step:
                    save_data(target,(".step",".stp"),source=self.ai_step)
                elif ext==".fpart" and self.ai_part:
                    save_data(target,(".fpart",),data=self.ai_part.dumps())
                elif ext==".forma" and not self.ai_step:
                    save_data(target,(".forma",),data=self.editor.get("1.0","end-1c"))
                else:
                    raise ValueError("请用 .ff3d 保存工程，其他格式请点“导出”。")
                if ext==".ff3d":
                    self.edit_sources["ai"]=target
                    self.browser.remember(target)
                self.status.set(f"已保存    {target}")
            except (OSError,ValueError,KeyError,OverflowError,RecursionError) as exc:
                self.error(f"无法保存工程。\n{exc}")
            return
        if self.mode == "ai" and self.ai_step:
            self.save_step_copy()
            return
        if self.mode == "ai" and not self.ai_ready and not self.editor.edit_modified() and not script_only:
            self.status.set("请先生成模型，再保存设计。")
            return
        part = self.design.part if self.mode == "part" else (
            self.ai_part if not script_only and not self.editor.edit_modified() else None)
        ext = ".fpart" if part else ".forma"
        path = filedialog.asksaveasfilename(title="保存可编辑工程" if part else "保存脚本",
                                           defaultextension=ext, filetypes=[("工程" if part else "脚本", "*"+ext)])
        if path:
            try:
                save_data(path,(ext,),data=part.dumps() if part else self.editor.get("1.0", "end-1c"))
                if self.mode == "part":
                    self.edit_sources["part"]=Path(path)
                    self.design.saved = self.design.part
                elif not part:
                    if self.editor.edit_modified():
                        self.ai_step = self.ai_part = self.ai_record = self.result = None
                        self.ai_ready = True
                    self.editor.edit_modified(False)
                    self.ai.refresh()
                self.status.set(f"已保存    {path}")
            except (ValueError,OSError) as exc:
                self.error(str(exc))

    def start_static(self,step,owner=None):
        from static_panel import StaticStudy
        if getattr(self,"static_study",None):
            self.static_study.lift()
        else:
            try:
                self.static_study=StaticStudy(self,step,owner)
            except (OSError,ValueError) as exc:
                (owner.note if owner else self.status).set(str(exc))
                return
        return self.static_study

    def start_sheet(self,source=None):
        from sheet_panel import Sheet
        if getattr(self,"sheet_panel",None):
            self.sheet_panel.lift()
        else:
            self.sheet_panel=Sheet(self,source)
            if source:
                self.browser.remember(source)
        return self.sheet_panel

    def start_layout(self,source=None,project=None,label=None):
        from layout_panel import Layout
        if self.task:
            self.status.set("请先完成当前任务。")
            return
        if source in self.sw_files:
            original,info=self.sw_files[source]
            if not info.get("complete") or info.get("type")!="step":
                self.status.set("预览不能加入实体装配，请选择完整 STEP。")
                return
            label=original.stem
        self.layout=Layout(self,source=source,label=label,project=project)
        return self.layout

    def convert_files(self,source=None):
        from conversion_panel import Conversion
        if self.task:
            self.status.set("请先完成当前任务。")
            return
        actual=None
        if source:
            if source in self.sw_files:
                original,info=self.sw_files[source]
                if not info.get("complete") or info["type"]!="step":
                    self.status.set("当前为预览，无法当作完整实体转换。")
                    return
                actual=original
            if not convert_model.formats(source):
                self.status.set("请打开 STEP、IGES、BREP、STL 或 3MF。")
                return
        self.conversion=Conversion(self,source,actual)
        return self.conversion

    def export(self, extension=None):
        if self.comparison:
            self.comparison.csv()
            return
        if self.linked_view and not extension:
            self.save_sheet(self.drawing[0])
            return
        if self.mode == "view":
            if self.mesh_panel and self.mesh_panel.selected:
                self.mesh_panel.export()
                return
            if not self.file:
                self.choose()
                return
            if extension and extension in convert_model.formats(self.file):
                if self.file in self.sw_files and not self.sw_files[self.file][1]["complete"]:
                    self.status.set("当前仅供预览。")
                    return
                try:
                    original=self.sw_files.get(self.file,(self.file,))[0]
                    return convert_model.export_one(self,self.file,original.stem,extension)
                except (ValueError,OSError) as exc:
                    return self.error(str(exc))
            if self.file in self.sw_files:
                if self.sw_files[self.file][1]["type"]=="step":
                    self.sw_copy(self.file)
                    return
                suggested = self.sw_files[self.file][0].stem+self.file.suffix
            else:
                suggested = self.file.name
            path = filedialog.asksaveasfilename(title="另存副本", initialfile=suggested,
                                               defaultextension=self.file.suffix)
            if path:
                try:
                    if Path(path).suffix.lower()!=self.file.suffix.lower():
                        raise ValueError(f"请使用 {self.file.suffix} 扩展名，以免覆盖其他格式的文件。")
                    if self.sw_files.get(self.file,(None,{}))[1].get("selection"):
                        from mesh_scene import Index
                        index=Index(self.file)
                        with tempfile.TemporaryDirectory(dir=Path(path).parent) as tmp:
                            out=Path(tmp)/"selection.glb"
                            index.subset(index.drawable,out)
                            copy_original(out,Path(path))
                    else:
                        copy_original(self.file,Path(path))
                    self.status.set(f"已另存    {path}")
                except (OSError,ValueError) as exc:
                    self.error(str(exc))
            return
        if self.mode == "ai" and self.ai_step and not self.result:
            self.save_step_copy()
            return
        if self.mode == "part":
            if not self.design.apply():
                return
            script = self.design.part.script()
        else:
            if not self.ai_ready and not self.editor.edit_modified() and not self.ai.code.winfo_ismapped():
                self.status.set("请先生成模型，再导出。")
                return
            script = self.editor.get("1.0", "end-1c")
        kinds = [("STEP 实体", "*.step"), ("STL 网格", "*.stl"), ("GLB 模型", "*.glb"),
                 ("OBJ 网格", "*.obj"), ("3MF 模型", "*.3mf"), ("SVG 工程图", "*.svg"), ("PNG 四视图", "*.png")]
        if self.mode=="part" or (self.ai_part and not self.editor.edit_modified()):
            kinds.extend([("PDF 尺寸图", "*.pdf"), ("DXF 俯视轮廓", "*.dxf")])
        elif self.ai_step and not self.editor.edit_modified():
            kinds.append(("PDF 三视图", "*.pdf"))
        if extension:
            kinds = [item for item in kinds if item[1] == "*" + extension]
        name = filedialog.asksaveasfilename(title="导出当前设计", filetypes=kinds,
                                             defaultextension=extension or ".step")
        if name:
            self.export_to(Path(name), script)

    def export_to(self, target, script):
        ext = target.suffix.lower()
        if ext not in {".step", ".stp", ".glb", ".stl", ".obj", ".3mf", ".svg", ".png", ".dxf", ".pdf"}:
            self.error("请使用 STEP、STL、GLB、OBJ、3MF、SVG、PNG、DXF 或 PDF 扩展名。")
            return
        if not FORMA:
            self.error("缺少 forma-3d 依赖。")
            return
        try:
            with tempfile.TemporaryDirectory(dir=target.parent) as temp:
                out = Path(temp)/("part" + (".step" if ext == ".stp" else ext))
                flag = {".svg": "--draw", ".png": "--render"}.get(ext, "--out")
                native = BIN/"step-tool"
                current = self.design.part if self.mode == "part" else self.ai_part if self.mode == "ai" else None
                result = None
                if ext==".pdf" and self.mode=="ai" and self.ai_step:
                    sheet=self.result/"dimensions.pdf" if self.result else None
                    if sheet and sheet.is_file() and not sheet.is_symlink() and "dimensions.pdf" in self.ai_record["outputs"]:
                        shutil.copyfile(sheet,out)
                    else:
                        result=subprocess.run([DRAW_PYTHON,BIN/"drawing.py","project",self.ai_step,out],
                                              text=True,capture_output=True,timeout=48)
                elif ext in (".pdf",".dxf"):
                    if not current or current.script().strip()!=script.strip():
                        self.error("中文尺寸图和 DXF 只支持零件设计中的参数化板件、圆盘。")
                        return
                    source = Path(temp)/"source.fpart"
                    source.write_text(current.dumps())
                    result = subprocess.run([DRAW_PYTHON,BIN/"drawing.py","part",source,out],
                                            text=True,capture_output=True,timeout=45)
                elif self.mode == "ai" and self.ai_step:
                    if ext in (".step", ".stp"):
                        shutil.copyfile(self.ai_step, out)
                    elif self.result:
                        source = {".stl": "model.stl", ".glb": "model.glb", ".svg": "blueprint.svg",
                                  ".png": "forma.png"}.get(ext)
                        if source:
                            shutil.copyfile(self.result/source, out)
                        else:
                            result = subprocess.run(["node", BIN/"export-mesh.mjs", self.result/"model.stl", out],
                                                    text=True, capture_output=True, timeout=90)
                elif (ext in (".step", ".stp") and native.is_file() and current and
                      current.script().strip() == script.strip()):
                    result = subprocess.run([native, "part", out], input=current.dumps(),
                                            text=True, capture_output=True, timeout=90)
                else:
                    result = subprocess.run(["node", FORMA, "eval", "--strict", "--scene", "--size", "1200", flag, out],
                                            input=script, text=True, capture_output=True, timeout=90)
                if (result and result.returncode) or not out.is_file() or not out.stat().st_size:
                    self.error("导出失败\n" + (result.stderr[-500:] if result else "找不到模型文件。"))
                    return
                out.replace(target)
            self.status.set(f"已导出    {target}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.error(f"导出失败\n{exc}")

    def error(self, text):
        self.status.set("操作失败，请检查输入。")
        messagebox.showerror("Forma + F3D", text, parent=self)

    def close(self):
        if getattr(self,"static_study",None):
            self.static_study.close()
        if getattr(self,"sheet_panel",None):
            self.sheet_panel.close()
            if self.sheet_panel:
                return
        if self.task and not messagebox.askyesno("正在生成", "要取消当前任务并关闭吗？"):
            return
        if self.design.part != self.design.saved or self.design.modified() or self.editor.edit_modified():
            if not messagebox.askyesno("未保存的修改", "有尚未保存的修改，确定退出吗？"):
                return
        if self.mark_draft and self.mark_draft[1]!=self.mark_draft[2]:
            if not messagebox.askyesno("批注尚未保存","退出会丢失上次问 AI 时留下的批注草稿。\n点“否”后可从“文件 → 继续批注”保存。\n仍要退出吗？",
                                       parent=self,default="no"):
                return
        self.cancel_job()
        if self.section_dialog:
            self.section_dialog.close()
        if self.pair:
            self.pair.finish()
        if self.measurement:
            self.measurement.dispose()
        if self.mesh_panel:
            self.mesh_panel.close(restore=False)
        if self.assembly:
            self.assembly.close(restore=False)
        self.viewport.stop()
        if self.finder:
            self.finder.close()
        self.picture.paper.clear()
        self.reference_dir.cleanup()
        self.destroy()


if __name__ == "__main__":
    studio = Studio()
    if len(sys.argv) > 1:
        if sys.argv[1] in ("--step-stdin","--mesh-stdin") and len(sys.argv)==3:
            name=Path(sys.argv[2]).name
            mesh=sys.argv[1]=="--mesh-stdin"
            suffix=".glb" if mesh else ".step"
            if not name.lower().endswith(suffix):
                name="所选部件"+suffix
            selected=Path(studio.reference_dir.name)/name
            with selected.open("xb") as stream:
                shutil.copyfileobj(sys.stdin.buffer,stream)
            sys.stdin.close()
            if mesh:
                try:
                    studio.load_mesh_selection(selected)
                except (OSError,ValueError) as exc:
                    studio.status.set("无法打开所选网格。"+str(exc)[:180])
            else:
                studio.load(selected)
        elif sys.argv[1]=="--pdf-page":
            try:
                if len(sys.argv)!=4 or not sys.argv[2].isdecimal() or not 1<=int(sys.argv[2])<=999999:
                    raise ValueError("打开资料需要指定 PDF 和有效页码。")
                from manual_qa_data import pdf_path
                path=pdf_path(Path(sys.argv[3]).expanduser().absolute())
                studio.inspect_source(path,"drawing",page=int(sys.argv[2]))
            except (ValueError,OSError) as exc:
                studio.status.set(str(exc))
        elif sys.argv[1]=="--library":
            studio.after_idle(studio.show_library)
        elif sys.argv[1]=="--logs":
            studio.after_idle(studio.show_logs)
        elif sys.argv[1]=="--manual":
            studio.after_idle(lambda:studio.ask_manual([Path(s).expanduser().absolute() for s in sys.argv[2:]]))
        elif sys.argv[1]=="--ai":
            studio.show_ai()
        elif sys.argv[1]=="--compare":
            if len(sys.argv)==2:
                studio.pair_demo()
            elif len(sys.argv)==4:
                studio.open_pair(*[Path(s).expanduser() for s in sys.argv[2:]])
            else:
                studio.status.set("对照需要选择两个文件。也可打开一份文件后按 Ctrl + Shift + D。")
        elif sys.argv[1]=="--demo":
            studio.open_example("stock")
        else:
            studio.receive_files([Path(s).expanduser() for s in sys.argv[1:]])
    studio.mainloop()
