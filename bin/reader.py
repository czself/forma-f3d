"""问当前图纸或三维件。只读问答与建模分别提交。"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk

from model_settings import settings_dialog
from reader_context import (FOLLOW_UP, HISTORY_LIMIT, QUESTIONS, design_note,
                            local_check, question_prompt)
from references import References

BIN = Path(__file__).resolve().parent
BLUE, NAVY, MUTED = "#1463ce", "#142641", "#526783"


class Reader(ttk.Frame):
    def __init__(self, app, *, images=(), model=None, page=None, region=False,
                 differences=None, snapshot=None, selection=(), pair_facts=None, section=False):
        super().__init__(app.side, padding=(12, 9))
        self.app = app
        self.all_images = tuple(Path(p) for p in images)
        if snapshot or region:
            # A view/crop is an image-only request even if a caller also knows
            # the path of the original drawing.
            self.all_images = self.all_images[:1]
            model = page = differences = None
        self.model = Path(model) if model else None
        self.snapshot = Path(snapshot) if snapshot else None
        self.pair_facts = pair_facts if self.snapshot else None
        self.section = bool(section and self.snapshot)
        self.page, self.region, self.differences = page, region, differences
        self.busy = self.pending = False
        self.is_step = bool(self.model and self.model.suffix.lower() in (".step", ".stp"))
        self.actions = app.ai if app.mode == "ai" else app.design if app.mode == "part" else None
        self.mesh_panel = getattr(app, "mesh_panel", None)
        if app.comparison or self.mesh_panel:
            self.actions = app.comparison or self.mesh_panel
        if app.assembly:
            if snapshot or selection:
                self.actions = app.assembly
                if snapshot and not selection and not self.section:
                    selection = app.assembly.selection()
            else:
                app.assembly.close()
        self.selection = tuple(sorted(set(selection)))
        self.sizes_available = bool(app.assembly and self.selection and len(self.selection) <= 100 and
                                    app.assembly.step.suffix.lower() in (".step", ".stp"))
        # Each attachment scope has its own conversation. A narrowed request must
        # never inherit text from a different image or from hidden measurements.
        self.sessions = {}
        self.checks = {}
        self.option = tk.BooleanVar(self, False)
        self.include_history = tk.BooleanVar(self, True)
        self.current = getattr(app, "reference", None)
        if self.all_images and self.current not in self.all_images:
            self.current = self.all_images[0]
        app.reader = self
        self.build_header()
        self.build_chat()
        self.compact = self.short = False
        style = ttk.Style(self)
        style.configure("Reader.TButton", padding=(4, 2))
        style.configure("Reader.Primary.TButton", padding=(5, 4))
        self.change_scope()
        self.fill(QUESTIONS[self.kind][0][1])
        self.query.tag_add("sel", "1.0", "end-1c")
        for child in app.side.pack_slaves():
            child.pack_forget()
        app.side.configure(width=round(346 * app.scale_ui))
        if not app.side.winfo_manager():
            app.side.pack(side="left", fill="y", before=app.stage)
        self.pack(fill="both", expand=True)
        self.bind("<Configure>", self.fit)
        app.status.set("点“提问”才会发送，读图不修改模型。可先查看发送范围。")

    def build_header(self):
        self.title = ttk.Frame(self)
        self.title.pack(fill="x", pady=(0, 5))
        ttk.Label(self.title, text="AI 读图", style="Heading.TLabel").pack(side="left")
        ttk.Button(self.title, text="返回", width=-3, command=self.close).pack(side="right")
        self.preview = ttk.Button(self.title, text="发送范围", width=-4, command=self.show_scope)
        self.preview.pack(side="right", padx=4)
        if self.snapshot:
            ttk.Button(self.title, text="另存图片", width=-4, command=self.save_view).pack(side="right")
        self.card = card = tk.Frame(self, bg="#edf4ff", padx=7, pady=5)
        card.pack(fill="x", pady=(0, 4))
        self.thumbnail = None
        if self.all_images and (self.region or self.snapshot):
            try:
                with Image.open(self.all_images[0]) as image:
                    image.thumbnail((round(86*self.app.scale_ui), round(58*self.app.scale_ui)))
                    self.thumbnail = ImageTk.PhotoImage(image, master=self)
                tk.Label(card, image=self.thumbnail, bg="#edf4ff", bd=0).pack(side="left", padx=(0, 7))
            except (OSError, ValueError, Image.DecompressionBombError):
                pass  # Opening a moved image must not leave a half-mounted panel.
        self.source = tk.Label(card, bg="#edf4ff", fg="#184785", anchor="w", font=("Sans", 10, "bold"))
        self.source.pack(fill="x")
        self.scope = tk.StringVar(self)
        self.scope_label = tk.Label(card, textvariable=self.scope, fg=MUTED, bg="#edf4ff", anchor="w",
                                    justify="left", font=("Sans", 9), wraplength=round(210*self.app.scale_ui))
        self.scope_label.pack(fill="x")
        self.toggle = None
        if self.pair_facts or (self.snapshot and self.sizes_available) or len(self.all_images) > 1:
            if self.pair_facts:
                label = "附 A、B 的外包尺寸、体积和实体数"
            elif self.snapshot:
                label = f"附所选 {len(self.selection)} 件的编号、尺寸和体积"
            else:
                index = self.all_images.index(self.current) + 1
                label = f"只用当前图 {index}（转建模时新建）"
            self.toggle = ttk.Checkbutton(self, text=label, variable=self.option, command=self.change_scope)
            self.toggle.pack(anchor="w", pady=(0, 4))

    def build_chat(self):
        bottom = ttk.Frame(self)
        bottom.pack(side="bottom", fill="x")
        options = ttk.Frame(bottom)
        options.pack(fill="x", pady=3)
        self.continue_box = ttk.Checkbutton(options, variable=self.include_history, command=self.refresh)
        self.continue_box.pack(side="left")
        for label, command in (("模型设置", self.settings), ("新对话", self.reset)):
            tk.Button(options, text=label, command=command, fg=BLUE, bg="white", activeforeground=NAVY,
                      activebackground="#edf3fb", font=("Sans", 9), bd=0, highlightthickness=0,
                      cursor="hand2").pack(side="right")
        choices = ttk.Frame(bottom)
        choices.pack(fill="x")
        self.suggestions = []
        for i in range(3):
            choices.columnconfigure(i, weight=1, uniform="choices")
            button = ttk.Button(choices, width=-4)
            button.grid(row=0, column=i, padx=(0 if not i else 4, 0), sticky="ew")
            self.suggestions.append(button)
        self.query = tk.Text(bottom, wrap="char", height=3, width=12, padx=7, pady=5, undo=True,
                             fg=NAVY, bg="#f6f9fd", relief="flat", highlightthickness=1,
                             highlightbackground="#c6d5e7", highlightcolor=BLUE)
        self.query.pack(fill="x", pady=5)
        self.query.bind("<Control-Return>", self.submit)
        self.run = ttk.Button(bottom, style="Primary.TButton", command=self.submit)
        self.run.pack(fill="x")
        buttons = ttk.Frame(bottom)
        buttons.pack(fill="x", pady=(5, 0))
        self.copy_button = ttk.Button(buttons, text="复制回答", width=-4, command=self.copy)
        self.save_button = ttk.Button(buttons, text="保存记录", width=-4, command=self.save_record)
        self.transfer = ttk.Button(buttons, text="带到建模", width=-4, command=self.to_design)
        for i, button in enumerate((self.copy_button, self.save_button, self.transfer)):
            buttons.columnconfigure(i, weight=1, uniform="results")
            button.grid(row=0, column=i, padx=(0 if not i else 4, 0), sticky="ew")
        chat = ttk.Frame(self)
        chat.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(chat)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(chat, wrap="char", width=12, height=5, relief="flat", bg="#f6f8fc", fg=NAVY,
                            padx=9, pady=6, spacing3=5, state="disabled", yscrollcommand=scroll.set,
                            exportselection=False)
        self.text.tag_configure("question", foreground="#1257b6", font=("Sans", 10, "bold"))
        self.text.tag_configure("note", foreground=MUTED)
        self.text.tag_configure("check", foreground="#087362", font=("Sans", 9, "bold"))
        self.text.pack(fill="both", expand=True)
        scroll.configure(command=self.text.yview)
        self.text.bind("<<Selection>>", self.change_copy_label)

    def fit(self, event):
        if event.width < 30:
            return
        height = event.height / self.app.scale_ui
        compact = height < 470 or event.width < 265 * self.app.scale_ui
        if self.compact != compact:
            self.compact = compact
            for button in (*self.title.winfo_children(), *self.suggestions, self.copy_button,
                           self.save_button, self.transfer):
                if isinstance(button, ttk.Button):
                    button.configure(style="Reader.TButton" if compact else "TButton")
            self.run.configure(style="Reader.Primary.TButton" if compact else "Primary.TButton")
        if self.short != (height < 405):
            self.short = height < 405
            if self.short:
                self.card.pack_forget()
            else:
                self.card.pack(after=self.title, fill="x", pady=(0, 4))
            self.refresh()
        self.query.configure(height=1 if height < 345 else 2 if height < 545 else 3)
        thumb = self.thumbnail.width() + 7 if self.thumbnail else 0
        self.scope_label.configure(wraplength=max(100, event.width - 44 - thumb))

    def image_page(self, path):
        return self.page or self.app.rendered_pages.get(path, (None, 0))[1]

    def filename(self, path):
        if path in self.app.rendered_pages:
            return self.app.rendered_pages[path][0].name
        return self.app.sw_files.get(path, (path,))[0].name

    def describe(self):
        if not self.model and not self.images:
            return "image", "请先打开图纸、图片或模型"
        if self.section:
            return "snapshot", "只附当前剖面图及图内标注"
        if self.pair_facts:
            return "snapshot", ("对照截图与两份实体数据" if self.option.get() else "仅对照截图，换视角后请重新取图")
        if self.snapshot:
            scope = "快照和所选实体数据" if self.option.get() else "仅当前快照，旋转后请重新取图"
            return "snapshot", scope
        if self.differences:
            return "comparison", "新版几何摘要与两版差异"
        if self.region:
            return "region", "只发框内图像"
        if self.is_step:
            if self.selection:
                return "parts", f"仅所选 {len(self.selection)} 件的几何摘要"
            extra = f"及 {len(self.images)} 张图" if self.images else ""
            return "step", "仅几何摘要" + extra + "，原件留在本机"
        if self.model:
            return "mesh", "仅本机生成的四视图"
        if len(self.images) > 1:
            return "images", f"全部 {len(self.images)} 张参考图，按列表顺序"
        if self.pages and self.pages[0]:
            return "drawing", f"仅第 {self.pages[0]} 页的图像"
        return "image", "仅当前图片"

    def change_scope(self):
        old = self.query.get("1.0", "end-1c")
        was_suggestion = hasattr(self, "kind") and old in {q for _, q in (*QUESTIONS[self.kind], *FOLLOW_UP)}
        alternate = self.option.get()
        self.images = (self.current,) if len(self.all_images) > 1 and alternate else self.all_images
        self.pages = tuple(self.image_page(path) for path in self.images)
        self.kind, self.context = self.describe()
        self.history = self.sessions.setdefault(alternate, [])
        path = self.snapshot or self.model or (self.images[0] if self.images else None)
        if self.selection and self.app.assembly:
            path = self.app.assembly.step
        label = "框选区域" if self.region else (self.filename(path) if path else "未选择文件")
        if len(self.images) > 1:
            label = f"图 1  {label}  等 {len(self.images)} 张"
        if self.selection:
            label = "实体 " + "、".join(map(str, self.selection)) + "  ·  " + label
        self.source.configure(text="当前剖面图" if self.section else "A 与 B 的对照截图" if self.pair_facts else label)
        self.render()
        self.refresh()
        if was_suggestion:
            self.fill("" if self.history else QUESTIONS[self.kind][0][1])
            self.query.tag_add("sel", "1.0", "end-1c")

    def refresh(self):
        model = self.app.model_settings.label()
        self.scope.set((model if len(model) <= 28 else model[:26] + "…") + "  ·  " + self.context)
        scope_names = {"step": "实体", "parts": "所选", "snapshot": "快照", "region": "框内",
                       "mesh": "四视图", "drawing": "本页", "images": "多图", "image": "单图", "comparison": "差异"}
        self.preview.configure(text="范围 · " + scope_names[self.kind] if self.short else "发送范围")
        count = min(len(self.history), HISTORY_LIMIT)
        follow = self.include_history.get() and count
        self.continue_box.configure(text=f"附最近 {count} 轮" if count else "追问附最近三轮",
                                    state="disabled" if self.busy else "normal")
        choices = FOLLOW_UP if follow else QUESTIONS[self.kind]
        for button, (label, question) in zip(self.suggestions, choices):
            button.configure(text=label, command=lambda q=question: self.fill(q))
        self.run.configure(text="停止回答" if self.busy else ("追问" if follow else "提问") + "    Ctrl + Enter")
        self.run.configure(state="normal" if self.model or self.images else "disabled")
        for button in (self.copy_button, self.save_button, self.transfer):
            button.configure(state="normal" if count and not self.busy else "disabled")
        for button in (self.preview, self.toggle):
            if button is not None:
                button.configure(state="disabled" if self.busy else "normal")

    def settings(self):
        old = self.app.model_settings
        dialog = settings_dialog(self.app)
        if dialog is not None:
            self.wait_window(dialog)
            if self.winfo_exists() and old != self.app.model_settings:
                self.include_history.set(False)
                self.refresh()
                self.app.status.set("已切换模型。再次勾选后才会附带之前的问答。")

    def prompt(self, question):
        append_sizes = self.sizes_available and (self.kind == "parts" or self.option.get())
        text = question_prompt(question, self.history if self.include_history.get() else (),
                               snapshot=bool(self.snapshot and not self.section), region=self.region, pages=self.pages,
                               differences=self.differences, selection=self.selection,
                               bodies=self.app.assembly.bodies if append_sizes else None)
        if self.section:
            return "附图为本机求交所得的剖面，仅依照图内标注，不能从像素推测其他位置的尺寸。\n" + text
        if self.pair_facts and self.option.get():
            return "本机核对的两份完整几何数据，尺寸依次为 X、Y、Z。\n" + self.pair_facts + "\n" + text
        return text

    def show_scope(self):
        dialog = tk.Toplevel(self.app)
        dialog.title("核对发送范围")
        dialog.transient(self.app)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="发给  " + self.app.model_settings.label(), style="Heading.TLabel").pack(anchor="w")
        if self.thumbnail:
            try:
                with Image.open(self.images[0]) as image:
                    image.thumbnail((round(370 * self.app.scale_ui), min(180, self.winfo_screenheight() // 4)))
                    dialog.preview = ImageTk.PhotoImage(image, master=dialog)
                tk.Label(frame, image=dialog.preview, bg="white", bd=0).pack(pady=(5, 0))
            except (OSError, ValueError, Image.DecompressionBombError):
                ttk.Label(frame, text="无法预览，请重新取图。", foreground=MUTED).pack(anchor="w")
        view = tk.Text(frame, wrap="char", height=17, width=48, bg="#f4f7fc", relief="flat",
                       fg=NAVY, padx=10, pady=8)
        if self.thumbnail:
            view.configure(height=10)
        scroll = ttk.Scrollbar(frame, command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        done = ttk.Button(frame, text="返回编辑", command=dialog.destroy)
        done.pack(side="bottom", fill="x", pady=(9, 0))
        scroll.pack(side="right", fill="y", pady=(8, 0))
        view.pack(fill="both", expand=True, pady=(8, 0))
        view.insert("end", self.context + "\n")
        if self.model or self.snapshot:
            view.insert("end", "本机来源  " + self.source.cget("text") + "\n")
        if self.is_step:
            view.insert("end", "在本机提取外包尺寸、形心、体积、面积、平面、圆柱面及实体编号等数据。原 STEP 留在本机。\n")
        if self.images:
            view.insert("end", "图片会去掉附加信息，长边最多 2048 像素。画面内的文字仍然可见。\n")
            if not (self.region or self.snapshot):
                view.insert("end", "\n以下文件名仅供本机核对\n")
                for i, (path, page) in enumerate(zip(self.images, self.pages), 1):
                    label = self.filename(path) + (f"  第 {page} 页" if page else "")
                    view.insert("end", f"图 {i}  {label}\n")
        question = self.query.get("1.0", "end-1c").strip()
        view.insert("end", "\n问题与附带的上下文\n" + self.prompt(question or "（尚未填写）"))
        view.configure(state="disabled")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        done.focus_set()

    def reset(self):
        if self.busy or self.app.task:
            return
        if self.history and not messagebox.askyesno("新对话", "清空当前发送范围的问答？需要留存可先点“保存记录”。",
                                                  parent=self.app):
            return
        self.history.clear()
        self.checks.pop(self.option.get(), None)
        self.render()
        self.refresh()
        self.fill("")
        self.query.edit_reset()

    def render(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if not self.history:
            self.write("选下方建议或直接输入问题。点“提问”才会发送。", "note")
            if self.kind == "images":
                for i, (path, page) in enumerate(zip(self.images, self.pages), 1):
                    self.write(f"图 {i}  " + self.filename(path) + (f"  第 {page} 页" if page else ""), "note")
            elif self.kind == "parts" and self.app.assembly:
                for i in self.selection[:6]:
                    size = " × ".join(f"{v:g}" for v in self.app.assembly.bodies[i]["size"])
                    self.write(f"实体 {i}   {size} mm", "check")
                if len(self.selection) > 6:
                    self.write(f"另有 {len(self.selection) - 6} 个选中实体。", "note")
            self.text.yview_moveto(0)
        for i, (question, answer) in enumerate(self.history, 1):
            self.write(f"{i}  ·  {question}", "question")
            if i == len(self.history) and self.checks.get(self.option.get()):
                self.write(self.checks[self.option.get()], "check")
            self.write(answer)
        self.text.configure(state="disabled")

    def save_view(self):
        target=filedialog.asksaveasfilename(parent=self.app,title="另存 F3D 视图",initialfile="模型视图.png",
                                          defaultextension=".png",filetypes=[("PNG 图片","*.png")])
        if not target:
            return
        try:
            if Path(target).suffix.lower()!=".png":
                raise ValueError("请使用 .png 扩展名。")
            shutil.copyfile(self.images[0],target)
            self.app.status.set(f"已保存视图    {target}")
        except (OSError,ValueError) as exc:
            self.app.error(f"未能保存视图。{exc}")

    def write(self,text,tag=None,clear=False):
        self.text.config(state="normal")
        if clear:
            self.text.delete("1.0","end")
        self.text.insert("end",text+"\n",tag or "")
        self.text.see("end")
        self.text.config(state="disabled")

    def fill(self,question):
        self.query.delete("1.0","end")
        self.query.insert("1.0",question)
        self.query.focus_set()

    def submit(self,event=None):
        app=self.app
        if not self.images and not self.model:
            app.status.set("请先打开图纸、图片或三维模型。")
            return "break"
        if self.busy:
            if event is None:
                app.cancel_job()
            return "break"
        if app.task:
            app.status.set("请先等待当前任务完成，或取消后再提问。")
            return "break"
        question=self.query.get("1.0","end-1c").strip()
        if not question:
            app.status.set("请写下问题，或选一个常用问题。")
            return "break"
        if len(question)>4000:
            app.status.set("问题较长，请分次提问。")
            return "break"
        scratch = log = None
        try:
            env=app.model_settings.environment()
            scratch=tempfile.TemporaryDirectory(prefix="forma-question-")
            work=Path(scratch.name)
            command=["node", BIN/"forma-f3d.mjs","ask"]
            if app.model_settings.source=="cc" and not env.get("FORMA_AI_COMMAND"):
                command=[sys.executable,BIN/"forma-f3d-cc-switch.py","ask"]
            if self.model:
                if not self.model.is_file():
                    raise ValueError("模型已移动，请重新打开。")
                if self.selection and app.assembly and self.model.resolve() == app.assembly.step.resolve():
                    raise ValueError("请先单独提取所选实体，以免发送整个装配的几何摘要。")
                command.extend(["--base",self.model])
            for image in References.prepare(self.images,work):
                command.extend(["--image",image])
            (work/"question.txt").write_text(self.prompt(question), encoding="utf-8")
            command.extend(["--prompt-file",work/"question.txt","--progress"])
            log=tempfile.TemporaryFile()
            with (work/"progress.log").open("wb") as progress:
                process=subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=progress,
                                         cwd=BIN.parent,start_new_session=True)
        except (OSError,ValueError,Image.DecompressionBombError) as exc:
            if scratch:
                scratch.cleanup()
            if log:
                log.close()
            self.write(f"无法开始读图\n{exc}","note",clear=not self.history)
            return "break"
        self.busy=True
        self.refresh()
        self.pending = True
        app.task=process,log,scratch
        app.cancel.pack(side="right",padx=10)
        app.ai.set_busy(True)
        self.text.tag_remove("sel", "1.0", "end")
        self.write(f"{len(self.history)+1}  ·  {question}", "question", clear=not self.history)
        started=time.monotonic()

        def poll():
            if app.reader is not self or not app.task or app.task[0] is not process:
                return
            seconds=int(time.monotonic()-started)
            messages=(work/"progress.log").read_text(errors="replace").strip().splitlines()
            if process.poll() is None:
                if seconds>385:
                    app.cancel_job()
                    self.write("读图超时，可稍后重试。","note")
                    return
                status = messages[-1][:100] if messages else "正在准备读图"
                app.status.set(f"{status}    {seconds} 秒")
                app.timer=app.after(200,poll)
                return
            log.seek(0)
            result=log.read()
            self.pending = False
            app.finish_job()
            if process.returncode:
                reason="\n".join(messages).split("forma-f3d: ")[-1][:400] or "连接或格式异常，请稍后再试。"
                self.write("读图失败\n"+reason,"note")
                app.status.set("读图失败，问题已保留。")
                return
            try:
                reply = json.loads(result)
                answer = reply["answer"]
                check = local_check(reply.get("measured"))
                if not isinstance(answer,str) or not answer.strip():
                    raise ValueError
            except (KeyError,ValueError,TypeError):
                self.write("未收到可读回答。","note")
                return
            self.history.append((question,answer))
            if check:
                self.checks[self.option.get()] = check
                self.write(check, "check")
            first_line = self.text.index("end-1c")
            self.write(answer)
            self.text.see(first_line)
            if self.query.get("1.0","end-1c").strip()==question:
                self.fill("")
            self.refresh()
            app.status.set("可直接追问。选中文字可复制或带到建模，未选中时使用最新回答。")

        app.timer=app.after(80,poll)
        return "break"

    def finish(self):
        self.busy = False
        if self.pending:
            self.pending = False
            self.write("已停止回答，本次问题不会附在追问中。", "note")
        self.refresh()

    def change_copy_label(self, event=None):
        selected = self.text.tag_ranges("sel")
        self.copy_button.configure(text="复制选段" if selected else "复制回答")
        self.transfer.configure(text="选段建模" if selected else "带到建模")

    def result_text(self):
        if self.text.tag_ranges("sel"):
            return self.text.get("sel.first", "sel.last").strip()
        return self.history[-1][1] if self.history else ""

    def copy(self):
        text = self.result_text()
        if text:
            self.app.clipboard_clear()
            self.app.clipboard_append(text)
            self.app.status.set("已复制选中文字。" if self.text.tag_ranges("sel") else "已复制最新回答。")

    def save_record(self):
        if not self.history:
            return
        name = filedialog.asksaveasfilename(parent=self.app, title="保存当前读图记录",
                                           initialfile=time.strftime("读图记录-%Y%m%d-%H%M%S.txt"),
                                           defaultextension=".txt", filetypes=[("文本记录", "*.txt")])
        if not name:
            return
        lines = ["Forma + F3D  读图记录", self.source.cget("text"), self.context]
        if len(self.images) > 1:
            for i, (path, page) in enumerate(zip(self.images, self.pages), 1):
                lines.append(f"图 {i}  " + self.filename(path) + (f"  第 {page} 页" if page else ""))
        if self.checks.get(self.option.get()):
            lines.append(self.checks[self.option.get()])
        lines.append("AI 的解读仅供参考，尺寸需对照原件核实。")
        for i, (question, answer) in enumerate(self.history, 1):
            lines.extend(("", f"第 {i} 问  {question}", answer))
        try:
            target = Path(name)
            if target.suffix.lower() != ".txt":
                raise ValueError("请使用 .txt 扩展名。")
            with tempfile.TemporaryDirectory(dir=target.parent) as folder:
                staged = Path(folder) / "record.txt"
                staged.write_text("\n".join(lines) + "\n", encoding="utf-8")
                staged.replace(target)
            self.app.status.set(f"已保存 {len(self.history)} 轮问答    {target}")
        except (OSError, ValueError) as exc:
            self.app.error(f"未能保存读图记录。{exc}")

    def to_design(self):
        if self.busy or not self.history or self.app.task:
            return
        text = self.result_text()
        if not text:
            self.app.status.set("请选中要带入的文字。")
            return
        app = self.app
        note = design_note(text, region=self.region, snapshot=bool(self.snapshot), selection=self.selection)
        active_design = app.mode in ("ai", "part")
        if app.assembly and not self.section and (self.snapshot or self.selection):
            self.close()
            app.assembly.selection_note = note
            app.status.set("已带入读图记录。请核对所选部件，再点下方的 AI 按钮。")
            return
        if self.differences and app.comparison:
            self.close()
            app.comparison.back()
        if self.region or self.section or getattr(app,"pair",None) or len(self.images) < len(self.all_images):
            # Replacing the reference also removes any previously attached images.
            if not app.set_reference(self.images[0], new=True):
                return
        elif active_design:
            if app.mode == "part":
                app.ask_part_ai()
            else:
                app.show_ai()
        elif self.is_step or (self.snapshot and not self.mesh_panel and self.snapshot.suffix.lower() in (".step", ".stp")):
            if app.reader is self:
                self.close()
            app.inspect_source(self.model or self.snapshot, "edit", selection=note)
            return
        elif self.model:
            self.close()
            app.inspect_source(self.model, "reference", selection=note)
            return
        elif self.images:
            app.show_ai(self.images[0])
        if app.mode == "ai" and app.reader is not self:
            app.prompt.insert("1.0", note + "\n")
            app.prompt.mark_set("insert", "end-1c")
            app.prompt.see("end")
            app.status.set("已带入读图记录。请核对参考图、尺寸与要求后再点生成。")

    def close(self, restore=True):
        app = self.app
        if self.busy:
            app.cancel_job()
        if self.region:
            app.picture.select()
        self.destroy()
        app.reader = None
        if not restore:
            return
        if self.actions is None:
            app.side.pack_forget()
        else:
            width = 354 if app.assembly else 330 if app.comparison or self.mesh_panel else 322 if app.mode == "ai" else 298
            app.side.configure(width=round(width * app.scale_ui))
            self.actions.pack(fill="both", expand=True)
        app.status.set("已退出读图问答。")
