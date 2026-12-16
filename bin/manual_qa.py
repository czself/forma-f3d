"""PDF 资料问答。先本机找页，再由用户指定摘录，按原文和页号核验引用。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from queue import SimpleQueue
import re
from threading import Event
import tkinter as tk
from tkinter import filedialog, ttk

from geometry_job import Job
from manual_qa_client import command,prepare,verify
from manual_qa_data import (MAX_CHOICES,MAX_FILES,MAX_QUESTION,Results,
                            pdf_path,search)
from properties_panel import center_window,tree

BLUE="#115dbf"
INK="#142941"
MUTED="#516983"
WARM="#98500b"
BIN=Path(__file__).resolve().parent


def open_dialog(app,paths=(),*,page=None):
    """新的指定来源单独开窗，不合并先前查过的资料。"""
    if isinstance(paths,(str,Path)):
        paths=[paths]
    paths=list(paths or ())
    current=getattr(app,"manual_qa_window",None)
    if not paths and current and current.winfo_exists():
        current.lift()
        current.entry.focus_set()
        return current
    dialog=app.manual_qa_window=ManualDialog(app,paths or (),page)
    return dialog


def textbox(parent):
    frame=ttk.Frame(parent)
    frame.pack(fill="both",expand=True)
    text=tk.Text(frame,font=("Sans",11),height=3,width=1,wrap="char",bg="#fbfdff",
                 fg=INK,relief="flat",borderwidth=0,padx=13,pady=12,spacing2=4,
                 selectbackground="#c9e2ff",selectforeground=INK,exportselection=False)
    text.tag_configure("title",foreground=BLUE,font=("Sans",10,"bold"),spacing3=5)
    text.tag_configure("note",foreground=MUTED,font=("Sans",10),spacing3=5)
    text.tag_configure("quote",foreground=MUTED,font=("Sans",10),background="#eef5ff",
                       lmargin1=8,lmargin2=8,rmargin=6,spacing1=6,spacing3=6)
    text.tag_configure("warning",foreground=WARM,font=("Sans",10))
    scroll=ttk.Scrollbar(frame,command=text.yview)
    text.configure(yscrollcommand=scroll.set,state="disabled")
    scroll.pack(side="right",fill="y")
    text.pack(side="left",fill="both",expand=True)
    return text


def change(text,parts):
    text.configure(state="normal")
    text.delete("1.0","end")
    for line,tag in parts:
        text.insert("end",line,tag)
    text.configure(state="disabled")
    text.yview_moveto(0)


class ManualDialog(tk.Toplevel):
    def __init__(self,app,paths,page):
        super().__init__(app)
        self.withdraw()
        self.title("资料问答    ·    Forma + F3D")
        self.transient(app)
        self.app=app
        self.scale=app.scale_ui
        center_window(self,app,1050,704)
        self.minsize(min(round(784*self.scale),app.winfo_screenwidth()-46),
                     min(round(496*self.scale),app.winfo_screenheight()-104))
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="manual-search")
        self.future=self.stop=self.timer=None
        self.job=Job(self,self.answered,self.failed)
        self.pending=()
        self.hits=[]
        self.files=[]
        self.choices=set()
        self.segments={}
        self.showing=None
        self.notes=[]
        self.question=tk.StringVar(self)
        self.summary=tk.StringVar(self)
        self.note=tk.StringVar(self)
        self.scope=tk.StringVar(self)
        self.number=tk.StringVar(self)
        self.send_text=tk.StringVar(self)
        self.cleaned=False
        self.protocol("WM_DELETE_WINDOW",self.destroy)
        self.bind("<Destroy>",self.cleanup,add="+")
        self.bind("<Escape>",lambda _:self.cancel() if self.busy() else self.destroy())
        self.bind("<Control-f>",self.focus_search)
        self.build()
        from transfer import dialog_drop
        self.can_drop=dialog_drop(self,self.drop,self,self.table,self.filebox,self.book)
        self.trace_id=self.question.trace_add("write",self.question_changed)
        self.first_ok=False
        self.add_files(paths)
        self.update_buttons()
        self.deiconify()
        self.entry.focus_set()
        if self.files and page is not None and paths and self.first_ok:
            self.filebox.current(1)
            self.number.set(str(page))
            self.from_page()

    def build(self):
        box=ttk.Frame(self,padding=(16,12))
        box.pack(fill="both",expand=True)
        top=ttk.Frame(box)
        top.pack(fill="x")
        ttk.Label(top,text="资料问答",style="Heading.TLabel").pack(side="left")
        ttk.Label(top,text="先在本机找原文，确认摘录再提问",foreground=MUTED).pack(side="left",padx=12)
        ttk.Button(top,text="关闭",width=-4,command=self.destroy).pack(side="right")
        self.cancel_btn=ttk.Button(top,text="取消任务",width=-5,command=self.cancel)
        self.cancel_btn.pack(side="right",padx=(0,6))
        self.example_btn=ttk.Button(top,text="试用示例",width=-5,command=self.example)
        self.example_btn.pack(side="right",padx=(0,6))

        source=ttk.Frame(box)
        source.pack(fill="x",pady=(10,5))
        self.add_btn=ttk.Button(source,text="添加 PDF",command=self.choose,width=-6)
        self.add_btn.pack(side="left")
        self.filebox=ttk.Combobox(source,textvariable=self.scope,state="readonly",width=9)
        self.filebox.pack(side="left",fill="x",expand=True,padx=6)
        self.filebox.bind("<<ComboboxSelected>>",self.filter_changed)
        self.remove_btn=ttk.Button(source,text="移出列表",command=self.remove,width=-5)
        self.remove_btn.pack(side="left",padx=(0,12))
        ttk.Label(source,text="页码",foreground=MUTED).pack(side="left")
        self.pageentry=ttk.Entry(source,textvariable=self.number,width=6,justify="center")
        self.pageentry.pack(side="left",padx=6)
        self.pageentry.bind("<Return>",lambda _:self.from_page())
        self.page_btn=ttk.Button(source,text="提取此页",command=self.from_page,width=-5)
        self.page_btn.pack(side="left")
        row=ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row,text="问题或关键词",foreground=INK).pack(side="left",padx=(0,9))
        self.entry=ttk.Entry(row,textvariable=self.question,width=10)
        self.entry.pack(side="left",expand=True,fill="x",padx=(0,6))
        self.entry.bind("<Return>",lambda _:self.begin())
        self.go=ttk.Button(row,text="本机查找    ↵",style="Primary.TButton",command=self.begin,width=-7)
        self.go.pack(side="left")

        bottom=ttk.Frame(box)
        bottom.pack(side="bottom",fill="x",pady=(8,0))
        self.submit=ttk.Button(bottom,text="发送给 AI",style="Primary.TButton",width=-7,command=self.send)
        self.submit.pack(side="right")
        self.review=ttk.Button(bottom,textvariable=self.send_text,command=self.preview,width=-8)
        self.review.pack(side="right",padx=(5,6))
        self.model=ttk.Label(bottom,text=self.app.model_settings.label(),foreground=BLUE)
        self.model.pack(side="left")
        self.model.bind("<Map>",lambda _:self.model.configure(text=self.app.model_settings.label()))
        ttk.Label(bottom,text="只发送问题和勾选的文字，PDF 文件留在本机。",width=1,
                  foreground=MUTED).pack(side="left",padx=(10,0),fill="x",expand=True)
        self.notice=ttk.Label(box,textvariable=self.note,foreground=MUTED,width=1,anchor="w")
        self.notice.pack(fill="x",side="bottom",pady=(6,0))

        columns=ttk.Frame(box)
        columns.pack(fill="both",expand=True,pady=(10,0))
        columns.columnconfigure(0,weight=42,uniform="pane")
        columns.columnconfigure(1,weight=58,uniform="pane")
        columns.rowconfigure(0,weight=1)
        left=ttk.Frame(columns)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,10))
        header=ttk.Frame(left)
        header.pack(fill="x",pady=(0,5))
        self.info_btn=ttk.Button(header,text="读取提示",width=-4,command=self.details)
        self.info_btn.pack(side="right")
        ttk.Label(header,textvariable=self.summary,foreground=BLUE,width=1).pack(side="left",fill="x",expand=True)
        call=ttk.Frame(left)
        call.pack(side="bottom",fill="x",pady=(7,0))
        self.open_btn=ttk.Button(call,text="查看原页",width=-4,command=self.view_current)
        self.open_btn.pack(side="left")
        self.tick_btn=ttk.Button(call,text="勾选此页",width=-5,command=self.toggle)
        self.tick_btn.pack(side="left",padx=5)
        self.clear_btn=ttk.Button(call,text="全不选",width=-3,command=self.deselect)
        self.clear_btn.pack(side="right")
        self.table=tree(left,[("chosen","发送",48),("file","文件",215),("page","页码",58)],self.scale)
        self.table.configure(selectmode="browse",height=4)
        for key in ("chosen","page"):
            self.table.column(key,stretch=False,anchor="center")
            self.table.heading(key,anchor="center")
        self.table.bind("<<TreeviewSelect>>",self.active)
        self.table.bind("<Button-1>",self.check_click)
        self.table.bind("<ButtonRelease-1>",self.reopen)
        self.table.bind("<Double-1>",self.double_click)
        self.table.bind("<Return>",lambda _:self.view_current())
        self.table.bind("<space>",lambda _:self.toggle())

        self.book=ttk.Notebook(columns)
        self.book.grid(row=0,column=1,sticky="nsew")
        self.texts=[]
        for title in ("本机摘录","发送预览","AI 回答"):
            frame=ttk.Frame(self.book,padding=5)
            self.book.add(frame,text=title)
            self.texts.append(textbox(frame))
        self.excerpt,self.preview_box,self.answer=self.texts
        self.book.bind("<<NotebookTabChanged>>",self.tab)
        tools=ttk.Frame(self.excerpt.master)
        tools.pack(side="bottom",fill="x",before=self.excerpt.master.winfo_children()[1],pady=(4,0))
        self.trim_btn=ttk.Button(tools,text="只用选段",command=self.trim,width=-4)
        self.trim_btn.pack(side="left")
        self.reset_btn=ttk.Button(tools,text="恢复摘录",command=self.restore,width=-4)
        self.reset_btn.pack(side="left",padx=(4,0))
        self.scope_label=ttk.Label(tools,text="",width=1,foreground=BLUE,anchor="e")
        self.scope_label.pack(side="right",fill="x",expand=True)
        self.copy_btn=ttk.Button(self.answer.master,text="复制回答和出处",width=-10,command=self.copy)
        self.copy_btn.pack(side="bottom",fill="x",before=self.answer.master.winfo_children()[1])
        self.copy_btn.configure(state="disabled")

    def focus_search(self,event=None):
        self.entry.focus_set()
        self.entry.selection_range(0,"end")
        return "break"

    def busy(self):
        return self.future is not None or self.job.proc is not None

    def update_buttons(self):
        busy=self.busy()
        have=bool(self.files)
        one=self.filebox.current()>0 or len(self.files)==1
        def enable(button,flag):
            button.configure(state="normal" if flag else "disabled")
        self.filebox.configure(state="readonly" if have and not busy else "disabled")
        enable(self.entry,not busy)
        enable(self.add_btn,not busy and len(self.files)<MAX_FILES)
        enable(self.example_btn,not busy and not self.files)
        enable(self.cancel_btn,busy)
        enable(self.remove_btn,not busy and one)
        enable(self.pageentry,not busy and one)
        enable(self.page_btn,not busy and one)
        enable(self.go,not busy and have)
        enable(self.open_btn,self.current() is not None and not busy)
        enable(self.info_btn,not busy and bool(self.notes))
        enable(self.clear_btn,not busy and bool(self.choices))
        enable(self.tick_btn,not busy and self.current() is not None)
        enable(self.trim_btn,not busy and self.showing is not None)
        enable(self.reset_btn,not busy and self.showing in self.segments)
        self.scope_label.configure(text="" if self.showing is None else
             "只发选段" if self.showing in self.segments and self.showing in self.choices else
             "已勾选整段" if self.showing in self.choices else "未勾选")
        enable(self.review,not busy and bool(self.choices))
        enable(self.submit,not busy and bool(self.choices))
        self.tick_btn.configure(text="取消勾选" if self.current() in self.choices else "勾选此页")
        self.send_text.set(f"预览发送  {len(self.choices)} / {MAX_CHOICES}")

    def status(self,line,warn=False):
        self.note.set(line)
        self.notice.configure(foreground=WARM if warn else MUTED)

    def clear(self):
        self.table.delete(*self.table.get_children())
        self.summary.set("还没有查找结果")
        self.hits=[]
        self.choices.clear()
        self.segments.clear()
        self.showing=None
        self.notes=[]
        self.clear_answer()
        change(self.preview_box,[("勾选后，可在这里核对准备发送的问题和摘录。","note")])
        change(self.excerpt,[
            ("在本机查资料\n\n","title"),
            ("1    选择 PDF，可同时查多份资料。\n\n",""),
            ("2    输入问题、型号或关键词，按回车查找。\n\n",""),
            ("3    单击查看摘录，双击打开原页。\n\n",""),
            ("已有具体页码时，选一份 PDF，填页码后点“提取此页”。","note"),
        ])
        self.book.select(0)
        start="点“添加 PDF”或拖入文件" if self.can_drop else "点“添加 PDF”选择文件"
        self.status("已加载资料。按回车只在本机查找文字。" if self.files else
                    start+"，最多 12 份。也可以点“试用示例”，只在本机查找。")
        self.update_buttons()

    def clear_answer(self):
        change(self.answer,[("发送后，回答和对应原文会显示在这里。","note")])
        self.copy_btn.configure(state="disabled")

    def name(self,path):
        if sum(p.name==path.name for p in self.files)>1:
            return f"{path.name}    ({self.files.index(path)+1})"
        return path.name

    def drop(self,value):
        if self.busy():
            self.status("请等当前任务完成，再拖入 PDF。",True)
            return "refuse_drop"
        from transfer import dropped_paths
        try:
            paths=list(dict.fromkeys(pdf_path(p) for p in dropped_paths(self,value,limit=MAX_FILES)))
            if len(set(paths).union(self.files))>MAX_FILES:
                raise ValueError
        except (ValueError,OSError):
            self.status(f"请拖入本机 PDF，最多 {MAX_FILES} 份，每份不超过 200 MiB。",True)
            return "refuse_drop"
        if all(p in self.files for p in paths):
            self.status("已在资料列表中，保留当前结果。")
        else:
            self.add_files(paths)
        return "copy"

    def example(self):
        # Do not mix the synthetic example with the user's own collection.
        if self.files or self.busy():
            return
        self.add_files([Path(__file__).resolve().parents[1]/"docs/示例/09-温室记录手册.pdf"])
        if self.files:
            self.question.set("温室的记录周期是多少秒？")
            self.begin()

    def choose(self):
        paths=filedialog.askopenfilenames(parent=self,title="添加 PDF 资料，可多选",
                     filetypes=[("PDF 资料","*.pdf *.PDF"),("全部文件","*")])
        if paths:
            self.add_files(paths)

    def add_files(self,paths):
        skipped=0
        for index,value in enumerate(paths):
            try:
                p=pdf_path(value)
            except (TypeError,OSError,ValueError):
                skipped+=1
                continue
            if not index:
                self.first_ok=True
            if p in self.files:
                continue
            if len(self.files)>=MAX_FILES:
                skipped+=1
            else:
                self.files.append(p)
        labels=[self.name(p) for p in self.files]
        self.filebox.configure(values=[f"全部资料（{len(self.files)} 份）" if labels else "还没有添加 PDF",*labels])
        self.filebox.current(1 if len(labels)==1 else 0)
        self.filter_changed()
        if skipped:
            self.status(f"已跳过 {skipped} 份。最多可选 12 份，每份应是 200 MiB 以内的本机 PDF。",True)

    def remove(self):
        if self.busy() or not self.files:
            return
        index=self.filebox.current()
        if index>0 or len(self.files)==1:
            self.files.pop(max(0,index-1))
            self.add_files(())

    def filter_changed(self,event=None):
        self.number.set("")
        self.clear()

    def selected_files(self):
        index=self.filebox.current()
        return [self.files[index-1]] if index>0 else list(self.files)

    def from_page(self):
        page=self.number.get().strip()
        if not re.fullmatch(r"[1-9][0-9]{0,6}",page) or len(self.selected_files())!=1:
            self.status("请先选一份 PDF，再填入有效的页码。",True)
            return
        self.begin(int(page))

    def begin(self,page=None):
        if self.busy():
            return
        question=self.question.get().strip()
        paths=self.selected_files()
        if not paths:
            self.status("请先点“添加 PDF”。",True)
            return
        if (not question and page is None) or len(question)>MAX_QUESTION:
            self.status(f"请输入 1 至 {MAX_QUESTION} 字的问题或关键词。",True)
            return
        self.clear()
        self.status("正在本机读取文字层，未发送内容。")
        self.summary.set("正在检索…")
        stop=self.stop=Event()
        progress=self.progress=SimpleQueue()
        self.future=self.pool.submit(search,paths,question,stop=stop,page=page,
                    progress=lambda i,n,first,last:progress.put((i,n,first,last)))
        self.update_buttons()
        self.timer=self.after(50,self.poll)

    def poll(self):
        self.timer=None
        future=self.future
        if not future.done():
            while not self.progress.empty():
                i,n,a,b=self.progress.get()
                self.summary.set(f"文档 {i}/{n}    第 {a}–{b} 页")
            self.timer=self.after(80,self.poll)
            return
        self.future=self.stop=None
        try:
            result=future.result()
        except InterruptedError:
            self.status("已停止本机检索。")
        except (ValueError,OSError,RuntimeError) as exc:
            self.summary.set("未完成检索")
            self.status(str(exc) if isinstance(exc,ValueError) else "无法读取文件，请重新选择。",True)
        else:
            self.show(result)
        self.update_buttons()

    def show(self,result: Results):
        self.hits=result.hits
        self.notes=result.details()
        self.summary.set(f"匹配 {len(self.hits)} 页    已查 {result.pages} 页")
        if not self.hits:
            reason="没有匹配的文字，请试试更短的关键词。"
            if result.blanks and result.blanks==result.pages:
                reason="没有可检索文字。扫描图可以在看图页使用“框选读图”。"
            elif not result.pages:
                reason="未读到有效页面，请核对 PDF 或页码。"
            change(self.excerpt,[(reason+"\n\n","title"),*[(line+"\n","warning") for line in self.notes]])
            self.status(reason,True)
            return
        self.choices.add(0)
        for i,item in enumerate(self.hits):
            self.table.insert("","end",iid=str(i),values=("☑" if not i else "☐",self.name(item.path),item.page))
        self.table.selection_set("0")
        self.table.focus("0")
        self.active()
        self.status(("有读取提示。"+self.notes[0]) if self.notes else
                    "已勾选首条。点“发送”列增减摘录，双击打开原页。",bool(self.notes))
        self.rebuild_preview()

    def details(self):
        if self.notes:
            change(self.excerpt,[("读取提示\n\n","title"),*[(line+"\n\n","warning") for line in self.notes]])
            self.book.select(0)
            self.showing=None
            self.update_buttons()

    def current(self):
        rows=self.table.selection()
        if rows and int(rows[0])<len(self.hits):
            return int(rows[0])
        return None

    def active(self,event=None):
        i=self.current()
        if i is None:
            return
        e=self.hits[i]
        self.showing=i
        heading=f"{self.name(e.path)}    第 {e.page} 页\n"
        if self.name(e.path)!=e.path.name:
            heading+=str(e.path.parent)+"\n"
        body=self.segments.get(i,e.text)
        note="当前仅展示准备发送的选段，可恢复整段。\n" if i in self.segments else (
             "当前页较长，仅列出部分内容，请查看原页核对。\n" if e.cropped else "")
        change(self.excerpt,[(heading,"title"),(note,"note"),("\n",""),(body,"body")])
        self.book.select(0)
        if i not in self.choices and not self.busy():
            self.status("正在查看未勾选的摘录。点“勾选此页”把它加入发送范围。")
        elif not self.busy() and not self.notes:
            self.status("可拖选正文，点“只用选段”缩小发送范围。双击左侧条目可打开原页。")
        self.update_buttons()

    def trim(self):
        i=self.showing
        if i is None or self.busy():
            return
        if i not in self.choices and len(self.choices)>=MAX_CHOICES:
            self.status("已勾选 6 条，请先取消其中一条。",True)
            return
        selected=self.excerpt.tag_ranges("sel")
        body=self.excerpt.tag_ranges("body")
        if len(selected)!=2 or len(body)!=2 or self.excerpt.compare(selected[0],"<",body[0]) or self.excerpt.compare(selected[1],">",body[1]):
            self.status("请在右侧正文中拖选一段文字，不要选文件名或页码。",True)
            return
        text=self.excerpt.get(*selected).strip()
        if len(text)<3 or text not in self.hits[i].text:
            self.status("请从正文中连续选择至少三个字符。",True)
            return
        self.segments[i]=text
        self.choices.add(i)
        self.table.set(str(i),"chosen","☑")
        self.active()
        self.rebuild_preview()
        self.status("这一页只会发送选中的文字。其他已勾选项保留，请先点“预览发送”核对。")

    def restore(self):
        if self.showing is not None and not self.busy():
            self.segments.pop(self.showing,None)
            self.active()
            self.rebuild_preview()
            self.status("已恢复这一页的摘录。")

    def check_click(self,event):
        row=self.table.identify_row(event.y)
        if row and self.table.identify_column(event.x)=="#1":
            self.table.selection_set(row)
            self.table.focus(row)
            self.toggle()
            return "break"

    def reopen(self,event):
        if self.showing is None and self.table.identify_row(event.y):
            self.active()

    def double_click(self,event):
        row=self.table.identify_row(event.y)
        if row and self.table.identify_column(event.x)!="#1":
            self.table.selection_set(row)
            self.view_current()
        return "break"

    def toggle(self):
        i=self.current()
        if self.busy() or i is None:
            return "break"
        if i in self.choices:
            self.choices.remove(i)
        elif len(self.choices)>=MAX_CHOICES:
            self.status(f"最多勾选 {MAX_CHOICES} 条，请先取消其中一条。",True)
            return "break"
        else:
            self.choices.add(i)
        self.table.set(str(i),"chosen","☑" if i in self.choices else "☐")
        self.update_buttons()
        self.rebuild_preview()
        self.status("勾选已更新。只有点击“发送给 AI”才会提交。")
        return "break"

    def deselect(self):
        if self.busy():
            return
        for i in self.choices:
            self.table.set(str(i),"chosen","☐")
        self.choices.clear()
        self.update_buttons()
        self.rebuild_preview()
        self.status("已取消全部勾选。")

    def view_current(self):
        i=self.current()
        if i is not None:
            self.open(self.hits[i])

    def open(self,source):
        try:
            source.check()
            self.app.open_document_page(source.path,source.page)
        except (ValueError,OSError) as exc:
            self.status(str(exc) if isinstance(exc,ValueError) else "无法打开原页。",True)

    def checked(self):
        return [replace(self.hits[i],text=self.segments[i]) if i in self.segments else self.hits[i]
                for i in sorted(self.choices)]

    def question_changed(self,*_):
        if self.book.index("current")==1:
            self.rebuild_preview()

    def rebuild_preview(self):
        parts=[("问题\n","title"),((self.question.get().strip() or "还未填写问题")+"\n\n","")]
        if not self.choices:
            parts.append(("请先勾选左边的摘录。","note"))
        for i,item in enumerate(self.checked(),1):
            parts.extend([(f"[{i}]  {self.name(item.path)}    第 {item.page} 页\n","title"),(item.text+"\n\n","")])
        parts.append(("只发送问题、摘录序号和正文。上面的文件名和页码仅供本机核对。","note"))
        change(self.preview_box,parts)

    def preview(self):
        self.rebuild_preview()
        self.book.select(1)

    def tab(self,event=None):
        if self.book.index("current")==1:
            self.rebuild_preview()

    def send(self):
        if self.busy():
            return
        sources=self.checked()
        if self.model.cget("text")!=self.app.model_settings.label():
            self.model.configure(text=self.app.model_settings.label())
            self.preview()
            self.status("当前模型已切换。请核对模型和摘录，再点“发送给 AI”。",True)
            return
        if self.book.index("current")!=1 and (self.current() not in self.choices or len(sources)>1):
            self.preview()
            self.status("请核对勾选的摘录，确认后再点“发送给 AI”。",True)
            return
        question=self.question.get().strip()
        try:
            data=prepare(question,sources)
            args,settings=command(self.app.model_settings)
            self.model.configure(text=self.app.model_settings.label())
            self.pending=(question,sources)
            self.job.run(args,data,env=settings,cwd=BIN.parent,timeout=190,online=True)
        except (OSError,ValueError) as exc:
            self.pending=()
            self.status(str(exc) if isinstance(exc,ValueError) else "无法启动 AI，请检查运行环境。",True)
            return
        self.clear_answer()
        self.preview()
        self.status(f"已提交 {len(sources)} 条摘录，正在等待回答。")
        self.update_buttons()

    def answered(self,raw):
        question,sources=self.pending
        try:
            citations=verify(raw,sources)
        except ValueError as exc:
            self.failed(str(exc))
            return
        self.pending=()
        parts=[(question+"\n\n","title")]
        if not citations:
            self.failed("所选摘录中没有足够依据。请尝试其他页面或换个问题。")
            return
        for c in citations:
            item=sources[c.source-1]
            tag=f"source{c.source}"
            self.answer.tag_configure(tag,foreground=BLUE,underline=True,spacing1=4,spacing3=8)
            self.answer.tag_bind(tag,"<Button-1>",lambda _,e=item:self.open(e))
            self.answer.tag_bind(tag,"<Enter>",lambda _:self.answer.configure(cursor="hand2"))
            self.answer.tag_bind(tag,"<Leave>",lambda _:self.answer.configure(cursor="xterm"))
            parts.extend([(c.text+"\n",""),("“"+c.quote+"”\n","quote"),
                          (f"[{c.source}]  {self.name(item.path)}    第 {item.page} 页",tag),("\n\n","")])
        parts.append(("已核对摘录中的引文。结论、单位和适用条件请回原页确认。","note"))
        change(self.answer,parts)
        self.copy_btn.configure(state="normal")
        self.book.select(2)
        self.status("点蓝色出处查看原页。已核对引文和来源编号，结论仍需复核。")
        self.update_buttons()

    def failed(self,message):
        self.pending=()
        if "方案" in message:
            message="未取得 AI 回答，请检查模型设置和网络。"
        elif "超时" in message:
            message="回答超时，请稍后再试。"
        change(self.answer,[(message,"warning")])
        self.book.select(2)
        self.status(message,True)
        self.update_buttons()

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.answer.get("1.0","end-1c"))
        self.status("已复制回答、引文与出处。")

    def cancel(self):
        if self.stop:
            self.stop.set()
            self.summary.set("已停止")
            self.future=self.stop=None
            if self.timer:
                self.after_cancel(self.timer)
                self.timer=None
            self.status("已取消本机查找。")
        elif self.job.proc:
            self.job.stop()
            self.pending=()
            self.status("已停止等待。已经发送的内容无法撤回。")
        self.update_buttons()

    def cleanup(self,event):
        if event.widget is not self or self.cleaned:
            return
        self.cleaned=True
        self.question.trace_remove("write",self.trace_id)
        if self.stop:
            self.stop.set()
        if self.timer:
            self.after_cancel(self.timer)
            self.timer=None
        self.pool.shutdown(wait=False,cancel_futures=True)
        self.job.stop()
        if getattr(self.app,"manual_qa_window",None) is self:
            self.app.manual_qa_window=None
