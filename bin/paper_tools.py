"""PDF 的本页与全文查找，以及 DXF 图层显隐。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty
import tkinter as tk
from tkinter import ttk, filedialog

from file_actions import copy_original
from paper import stamp
from pdf_search import ALL_MATCHES, PAGE_MATCHES, Search, pages_in, text_matches as text_matches
from properties_panel import center_window, tree


class PaperFind(tk.Toplevel):
    """同一份图纸翻页时保留查找，切换文件后丢弃结果并取消读取。"""

    def __init__(self, app):
        super().__init__(app)
        self.app=app
        self.paper=app.picture.paper
        self.source, self.signature=self.paper.path,self.paper.stamp
        self.total=app.drawing[2]
        self.page=self.paper.page
        self.previews={}
        self.remember_preview()
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="pdf-find")
        self.search=self.timer=self.tsv=None
        self.jump_task=self.jump_id=self.target=self.arrival=None
        self.var=tk.StringVar()
        self.scope=tk.StringVar(value="全文" if self.total>1 else "本页")
        self.note=tk.StringVar()
        self.detail=tk.StringVar()
        self.title("查找 PDF 文字")
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.escape())
        self.bind("<Control-f>",lambda _:self.focus_entry())
        self.shortcuts={}
        for key, direction in (("<F3>",1),("<Shift-F3>",-1)):
            callback=lambda _,d=direction:self.navigate(d)
            self.bind(key,callback)
            self.shortcuts[key]=app.bind(key,callback,add="+")

        pane=ttk.Frame(self,padding=12)
        pane.pack(fill="both",expand=True)
        row=ttk.Frame(pane)
        row.pack(fill="x")
        self.entry=ttk.Entry(row,width=18,textvariable=self.var)
        self.entry.pack(side="left",fill="x",expand=True)
        self.entry.bind("<Return>",lambda _:self.find(1))
        self.entry.bind("<Shift-Return>",lambda _:self.find(-1))
        self.go=ttk.Button(row,text="查找",width=-3,style="Primary.TButton",command=self.begin)
        self.go.pack(side="left",padx=(6,0))
        self.cancel_btn=ttk.Button(row,text="取消",width=-3,command=self.cancel,state="disabled")
        self.cancel_btn.pack(side="left",padx=(4,0))
        options=ttk.Frame(pane)
        options.pack(fill="x",pady=(9,6))
        self.choices={}
        for key in ("本页","全文"):
            radio=ttk.Radiobutton(options,text=key,value=key,variable=self.scope,command=self.change)
            radio.pack(side="left",padx=(0,10))
            self.choices[key]=radio
        if self.total==1:
            self.choices["全文"].configure(state="disabled")
        for text,fn in (("上一个",lambda:self.find(-1)),("下一个",lambda:self.find(1)),("关闭",self.close)):
            ttk.Button(options,text=text,width=-3,command=fn).pack(side="left",padx=(4,0))
        self.summary=ttk.Label(pane,textvariable=self.note,foreground="#11569c",anchor="w",
                               wraplength=round(app.scale_ui*356))
        self.summary.pack(fill="x",pady=(3,7))
        self.results=ttk.Frame(pane)
        self.table=tree(self.results,[("page","页码",52),("text","匹配内容",288)],app.scale_ui)
        self.table.configure(selectmode="browse",height=7)
        self.table.column("page",stretch=False,anchor="center")
        self.table.heading("page",anchor="center")
        self.table.bind("<<TreeviewSelect>>", self.select)
        self.table.bind("<Return>", self.select)
        self.table.bind("<Double-1>", self.select)
        self.help=ttk.Label(pane,textvariable=self.detail,foreground="#526783",wraplength=round(app.scale_ui*356))
        self.help.pack(fill="x",pady=(5,0))
        self.var.trace_add("write",self.reset)
        self.reset()
        self.update_idletasks()
        self.dock()
        self.focus_entry()

    def dock(self):
        app=self.app
        w,h=self.winfo_reqwidth(),self.winfo_reqheight()
        sw,sh=self.winfo_screenwidth(),self.winfo_screenheight()
        x=max(0,min(app.winfo_rootx()+app.winfo_width()-w-16,sw-w-8))
        y=max(0,min(app.winfo_rooty()+round(app.scale_ui*135),sh-h-72))
        self.geometry(f"+{x}+{y}")

    def focus_entry(self):
        self.entry.focus_set()
        self.entry.selection_range(0,"end")
        return "break"

    def navigate(self,direction):
        if not self.app.reader and not self.app.ruler:
            self.find(direction)
        return "break"

    def valid(self):
        try:
            return self.paper.path==self.source and self.source and stamp(self.source)==self.signature
        except OSError:
            return False

    def remember_preview(self):
        # 仅复用本次查找显示过的预览，不跨文件版本。
        previews=self.app.rendered_pages
        path=next(reversed(previews),None)
        if path and previews[path]==self.app.drawing and path.parent==Path(self.app.reference_dir.name):
            try:
                self.previews[self.page]=(path,stamp(path))
            except OSError:
                pass

    def use_preview(self, page):
        if page not in self.previews:
            return False
        path,signature=self.previews[page]
        try:
            if (not path.is_symlink() and stamp(path)==signature and
                    self.app.rendered_pages.get(path)==(self.source,page,self.total)):
                self.app.show_drawing(self.source,path,dict(self.app.drawing_info,page=page),False,
                                      linked=self.app.linked_view)
                return True
        except (OSError,ValueError):
            pass
        self.previews.pop(page,None)
        return False

    def keep_for_page(self, surface):
        """由主窗口在已读入新图、即将重绘工具栏时调用。"""
        if (surface is not self.app.picture or not self.valid() or self.paper.stamp!=self.signature
            or self.app.drawing[2]!=self.total):
            return False
        if self.page!=self.paper.page:
            self.page=self.paper.page
            self.tsv=None
            if self.scope.get()=="本页":
                self.reset()
        self.remember_preview()
        if self.arrival:
            self.after_cancel(self.arrival)
        self.arrival=self.after_idle(self.page_ready)
        return True

    def page_ready(self):
        self.arrival=None
        if self.target is not None:
            requested=self.target
            self.clear_jump()
            if self.rows[requested][0].number==self.page:
                self.position=requested
                self.highlight()
                return
        if self.scope.get()=="本页" or (not self.rows and not self.complete):
            self.note.set(f"第 {self.page} / {self.total} 页    回车查找，Shift + 回车上一个")
            return
        # 普通翻页也恢复本页标记，但不改变用户刚选择的视区。
        self.position=next((i for i,(p,_) in enumerate(self.rows) if p.number==self.page),None)
        self.highlight(zoom=False)

    def change(self):
        self.reset()
        if self.var.get().strip():
            self.find()
        self.entry.focus_set()

    def clear_marks(self):
        self.paper.matches=[]
        self.paper.index=0
        self.app.picture.delete("match")

    def reset(self,*_):
        self.stop()
        self.clear_jump(cancel=True)
        self.clear_marks()
        self.rows=[]
        self.position=None
        self.complete=False
        self.truncated=self.timeout=False
        self.empty=self.processed=0
        self.failed=[]
        self.partial=[]
        self.limit_pages=[]
        self.table.delete(*self.table.get_children())
        if self.scope.get()=="全文":
            self.results.pack(fill="both",expand=True,before=self.help)
        else:
            self.results.pack_forget()
        self.note.set(f"第 {self.page} / {self.total} 页    回车查找，Shift + 回车上一个")
        self.detail.set("搜索 PDF 的文字层。扫描页可用“框选读图”。")

    def begin(self):
        self.reset()
        self.find()

    def find(self,direction=1):
        if self.search or self.jump_task or self.arrival:
            return
        if not self.valid():
            self.reset()
            self.note.set("文件已更改，请重新打开。")
            return
        if self.app.task:
            self.note.set("当前任务结束后可继续查找。")
            return
        query=self.var.get().strip()
        if not query:
            self.note.set("请输入想查找的文字或尺寸。")
            self.entry.focus_set()
            return
        if self.complete:
            if self.rows:
                if self.position is None:
                    if direction>0:
                        index=next((i for i,(p,_) in enumerate(self.rows) if p.number>=self.page),0)
                    else:
                        index=next((i for i in reversed(range(len(self.rows))) if self.rows[i][0].number<=self.page),-1)
                else:
                    index=self.position+direction
                self.jump(index%len(self.rows))
            return
        if len(query)>500:
            self.note.set("请将查找内容缩短到 500 个字以内。")
            return
        self.direction=direction
        full=self.scope.get()=="全文"
        if not full and self.tsv is not None and len(self.tsv)<=500000:
            try:
                for page in pages_in(self.tsv,query):
                    self.add_page(page)
            except ValueError as exc:
                self.note.set(str(exc))
                return
            self.finish()
            return
        lo,hi=(1,self.total) if full else (self.page,self.page)
        self.search=Search(self.source,self.signature,query,lo,hi)
        self.search.start(self.pool)
        self.go.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.note.set(f"正在查找第 {lo} 页…")
        self.detail.set("在本机读取文字，可按 Esc 取消。")
        self.timer=self.after(35,self.poll)

    def add_page(self,page):
        self.processed+=1
        if not page.text:
            self.empty+=1
        if page.truncated:
            self.limit_pages.append(page.number)
        for index,(text,_) in enumerate(page.hits):
            self.table.insert("","end",iid=str(len(self.rows)),values=(page.number,text))
            self.rows.append((page,index))

    def poll(self):
        self.timer=None
        if not self.valid():
            self.reset()
            self.note.set("文件已更改，请重新打开。")
            return
        for _ in range(80):
            try:
                kind,value=self.search.output.get_nowait()
            except Empty:
                break
            if kind=="page":
                self.add_page(value)
            elif kind=="cache":
                self.tsv=value
            elif kind=="partial":
                self.partial.append(value)
            elif kind=="bad":
                self.processed+=1
                self.failed.append(value)
            elif kind=="error":
                self.reset()
                self.note.set(value)
                return
            elif kind in ("done","limit","timeout"):
                self.truncated=kind=="limit" and not value
                self.timeout=kind=="timeout"
                self.stop()
                self.finish()
                return
        self.note.set(f"已查 {self.processed} / {self.total if self.scope.get()=='全文' else 1} 页    找到 {len(self.rows)} 处")
        self.timer=self.after(40,self.poll)

    def finish(self):
        self.complete=True
        notes=[]
        if self.failed:
            pages="、".join(str(page) for page,_ in self.failed[:5])
            suffix=f" 等 {len(self.failed)} 页" if len(self.failed)>5 else " 页"
            notes.append(f"第 {pages}{suffix}未读出（{self.failed[0][1]}）")
        if self.partial:
            pages="、".join(map(str,self.partial[:5]))
            notes.append(f"第 {pages}{' 等' if len(self.partial)>5 else ''} 页内容有异常，结果可能不全")
        if self.empty:
            notes.append(f"{self.empty} 页无文字层")
        if self.timeout:
            notes.append(f"查找超时，已查 {self.processed} / {self.total} 页")
        if self.truncated:
            notes.append(f"全文仅列前 {ALL_MATCHES} 处")
        if self.limit_pages and not self.truncated:
            notes.append(f"部分页面仅列前 {PAGE_MATCHES} 处")
        self.detail.set("，".join(notes) if notes else "点选任一行定位。按 F3 下一处，Shift + F3 上一处。" if self.scope.get()=="全文" else "按回车下一处，Shift + 回车上一处。")
        if self.rows:
            if self.target is not None:
                return
            if self.position is not None:
                self.highlight(zoom=False)
            else:
                self.jump(0 if self.direction>0 else len(self.rows)-1)
        elif self.timeout:
            self.note.set("尚未查完，请缩小到本页或重新查找。")
        elif self.failed and len(self.failed)==self.processed:
            self.note.set("无法提取文字。请检查文件或重新打开。")
        elif self.empty and self.empty==self.processed:
            self.note.set("没有可搜索的文字，可尝试“框选读图”。")
        else:
            self.note.set("已查页面没有匹配文字。")

    def select(self,event=None):
        row=self.table.selection()
        if row:
            index=int(row[0])
            if index>=len(self.rows):
                return
            if event and event.type in (tk.EventType.KeyPress,tk.EventType.ButtonPress):
                if index!=self.target:
                    self.jump(index)
                return "break"
            if index!=self.target and (index!=self.position or self.target is not None):
                self.jump(index)

    def jump(self,index):
        if not self.valid():
            self.reset()
            self.note.set("文件已更改，请重新打开。")
            return
        if self.app.reader or self.app.ruler:
            self.note.set("请先关闭问答或图上测距，再定位。")
            return
        if self.app.task and self.app.task is not self.jump_task:
            self.note.set("当前任务结束后可继续定位。")
            return
        self.clear_jump(cancel=True)
        page=self.rows[index][0].number
        if self.page==page:
            self.position=index
            self.highlight()
            return
        self.target=index
        self.note.set(f"正在打开第 {page} 页…")
        if self.use_preview(page):
            return
        self.app.turn_page(page-self.page)
        self.jump_task=self.app.task
        self.cancel_btn.configure(state="normal")
        self.jump_id=self.after(60,self.check_jump)

    def check_jump(self):
        self.jump_id=None
        if self.jump_task and self.app.task is self.jump_task:
            self.jump_id=self.after(60,self.check_jump)
            return
        if self.target is not None and not self.arrival:
            self.note.set("未能打开所选页，已保留当前图纸。")
            self.clear_jump()
            self.select_row()

    def clear_jump(self,cancel=False):
        if self.jump_id:
            self.after_cancel(self.jump_id)
        if cancel and self.jump_task and self.app.task is self.jump_task:
            self.app.cancel_job()
        self.jump_task=self.jump_id=self.target=None
        if not self.search:
            self.cancel_btn.configure(state="disabled")

    def select_row(self):
        if self.position is None:
            self.table.selection_remove(*self.table.selection())
        else:
            item=str(self.position)
            self.table.selection_set(item)
            self.table.focus(item)
            self.table.see(item)

    def highlight(self,zoom=True):
        self.select_row()
        if self.position is None:
            self.clear_marks()
            if self.complete:
                self.note.set(f"第 {self.page} 页没有匹配    全文 {len(self.rows)} 处")
            return
        page,n=self.rows[self.position]
        if page.number!=self.page:
            return
        try:
            self.paper.matches,active=page.marks(self.app.picture.source.size,n)
            self.paper.index=active
            if zoom:
                pic=self.app.picture
                # 把匹配定位在查找窗左边，避免面板挡住尺寸文字。
                left=self.winfo_rootx()-pic.winfo_rootx()
                self.paper.locate(active,left-12 if left>0 else None)
            else:
                self.paper.draw_marks()
            self.note.set(f"{self.position+1} / {len(self.rows)}    第 {page.number} 页    {page.hits[n][0][:24]}")
        except ValueError as exc:
            self.clear_marks()
            self.note.set(str(exc))

    def stop(self):
        if self.timer:
            self.after_cancel(self.timer)
        if self.search:
            self.search.stop.set()
        self.timer=self.search=None
        self.go.configure(state="normal")
        if not self.jump_task:
            self.cancel_btn.configure(state="disabled")

    def cancel(self):
        if self.search:
            self.reset()
            self.note.set("已取消查找，可重新搜索。")
        elif self.jump_task:
            self.clear_jump(cancel=True)
            self.select_row()
            self.note.set("已取消定位。")

    def escape(self):
        if self.search or self.jump_task:
            self.cancel()
        else:
            self.close()

    def close(self):
        self.stop()
        self.clear_jump(cancel=True)
        if self.arrival:
            self.after_cancel(self.arrival)
            self.arrival=None
        self.pool.shutdown(wait=False,cancel_futures=True)
        for key,token in self.shortcuts.items():
            self.app.unbind(key,token)
        self.clear_marks()
        self.app.finder=None
        self.destroy()



def export_visible(app,preview):
    name=filedialog.asksaveasfilename(parent=app,title="保存当前图层预览",initialfile="图层预览.png",
        defaultextension=".png",filetypes=[("PNG 图片","*.png")],confirmoverwrite=False)
    if name:
        try:
            copy_original(preview,Path(name))
            app.status.set(f"已保存    {name}")
        except (ValueError,OSError) as exc:
            app.error(str(exc))


class Layers(tk.Toplevel):
    def __init__(self,app,source,info):
        super().__init__(app)
        self.app,self.source,self.info=app,source,info
        self.title("DXF 图层")
        self.transient(app)
        center_window(self,app,660,515)
        self.bind("<Escape>",lambda _:self.destroy())
        self.layers=info["layers"]
        self.visible={name for name,_,_,show in self.layers if show}
        self.enabled={name for name,_,on,_ in self.layers if on}
        self.note=tk.StringVar()
        self.query=tk.StringVar()
        pane=ttk.Frame(self,padding=15)
        pane.pack(fill="both",expand=True)
        title=ttk.Frame(pane)
        title.pack(fill="x",pady=(0,9))
        ttk.Label(title,text="显示图层",style="Heading.TLabel").pack(side="left")
        self.search=ttk.Entry(title,textvariable=self.query,width=18)
        self.search.pack(side="right")
        ttk.Label(title,text="搜索").pack(side="right",padx=6)
        bottom=ttk.Frame(pane)
        bottom.pack(side="bottom",fill="x",pady=(10,0))
        self.apply=ttk.Button(bottom,text="应用显示",style="Primary.TButton",command=self.accept)
        self.apply.pack(side="right")
        ttk.Button(bottom,text="取消",command=self.destroy).pack(side="right",padx=6)
        ttk.Label(bottom,textvariable=self.note,foreground="#1463ce",wraplength=int(app.scale_ui*300)).pack(side="left")
        ttk.Label(pane,text="双击切换。只影响本次预览和基于该图的提问，另存 DXF 副本保留原图层。",foreground="#556b84",
                  wraplength=round(app.scale_ui*605)).pack(side="bottom",anchor="w",pady=4)
        controls=ttk.Frame(pane)
        controls.pack(side="bottom",fill="x",pady=7)
        self.buttons={}
        for i,(label,action) in enumerate((("仅看所选","solo"),("显示","on"),("隐藏","off"),("全部显示","all"),("按原图","reset"))):
            b=ttk.Button(controls,text=label,width=-3,command=lambda a=action:self.change(a))
            self.buttons[label]=b
            b.grid(row=0,column=i,padx=2,sticky="ew")
            controls.columnconfigure(i,weight=1)
        self.table=tree(pane,(("visible","状态",84),("layer","名称",278),
                ("count","直接图元",104),("on","原图",93)),app.scale_ui)
        self.table.tag_configure("off",foreground="#8698ae")
        self.table.bind("<Double-1>",lambda e:self.change("toggle",self.table.identify_row(e.y)))
        self.table.bind("<space>",lambda _:self.change("toggle"))
        self.query.trace_add("write",self.render)
        self.render()
        self.grab_set()

    def render(self,*_):
        keep=self.table.selection()
        self.table.delete(*self.table.get_children())
        q=self.query.get().strip().casefold()
        for i,(name,n,on,_) in enumerate(self.layers):
            if q and q not in name.casefold():
                continue
            visible=name in self.visible
            self.table.insert("","end",iid=str(i),values=("●  显示" if visible else "—  隐藏",name,n,"显示" if on else "隐藏"),
                              tags=() if visible else ("off",))
        self.table.selection_set([k for k in keep if self.table.exists(k)])
        selected=sum(n for name,n,_,_ in self.layers if name in self.visible)
        self.note.set(f"显示 {len(self.visible)} / {len(self.layers)} 层    {selected} 个直接图元" if selected else
                      "请保留至少一个含图元的图层。")
        self.apply.state(["!disabled" if selected else "disabled"])

    def change(self,action,item=None):
        items=(item,) if item else self.table.selection()
        selected={self.layers[int(k)][0] for k in items}
        if action=="reset":
            self.visible=set(self.enabled)
        elif action=="all":
            self.visible={name for name,_,_,_ in self.layers}
        elif selected:
            if action=="solo":
                self.visible=set(selected)
            if action=="on":
                self.visible|=selected
            if action=="off":
                self.visible-=selected
            if action=="toggle":
                self.visible^=selected
        self.render()
        return "break"

    def accept(self):
        page=self.info["page"]
        visible=sorted(self.visible) if self.visible!=self.enabled else None
        self.destroy()
        self.app.inspect_source(self.source,"drawing",page=page,selection=visible)

