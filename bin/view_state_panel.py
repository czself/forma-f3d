"""部件查看器中的命名视图管理窗口。相机由 VTK 子进程读取和恢复。"""
from datetime import datetime
from pathlib import Path
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from properties_panel import center_window
from view_state import MAX_VIEWS, STALE, ViewStore, name_of


def describe(state):
    parts=[f"显示 {len(state['visible'])} 件"]
    if state["selected"]:
        parts.append(f"选中 {len(state['selected'])} 件")
    if state["axis"]:
        parts.append(f"{state['axis']} 剖切 {state['ratio']:.0%}"+(" 反向" if state["reverse"] else ""))
    elif state["amount"]:
        parts.append(f"爆炸 {state['amount']:.0%}")
    if state["ghost"]:
        parts.append("淡化")
    if state["edge"]:
        parts.append("边线")
    parts.append("正交" if state["camera"]["parallel"] else "透视")
    return "   ".join(parts)


class NamedViews:
    def __init__(self,owner,source,mode):
        self.owner=owner
        self.app=owner.app
        self.dialog=None
        self.binding=self.app.bind("<F8>",self.open,add="+")
        self.store=None
        self.error=""
        try:
            if Path(source).is_relative_to(self.app.reference_dir.name):
                raise ValueError("当前是临时模型。请另存为 STEP 并重新打开，再保存命名视图。")
            self.store=ViewStore(source,mode,*owner.view_geometry())
        except (ValueError,OSError,RecursionError,RuntimeError) as exc:
            self.error=str(exc)

    def open(self,event=None):
        if self.dialog:
            self.dialog.lift()
            return "break"
        app=self.app
        if not self.store:
            app.status.set(self.error or "当前模型无法使用命名视图。")
        elif app.reader or app.task or self.owner.waiting or getattr(getattr(self.owner,"panel",None),"proc",None):
            app.status.set("请先完成当前任务或关闭问答，再使用命名视图。")
        elif self.owner.closed or not self.owner.window:
            app.status.set("请等部件视图准备好再试。")
        elif not app.grab_current():
            self.dialog=ViewDialog(self)
        return "break"

    def received(self,data):
        if "camera" in data or "restored" in data:
            if self.dialog:
                self.dialog.receive(data)
            return "camera" in data
        if self.dialog and ("picked" in data or "key" in data):
            return True
        if data.get("key")=="F9":
            self.app.ui.toggle_mode()
            return True
        if data.get("key")=="F8":
            self.open()
            return True
        return False

    def shutdown(self):
        if self.binding:
            self.app.unbind("<F8>",self.binding)
            self.binding=None
        if self.dialog:
            self.dialog.dismiss()


class ViewDialog(tk.Toplevel):
    def __init__(self,views):
        super().__init__(views.app)
        self.views=views
        self.owner=views.owner
        self.store=views.store
        self.rows={}
        self.pending=self.timer=None
        self.title("命名视图    ·    Forma + F3D")
        self.transient(views.app)
        center_window(self,views.app,740,492)
        self.protocol("WM_DELETE_WINDOW",self.dismiss)
        self.bind("<Escape>",lambda _:self.dismiss())
        self.name=tk.StringVar()
        self.status=tk.StringVar()
        self.count=tk.StringVar()
        self.detail=tk.StringVar()
        body=ttk.Frame(self,padding=15)
        body.pack(fill="both",expand=True)
        title=ttk.Frame(body)
        title.pack(fill="x")
        ttk.Label(title,text="命名视图",style="Heading.TLabel").pack(side="left")
        ttk.Label(title,textvariable=self.count,foreground="#356294").pack(side="right")
        ttk.Label(title,text=self.store.source.name,width=1,foreground="#536b82").pack(side="left",fill="x",expand=True,padx=12)
        ttk.Label(body,text="保留镜头、缩放、显示与选择、剖切或爆炸位置。仅保存在本机，原件不变。",
                  foreground="#536b82",wraplength=round(660*views.app.scale_ui)).pack(anchor="w",pady=(4,12))
        line=ttk.Frame(body)
        line.pack(fill="x",pady=(0,12))
        self.save_btn=ttk.Button(line,text="保存当前视图",command=self.save,style="Primary.TButton")
        self.save_btn.pack(side="right")
        ttk.Label(line,text="名称").pack(side="left")
        self.entry=entry=ttk.Entry(line,textvariable=self.name,width=10)
        entry.pack(side="left",fill="x",expand=True,padx=10)
        entry.bind("<Return>",lambda _:self.save())
        footer=ttk.Frame(body)
        footer.pack(side="bottom",fill="x",pady=(8,0))
        self.restore_btn=ttk.Button(footer,text="恢复所选",command=self.restore,style="Primary.TButton")
        self.restore_btn.pack(side="right")
        ttk.Button(footer,text="关闭",command=self.dismiss,width=7).pack(side="right",padx=7)
        self.rename_btn=ttk.Button(footer,text="改名",command=self.rename,width=6)
        self.rename_btn.pack(side="left",padx=(0,7))
        self.remove_btn=ttk.Button(footer,text="删除所选",command=self.remove)
        self.remove_btn.pack(side="left")
        self.reload_btn=ttk.Button(footer,text="刷新",command=self.reload,width=7)
        self.reload_btn.pack(side="left",padx=7)
        self.notice=ttk.Label(body,textvariable=self.status,foreground="#185999",wraplength=round(640*views.app.scale_ui))
        self.notice.pack(side="bottom",fill="x",pady=(4,0))
        ttk.Label(body,textvariable=self.detail,foreground="#465e78",width=1).pack(side="bottom",fill="x",pady=(7,0))
        area=ttk.Frame(body)
        area.pack(fill="both",expand=True)
        columns=[("title","视图名称",223),("visible","显示",65),("type","画面",168),("time","保存时间",180)]
        self.table=table=ttk.Treeview(area,columns=[col for col,_,_ in columns],show="headings",
                                     height=5,selectmode="browse")
        for col,label,width in columns:
            table.heading(col,text=label,anchor="w")
            table.column(col,width=round(width*views.app.scale_ui),minwidth=35,anchor="w")
        table.tag_configure("stale",foreground="#a25220",background="#fff4e8")
        scroll=ttk.Scrollbar(area,command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        table.pack(side="left",expand=True,fill="both")
        table.bind("<<TreeviewSelect>>",self.select)
        table.bind("<Double-Button-1>",lambda e:self.restore() if table.identify_row(e.y) else None)
        table.bind("<Return>",lambda _:self.restore())
        table.bind("<Delete>",lambda _:self.remove())
        table.bind("<F2>",lambda _:self.rename())
        self.update_idletasks()
        self.grab_set()
        self.reload()
        entry.focus_set()
        entry.selection_range(0,"end")

    def message(self,text,error=False):
        self.status.set(text)
        self.notice.configure(foreground="#ac411c" if error else "#185999")

    def current(self):
        selected=self.table.selection()
        if selected:
            return self.names[int(selected[0])]
        return None

    def select(self,_=None):
        name=self.current()
        item=self.rows.get(name)
        obsolete=item and item["version"]!=self.store.version
        self.detail.set(("旧版本，不能恢复    " if obsolete else "")+describe(item["state"]) if item else "")
        self.restore_btn.configure(state="normal" if item and not obsolete and not self.pending else "disabled")
        for button in (self.remove_btn,self.rename_btn):
            button.configure(state="normal" if item and not self.pending else "disabled")

    def render(self,chosen=None):
        table=self.table
        table.delete(*table.get_children())
        self.names=sorted(self.rows,key=lambda n:self.rows[n]["time"],reverse=True)
        self.count.set(f"{len(self.rows)} / {MAX_VIEWS} 个")
        for i,name in enumerate(self.names):
            item=self.rows[name]
            args=item["state"]
            stale=item["version"]!=self.store.version
            kind=("旧版本" if stale else f"{args['axis']} 剖切 {args['ratio']:.0%}" if args["axis"] else
                  f"爆炸 {args['amount']:.0%}" if args["amount"] else "淡化其他" if args["ghost"] else "标准")
            saved=datetime.fromtimestamp(item["time"]/1e9).strftime("%Y-%m-%d  %H:%M")
            table.insert("","end",iid=str(i),values=(name,len(args["visible"]),kind,saved),
                         tags=("stale",) if stale else ())
        if self.rows:
            row=str(self.names.index(chosen)) if chosen in self.rows else "0"
            table.selection_set(row)
            table.focus(row)
            table.see(row)
        self.name.set(next(f"视图 {i}" for i in range(1,MAX_VIEWS+2) if f"视图 {i}" not in self.rows))
        self.select()

    def reload(self):
        if self.pending:
            return
        try:
            self.rows=self.store.read()
            self.render()
            self.store.current()
            self.save_btn.state(["!disabled"])
            self.message("双击恢复，F8 再次打开本窗口。" if self.rows else "还没有视图。输入名称，点击“保存当前视图”。")
        except (ValueError,OSError) as exc:
            self.message(str(exc),True)
            self.save_btn.state(["disabled"])
            self.restore_btn.state(["disabled"])

    def start(self,action,name,payload):
        token=str(time.monotonic_ns())
        self.pending=(action,token,name,payload)
        self.timer=self.after(20000,self.timeout)
        self.save_btn.state(["disabled"])
        self.reload_btn.state(["disabled"])
        self.entry.state(["disabled"])
        self.select()
        return token

    def finish(self):
        if self.timer:
            self.after_cancel(self.timer)
        self.timer=self.pending=None
        self.save_btn.state(["!disabled"])
        self.reload_btn.state(["!disabled"])
        self.entry.state(["!disabled"])
        self.select()

    def timeout(self):
        self.timer=None
        self.finish()
        self.message("三维视图响应超时，请稍后重试。",True)

    def save(self):
        if self.pending or self.save_btn.instate(["disabled"]):
            return
        try:
            name=name_of(self.name.get())
            previous=self.rows.get(name,{}).get("time")
            if previous is not None and not messagebox.askyesno(
                    "更新视图",f"要用当前画面替换“{name}”吗？",parent=self,default="no"):
                return
            self.store.current()
            fields=self.owner.view_fields()
            token=self.start("save",name,(fields,previous))
            self.message("正在读取当前镜头…")
            self.owner.send("camera",token)
        except (OSError,ValueError) as exc:
            self.message(str(exc),True)

    def restore(self):
        name=self.current()
        if not name or self.pending:
            return
        try:
            state=self.store.get(name,self.rows[name]["time"])
            if self.rows[name]["version"]!=self.store.version:
                raise ValueError(STALE)
            token=self.start("restore",name,None)
            self.message("正在恢复画面…")
            self.owner.restore_fields(state)
            self.owner.send("restore",state["camera"],token)
        except (ValueError,OSError) as exc:
            self.finish()
            self.message(str(exc),True)

    def receive(self,data):
        if not self.pending:
            return
        action,token,name,payload=self.pending
        if action=="restore" and data.get("restored")==token:
            self.views.app.status.set("已恢复命名视图    "+name+"    F8 管理视图")
            self.dismiss()
        elif action=="save" and data.get("token")==token:
            self.finish()
            try:
                fields,previous=payload
                fields["camera"]=data["camera"]
                self.rows=self.store.save(name,fields,previous)
                self.render(name)
                self.message("已保存在本机    "+name)
                self.entry.selection_range(0,"end")
            except (ValueError,OSError) as exc:
                self.message(str(exc),True)

    def rename(self):
        name=self.current()
        if not name or self.pending:
            return
        try:
            replacement=simpledialog.askstring("修改视图名称","新名称",initialvalue=name,parent=self)
            if replacement is None:
                return
            replacement=name_of(replacement)
            self.rows=self.store.rename(name,replacement,self.rows[name]["time"])
            self.render(replacement)
            self.message("已更新视图名称。")
        except (OSError,ValueError) as exc:
            self.message(str(exc),True)
        finally:
            if self.winfo_exists():
                self.grab_set()

    def remove(self):
        name=self.current()
        if not name or self.pending:
            return
        if not messagebox.askyesno("删除命名视图",f"删除本机保存的“{name}”？原件不会改动。",parent=self,default="no"):
            return
        try:
            self.rows=self.store.delete(name,self.rows[name]["time"])
            self.render()
            self.message("已删除命名视图。")
        except (ValueError,OSError) as exc:
            self.message(str(exc),True)

    def dismiss(self):
        if self.timer:
            self.after_cancel(self.timer)
        self.timer=self.pending=None
        self.views.dialog=None
        self.grab_release()
        self.destroy()
