"""选中记录的只读问答。预览和实际请求使用同一份纯文字。"""
from dataclasses import dataclass
import re
import tkinter as tk
from tkinter import ttk

from geometry_job import Job
from manual_qa import change,textbox
from manual_qa_client import BIN,command,prepare,verify
from manual_qa_data import MAX_CHOICES,MAX_SNIPPET,plain
from properties_panel import center_window


@dataclass(frozen=True)
class Record:
    text: str
    fresh: object

    def check(self):
        if not self.fresh():
            raise ValueError("原件或计算条件已变化，请关闭问答并重新检查。")


def value_text(value):
    text=plain(str(value))
    if re.search(r"(?:[a-zA-Z]:[\\/]|\\\\|(?:^|\s)/(?:[^/\s]+/)+|file://|https?://)",text):
        return "（路径省略）"
    return text


def selected_rows(owner,title,labels,rows):
    if not rows or len(rows)>MAX_CHOICES:
        owner.status.set(f"请选择 1 至 {MAX_CHOICES} 行记录，可按 Ctrl 多选。")
        return
    if not owner.fresh():
        return
    values=[]
    for row in rows:
        fields=[f"{k} {value_text(v)}" for k,v in zip(labels,row) if v not in ("",None)]
        values.append(f"{title}。"+"，".join(fields)+"。")
    if any(len(s)>MAX_SNIPPET for s in values):
        owner.status.set("所选记录有过长字段，请改选简短记录。")
        return
    return Questions(owner,title,values,owner.fresh,"请用简单中文逐条说明这些记录，保留原文数值、单位和配置。")


class Questions(tk.Toplevel):
    def __init__(self,owner,title,items,fresh,question):
        super().__init__(owner)
        self.owner=owner
        self.app=owner.app
        self.previous=self.grab_current()
        self.records=[Record(text,fresh) for text in items]
        self.job=Job(self,self.done,self.failed)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.bind("<Destroy>",self.destroyed)
        self.transient(owner)
        self.title("问 AI    ·    "+title)
        center_window(self,self.app,830,620)
        body=ttk.Frame(self,padding=14)
        body.pack(fill="both",expand=True)
        headline=ttk.Frame(body)
        headline.pack(fill="x",pady=(0,8))
        ttk.Label(headline,text=title+"    ·    问 AI",style="Heading.TLabel").pack(side="left")
        ttk.Button(headline,text="关闭",width=-4,command=self.close).pack(side="right")
        self.model=ttk.Label(headline,text=self.app.model_settings.label(),foreground="#255381")
        self.model.pack(side="right",padx=12)
        self.note=tk.StringVar(value="先核对文字，点击发送才会请求模型。模型文件和截图留在本机。")
        ttk.Label(body,textvariable=self.note,foreground="#17519b",width=8).pack(side="bottom",fill="x",pady=(10,0))
        row=ttk.Frame(body)
        row.pack(side="bottom",fill="x",pady=(10,0))
        self.send_button=ttk.Button(row,text="发送给 AI",command=self.send,style="Primary.TButton")
        self.send_button.pack(side="right")
        self.copy_button=ttk.Button(row,text="复制回答",command=self.copy,state="disabled")
        self.copy_button.pack(side="right",padx=6)
        self.question=tk.StringVar(value=question)
        self.entry=ttk.Entry(row,textvariable=self.question)
        self.entry.pack(fill="x",expand=True)
        self.entry.bind("<Control-Return>",lambda _:self.send())
        ttk.Label(body,text="发送预览    ·    仅下列记录和你的问题",foreground="#385575").pack(anchor="w",pady=5)
        above=ttk.Frame(body)
        above.pack(fill="both",expand=True)
        self.preview=textbox(above)
        self.preview.configure(height=7)
        change(self.preview,[(f"{i}   {item.text}\n\n","") for i,item in enumerate(self.records,1)])
        ttk.Label(body,text="回答与引用    ·    可按编号核对上方原文",foreground="#385575").pack(anchor="w",pady=6)
        below=ttk.Frame(body)
        below.pack(fill="both",expand=True)
        self.answer=textbox(below)
        self.answer.configure(height=7)
        change(self.answer,[("只按选定记录回答。文字未提到的内容，需要回到原件核对。","note")])
        self.grab_set()
        self.entry.focus_set()
        self.entry.selection_range(0,"end")

    def send(self):
        if self.job.proc:
            self.job.stop()
            self.failed("已停止等待回答。")
            return
        if self.model.cget("text")!=self.app.model_settings.label():
            self.model.configure(text=self.app.model_settings.label())
            self.note.set("已切换模型，请核对后再发送。")
            return
        try:
            data=prepare(self.question.get(),self.records)
            args,env=command(self.app.model_settings)
            self.job.run(args,data,timeout=190,env=env,cwd=BIN.parent,online=True)
        except (OSError,ValueError) as exc:
            return self.failed(str(exc) if isinstance(exc,ValueError) else "模型服务未启动。")
        self.send_button.configure(text="停止等待")
        self.entry.state(["disabled"])
        self.copy_button.state(["disabled"])
        self.note.set("正在等待回答…")
        change(self.answer,[])

    def done(self,text):
        self.entry.state(["!disabled"])
        self.send_button.configure(text="发送给 AI")
        try:
            answers=verify(text,self.records)
        except (ValueError,OSError) as exc:
            return self.failed(str(exc) if isinstance(exc,ValueError) else "无法核对记录，请重新打开。")
        if not answers:
            return self.failed("所选记录没有足够依据。请换个问题或补选记录。")
        parts=[]
        for answer in answers:
            parts.extend([(f"{answer.text}\n","title"),(f"记录 {answer.source}    {answer.quote}\n\n","quote")])
        change(self.answer,parts)
        self.copy_button.state(["!disabled"])
        self.note.set("引文和数字已在记录中找到。含义、单位和适用条件请对照原件核实。")

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.answer.get("1.0","end-1c").strip())
        self.note.set("已复制回答和引文。")

    def failed(self,reason):
        self.send_button.configure(text="发送给 AI")
        self.entry.state(["!disabled"])
        self.copy_button.state(["disabled"])
        change(self.answer,[(reason,"warning")])
        self.note.set("未得到可核对的回答。")

    def destroyed(self,event):
        if event.widget is self:
            self.job.stop()

    def close(self):
        self.job.stop()
        self.destroy()
        if self.previous and self.previous.winfo_exists():
            self.previous.grab_set()
