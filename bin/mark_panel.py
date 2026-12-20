"""在页面副本上加批注。屏幕坐标按原图范围归一化，缩放不改变标记。"""
import math
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from PIL import Image
from properties_panel import center_window
from picture import Picture
import mark_data as data
import sw_drawing_marks as engineering


class MarkCanvas(Picture):
    def __init__(self,parent,panel):
        super().__init__(parent)
        self.panel=panel
        self.drag=None
        self.draft=None
        self.auto_measure=False
        self.bind("<Double-1>",self.start)
        self.bind("<ButtonPress-2>",super().start)
        self.bind("<B2-Motion>",super().pan)
        self.bind("<ButtonRelease-2>",super().release)
        self.bind("<ButtonPress-3>",super().start)
        self.bind("<B3-Motion>",super().pan)
        self.bind("<ButtonRelease-3>",super().release)

    def local(self,x,y):
        src,screen=self.transform
        return tuple(min(1,max(0,(src[k]+(pos-screen[k])/(screen[k+2]-screen[k])*
                                (src[k+2]-src[k]))/self.source.size[k])) for k,pos in enumerate((x,y)))

    def start(self,event):
        if not self.transform:
            return
        p=self.panel
        kind=p.kind.get()
        if kind=="平移":
            return super().start(event)
        x,y=event.x,event.y
        rect=self.transform[1]
        if not rect[0]<=x<=rect[2] or not rect[1]<=y<=rect[3]:
            p.note.set("请在图片范围内添加标记。")
            return
        point=self.local(x,y)
        if kind=="移动":
            self.drag=None
            p.active=None
            for tag in reversed(self.find_overlapping(x-5,y-5,x+5,y+5)):
                labels=self.gettags(tag)
                if "draft" in labels or "mark" not in labels or not any(t.startswith("m:") for t in labels):
                    continue
                p.active=int(next(t[2:] for t in labels if t.startswith("m:")))
                self.drag=point
                p.note.set("拖动标记调整位置，按 Delete 删除。")
                if p.items[p.active]["kind"] in engineering.LABEL:
                    p.text.set(p.items[p.active]["text"])
                break
            self.marks()
            p.update_buttons()
            self.focus_set()
            return
        text=engineering.label(kind,p.text.get()) if kind in engineering.LABEL else ""
        self.auto_measure=kind in engineering.MEASURE and not text and bool(p.scale)
        if kind in engineering.LABEL and not self.auto_measure:
            try:
                if not text or len(text)>80 or not text.isprintable():
                    raise ValueError(engineering.HINTS.get(kind,"请填写 1 至 80 个可读字符。"))
                engineering.check_label(kind,text)
            except ValueError as error:
                p.note.set(str(error))
                p.entry.focus_set()
                return
        entry={"kind":kind,"xy":list(point),"width":p.width.get(),"color":p.color.get(),"text":text}
        if kind=="文字":
            if not text:
                p.note.set("在上方输入备注，再单击图纸放置。")
                p.entry.focus_set()
                return
            p.commit([*p.items,entry])
            return
        self.drag=point
        self.draft=entry
        p.active=None

    def pan(self,event):
        if not self.drag:
            return super().pan(event)
        p=self.panel
        point=self.local(event.x,event.y)
        if p.kind.get()=="移动":
            if p.active is not None:
                self.draft=data.translated(p.items[p.active],point[0]-self.drag[0],point[1]-self.drag[1])
                self.marks()
        elif self.draft:
            if self.draft["kind"]=="画笔":
                if len(self.draft["xy"])<4096:
                    self.draft["xy"].extend(point)
            else:
                if event.state & 1:
                    point=engineering.constrained(self.drag,point,self.source.size)
                self.draft["xy"]=list(self.drag+point)
                if self.auto_measure:
                    try:
                        self.draft["text"]=engineering.estimated(self.draft["kind"],self.draft["xy"],self.source.size,p.scale)
                    except ValueError:
                        self.draft["text"]=""
            self.delete("draft")
            self.one(self.draft,None)

    def release(self,event):
        if not self.drag:
            return super().release(event)
        self.pan(event)
        p=self.panel
        shifted=p.kind.get()=="移动"
        draft=self.draft
        dist=math.dist(self.drag,self.local(event.x,event.y))
        self.cancel()
        if draft and (dist>.001 or draft["kind"]=="画笔" and len(draft["xy"])>8):
            if shifted and p.active is not None:
                items=list(p.items)
                items[p.active]=draft
                p.commit(items)
            elif not shifted:
                if draft["kind"] in engineering.ENGINEERING and engineering.span(draft["xy"],self.source.size)<2:
                    p.note.set("请拉开至少两个像素，放大后更容易对准端点。")
                    self.marks()
                    return
                history=[i for i in p.items if i["kind"]!="校准"] if draft["kind"]=="校准" else p.items
                p.commit([*history,draft])
                if p.items and p.items[-1] is draft and draft["kind"]=="校准":
                    p.select("尺寸")
                    p.text.set("")
                    p.note.set("校准已生效。留空拖动可估算同一视图中的长度，其他比例的视图请重新校准。")
                elif p.items and p.items[-1] is draft and draft["kind"]=="序号":
                    p.text.set(p.next_number(draft["text"]))
        else:
            self.marks()

    def cancel(self):
        self.drag=self.draft=None
        self.auto_measure=False
        self.delete("draft")

    def draw(self):
        super().draw()
        self.marks()

    def marks(self):
        self.delete("mark")
        if not self.transform:
            return
        for i,item in enumerate(self.panel.items):
            if self.draft and self.panel.active==i:
                continue
            self.one(item,i)
        if self.draft and (self.draft["kind"]=="文字" or len(self.draft["xy"])>=4):
            self.one(self.draft,None)

    def one(self,item,index):
        src,screen=self.transform
        coords=[]
        sx=(screen[2]-screen[0])/(src[2]-src[0])
        sw,sh=self.source.size
        for i,n in enumerate(item["xy"]):
            k=i%2
            coords.append(screen[k]+(n*self.source.size[k]-src[k])*sx)
        size=data.weight(item,(sw,sh))
        stroke=max(1,round(size*sx))
        color=data.COLORS[item["color"]]
        tags=("mark","draft" if index is None else f"m:{index}")
        kind=item["kind"]
        if kind in engineering.ENGINEERING:
            fs=max(9,round(size*5.8))
            for mode,xy,value in engineering.geometry(item,(sw,sh),size,data.font(fs)):
                outline=[screen[i%2]+(v-src[i%2])*sx for i,v in enumerate(xy)]
                if mode=="text":
                    self.create_text(*outline,text=value,font=("Noto Sans CJK SC",-min(420,max(5,round(fs*sx)))),
                                     fill=color,tags=tags)
                elif mode=="line":
                    self.create_line(*outline,width=max(1,round(value*sx)),fill=color,tags=tags,joinstyle="round")
                elif mode=="arrow":
                    self.create_polygon(*outline,fill=color,tags=tags)
                elif mode=="white":
                    self.create_rectangle(*outline,fill="white",outline="",tags=tags)
                else:
                    shape=self.create_oval if mode in ("disc","oval") else self.create_rectangle
                    shape(*outline,fill="" if mode=="oval" else "white",outline=color,
                          width=max(1,round(value*sx)),tags=tags)
        elif kind=="文字":
            text=self.create_text(*coords,text=item["text"],font=("Noto Sans CJK SC",-min(256,max(9,round(max(9,size*5.8)*sx)))),
                                  anchor="nw",fill=color,tags=tags)
            pad=max(2,stroke*1.5)
            x,y,r,b=self.bbox(text)
            right=screen[0]+(sw-src[0])*sx
            bottom=screen[1]+(sh-src[1])*sx
            left,top=screen[0]-src[0]*sx,screen[1]-src[1]*sx
            dx=max(left-x+pad,min(pad,right-r-pad))
            dy=max(top-y+pad,min(pad,bottom-b-pad))
            self.move(text,dx,dy)
            rect=self.create_rectangle(x+dx-pad,y+dy-pad,r+dx+pad,b+dy+pad,fill="white",outline=color,
                                       width=max(1,stroke//2),tags=tags)
            self.tag_raise(text,rect)
        elif kind in ("方框","椭圆"):
            fn=self.create_rectangle if kind=="方框" else self.create_oval
            fn(*coords,outline=color,width=stroke,tags=tags)
        else:
            self.create_line(*coords,fill=color,width=stroke,tags=tags,joinstyle="round")
            if kind=="箭头":
                poly=data.arrow(*coords,stroke)
                self.create_polygon(*[v for pt in poly for v in pt],fill=color,tags=tags)
        if index is not None and self.panel.active==index and self.bbox(f"m:{index}"):
            x,y,r,b=self.bbox(f"m:{index}")
            self.create_rectangle(x-4,y-4,r+4,b+4,outline="#2586ff",width=1,dash=(4,3),tags="mark")


class Markup(tk.Toplevel):
    def __init__(self,app,background,items,*,project=None,snapshot=None,page=None):
        super().__init__(app)
        self.app=app
        self.transient(app)
        self.project=project
        self.snapshot=snapshot
        self.page=page
        self.items=self.saved=items
        self.active=None
        self.back=[]
        self.forward=[]
        self.title("看图批注    ·    "+(project.name if project else "当前页面"))
        center_window(self,app,1150,735)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.kind=tk.StringVar(value="箭头")
        self.color=tk.StringVar(value="红")
        self.width=tk.StringVar(value="中")
        self.text=tk.StringVar()
        self.latest={}
        self.scale=None
        self.scale_note=tk.StringVar()
        self.note=tk.StringVar(value="左键画标记，右键拖动平移，滚轮缩放。所有操作只影响本页副本。")
        outer=ttk.Frame(self,padding=(14,12))
        outer.pack(fill="both",expand=True)
        main=ttk.Frame(outer)
        main.pack(fill="x")
        ttk.Label(main,text="看图批注",style="Heading.TLabel").pack(side="left",padx=(0,14))
        self.buttons={}
        for word,fn in [("撤销",self.undo),("重做",self.redo),("删除",self.remove),
                        ("适合窗口",lambda:self.picture.fit())]:
            btn=ttk.Button(main,text=word,width=8,command=fn)
            btn.pack(side="left",padx=(0,4))
            self.buttons[word]=btn
        for word,action in [("问 AI",self.ask),("图框 PDF",self.title_block),("导出图片 / PDF",lambda:self.save(False)),
                            ("保存批注",lambda:self.save(True))]:
            btn=ttk.Button(main,text=word,command=action,style="Primary.TButton" if word=="保存批注" else "TButton")
            btn.pack(side="right",padx=(6,0))
            self.buttons[word]=btn
        row=ttk.Frame(outer)
        row.pack(fill="x",pady=(10,9))
        self.tools={}
        engineering_row=ttk.Frame(outer)
        engineering_row.pack(fill="x",pady=(0,8))
        for name in (*data.BASIC,"移动","平移",*engineering.ENGINEERING):
            parent=engineering_row if name in engineering.ENGINEERING else row
            self.tools[name]=tk.Button(parent,text=name,relief="flat",bd=0,padx=9,pady=6,
                                       command=lambda k=name:self.select(k),cursor="hand2")
            self.tools[name].pack(side="left",padx=(0,3))
        for variable,values in [(self.color,data.COLORS),(self.width,data.WIDTHS)]:
            ttk.Combobox(row,textvariable=variable,values=tuple(values),state="readonly",width=4).pack(side="left",padx=(5,1))
        self.entry=ttk.Entry(row,textvariable=self.text,width=14)
        self.entry.pack(fill="x",side="left",expand=True,padx=(10,4))
        self.entry.bind("<FocusIn>",lambda _:self.select("文字")
                        if self.kind.get() not in (*engineering.LABEL,"移动") else None)
        self.entry.bind("<Return>",lambda _:self.update_text())
        ttk.Button(row,text="更新文字",command=self.update_text,width=9).pack(side="right")
        self.buttons["填写公差"]=ttk.Button(engineering_row,text="填写公差",command=self.tolerance,width=9)
        self.buttons["填写公差"].pack(side="left",padx=(6,1))
        ttk.Label(engineering_row,textvariable=self.scale_note,foreground="#245584").pack(side="left",padx=(8,0))
        footer=ttk.Frame(outer)
        footer.pack(side="bottom",fill="x",pady=(8,0))
        ttk.Button(footer,text="关闭",command=self.close,width=8).pack(side="right")
        ttk.Label(footer,textvariable=self.note,foreground="#23517e").pack(side="left",fill="x",expand=True)
        self.picture=pic=MarkCanvas(outer,self)
        pic.pack(fill="both",expand=True)
        pic.source=background
        pic.fit()
        self.select("箭头")
        self.update_buttons()
        self.bind("<Control-s>",lambda _:self.save(True))
        self.bind("<Escape>",lambda _:self.close())
        for cmd,fn in [("<Control-z>",self.undo),("<Control-y>",self.redo),("<Delete>",self.remove)]:
            self.bind(cmd,lambda event,call=fn:call() if event.widget is not self.entry else None)
        self.grab_set()

    def select(self,kind):
        old=self.kind.get()
        if old in engineering.LABEL:
            self.latest[old]=self.text.get()
        if kind in engineering.LABEL and kind!=old:
            if kind=="序号":
                self.text.set(self.next_number())
            elif kind=="基准":
                used={m["text"] for m in self.items if m["kind"]=="基准"}
                self.text.set(next((k for k in "ABCDEFGHJKLMNPRSTUVWXYZ" if k not in used),""))
            elif kind=="文字" and old not in engineering.LABEL and old!="移动" and self.text.get():
                self.latest[kind]=self.text.get()
            else:
                self.text.set(self.latest.get(kind,""))
        elif kind not in engineering.LABEL and kind!="移动":
            self.text.set("")
        self.kind.set(kind)
        self.active=None
        self.picture.cancel()
        self.picture.marks()
        self.picture.configure(cursor="fleur" if kind in ("移动","平移") else "crosshair")
        for name,widget in self.tools.items():
            widget.configure(background="#1262cb" if name==kind else "#edf3fc",
                             foreground="white" if name==kind else "#152d49")
        if kind=="文字":
            self.note.set("在上方输入备注，再单击图纸放置。")
            self.entry.focus_set()
        elif kind in engineering.HINTS:
            self.note.set(engineering.HINTS[kind])
            if kind in engineering.LABEL:
                self.entry.focus_set()
                self.entry.selection_range(0,"end")
        elif kind=="移动":
            self.note.set("拖动标记调整位置。选中文字后可修改内容并点“更新文字”。")
        elif kind=="平移":
            self.note.set("按住左键拖动图纸，滚轮缩放。")
        else:
            self.note.set(f"拖出{kind}。右键平移，滚轮缩放。“问 AI”只准备图片，点“提问”才发送。")
        self.update_buttons()

    def next_number(self,previous=""):
        used={int(m["text"]) for m in self.items if m["kind"]=="序号" and m["text"].isdigit()}
        candidate=int(previous)+1 if previous.isdigit() else 1
        if candidate>99999:
            candidate=1
        while candidate in used:
            candidate=candidate+1 if candidate<99999 else 1
        return str(candidate)

    def tolerance(self):
        self.tolerance_dialog=ToleranceDialog(self)
        return self.tolerance_dialog

    def title_block(self):
        self.print_dialog=SheetDialog(self)
        return self.print_dialog

    def update_buttons(self):
        self.scale=engineering.calibration(self.items,self.picture.source.size)
        self.scale_note.set(f"已校准 · 估算 {self.scale:.4g} 毫米/像素" if self.scale else "未校准 · 手填尺寸")
        for key,enabled in [("撤销",self.back),("重做",self.forward),("删除",self.active is not None)]:
            self.buttons[key].configure(state="normal" if enabled else "disabled")
        self.title(("＊" if self.saved!=self.items else "")+"看图批注    ·    "+
                   (self.project.name if self.project else "当前页面")+f"    ·    {len(self.items)} 处")

    def commit(self,items):
        try:
            data.validate(items)
        except ValueError as error:
            self.note.set(str(error))
            return
        if items!=self.items:
            self.back.append(self.items)
            self.back=self.back[-60:]
            self.forward=[]
            self.show(items)

    def show(self,items):
        self.active=None
        self.items=items
        self.picture.cancel()
        self.picture.marks()
        self.picture.focus_set()
        self.update_buttons()
        self.note.set(f"本页有 {len(items)} 处批注。Ctrl + Z 撤销，Ctrl + S 保存可编辑版本。")

    def remove(self):
        if self.active is not None:
            self.commit(self.items[:self.active]+self.items[self.active+1:])

    def update_text(self):
        if self.active is not None and self.items[self.active]["kind"] in engineering.LABEL:
            items=self.items.copy()
            items[self.active]=dict(items[self.active],text=engineering.label(items[self.active]["kind"],self.text.get()))
            self.commit(items)
        elif self.kind.get() in engineering.LABEL:
            self.picture.focus_set()
            self.note.set(engineering.HINTS.get(self.kind.get(),"单击图纸放置备注。"))
        else:
            self.select("文字")

    def undo(self):
        if self.back:
            self.forward.append(self.items)
            self.show(self.back.pop())

    def redo(self):
        if self.forward:
            self.back.append(self.items)
            self.show(self.forward.pop())

    def save(self,project):
        ext=".ffmark" if project else ".png"
        options=[("批注工程","*.ffmark")] if project else [("PNG 图片","*.png"),("单页 PDF","*.pdf")]
        name=filedialog.asksaveasfilename(parent=self,title="保存本页批注副本",defaultextension=ext,
                  filetypes=options,confirmoverwrite=False,initialfile="图纸批注"+ext)
        if not name:
            return
        try:
            target=Path(name)
            if target.suffix.lower() not in ((".ffmark",) if project else (".png",".pdf")):
                raise ValueError("请使用所选格式的扩展名。")
            data.save(target,self.picture.source,self.items)
            if project:
                self.project=target
                self.saved=self.items
                self.app.browser.remember(target)
                self.update_buttons()
            self.note.set("已保存    "+str(target))
        except (OSError,ValueError) as error:
            self.note.set(str(error))

    def ask(self):
        if self.app.task:
            self.note.set("请先完成主窗口任务。")
            return
        prior=self.app.mark_draft
        if prior and prior[1]!=prior[2] and not messagebox.askyesno(
                "上次批注尚未保存","继续会替换上次问 AI 时留下的批注草稿。\n要保留它，请先关闭本窗口，再点“文件 → 继续批注”并保存工程。\n仍要替换吗？",
                parent=self,default="no"):
            return
        try:
            path=Path(self.app.reference_dir.name)/f"批注-{time.monotonic_ns()}.png"
            data.save(path,self.picture.source,self.items)
        except (OSError,ValueError) as error:
            self.note.set(str(error))
            return
        # Keep editable marks in memory while the local image is being reviewed.
        self.app.mark_draft=(self.picture.source,self.items,self.saved,self.project,self.snapshot,self.page)
        self.close(discard=True)
        reader=self.app.ask_drawing(images=[path],snapshot=self.snapshot,page=self.page)
        if reader:
            reader.fill("请结合本页的箭头、框线和文字批注，逐项说明可见问题。区分批注和原图标注，无法确认的尺寸请标为待核对。")
            self.app.status.set("已准备带批注的单页图片，点“提问”才发送。按 Ctrl + K 搜索“继续批注”可返回。")

    def close(self,discard=False):
        if not discard and self.items!=self.saved and not messagebox.askyesno(
                "关闭批注","批注还没有保存为可编辑工程，仍要关闭吗？",parent=self,default="no"):
            return
        self.grab_release()
        self.destroy()


def start(app,*,project=None,image=None,resume=False):
    if app.task:
        app.status.set("请先完成当前任务。")
        return
    if app.reader:
        app.reader.close()
    if app.ruler:
        app.ruler.close()
    try:
        if project:
            bg,marks=data.load(project)
            app.browser.remember(project)
            app.markup=Markup(app,bg,marks,project=project)
        elif resume:
            bg,items,saved,project,snapshot,page=app.mark_draft
            app.markup=Markup(app,bg,items,project=project,snapshot=snapshot,page=page)
            app.markup.saved=saved
            app.markup.update_buttons()
            app.mark_draft=None
        elif image:
            with Image.open(image) as picture:
                bg=picture.convert("RGBA")
                bg.info.clear()
            app.markup=Markup(app,bg,[],snapshot=app.file)
        elif app.surface is app.picture:
            app.picture.paper.cancel_region()
            native=app.file in app.sw_files and app.sw_files[app.file][0].suffix.lower()==".slddrw"
            page=app.drawing[1] if app.drawing and (app.picture.paper.path or native) else None
            app.markup=Markup(app,app.picture.source,[],page=page)
        elif app.mesh_panel:
            return app.mesh_panel.capture("mark")
        elif app.assembly and app.assembly.picker:
            return app.assembly.picker.capture("mark")
        elif app.surface is app.viewport:
            app.status.set("正在获取当前模型画面，用于本机批注…")
            return app.viewport.capture(lambda p:start(app,image=p),app.status.set)
        return app.markup
    except (OSError,ValueError) as error:
        app.error(str(error))

class ToleranceDialog(tk.Toplevel):
    """按字段填写形位公差，避免用户手输符号或分隔符。"""
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.title("填写形位公差")
        self.transient(panel)
        center_window(self, panel.app, 490, 377)
        frame = ttk.Frame(self, padding=(18, 15))
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        self.edit = panel.active is not None and panel.items[panel.active]["kind"] == "形位公差"
        previous = panel.text.get() if self.edit or panel.kind.get()=="形位公差" else panel.latest.get("形位公差", "")
        try:
            engineering.check_label("形位公差", previous)
            parts = previous.split("|")
        except ValueError:
            parts = ["位置度",""]
        self.kind = tk.StringVar(value=parts[0])
        self.value = tk.StringVar(value=parts[1].lstrip("⌀ØΦφø"))
        self.diameter = tk.BooleanVar(value=parts[1]!=self.value.get())
        self.references = [tk.StringVar(value=parts[i] if i<len(parts) else "") for i in range(2,5)]
        self.note = tk.StringVar(value="公差值与基准按实际要求填写，导出时保留公差框。")
        ttk.Label(frame,text="形位公差框",style="Heading.TLabel").grid(row=0,column=0,columnspan=2,sticky="w")
        ttk.Label(frame,text="项目").grid(row=1,column=0,padx=(0,14),pady=8,sticky="w")
        ttk.Combobox(frame,textvariable=self.kind,values=engineering.CHARACTERISTICS,
                     state="readonly").grid(row=1,column=1,sticky="ew")
        ttk.Label(frame,text="公差值").grid(row=2,column=0,pady=8,sticky="w")
        value=ttk.Entry(frame,textvariable=self.value)
        value.grid(row=2,column=1,sticky="ew")
        ttk.Checkbutton(frame,text="加直径符号",variable=self.diameter).grid(row=3,column=1,sticky="w")
        ttk.Label(frame,text="基准次序").grid(row=4,column=0,pady=10,sticky="w")
        fields=ttk.Frame(frame)
        fields.grid(row=4,column=1,sticky="ew")
        for ref in self.references:
            ttk.Entry(fields,textvariable=ref,width=6).pack(side="left",expand=True,fill="x",padx=(0,8))
        ttk.Label(frame,text="按先后顺序填字母，可全部留空。",foreground="#526783").grid(row=5,column=1,sticky="w")
        ttk.Label(frame,textvariable=self.note,foreground="#245584",wraplength=420*panel.app.scale_ui).grid(
            row=6,column=0,columnspan=2,pady=10,sticky="w")
        footer=ttk.Frame(frame)
        footer.grid(row=7,column=0,columnspan=2,sticky="ew",pady=(6,0))
        self.confirm=ttk.Button(footer,text="更新公差" if self.edit else "去图上放置",
                                style="Primary.TButton",command=self.accept)
        self.confirm.pack(side="right")
        ttk.Button(footer,text="取消",command=self.cancel).pack(side="right",padx=(0,8))
        self.bind("<Return>",self.accept)
        self.bind("<Escape>",self.cancel)
        self.protocol("WM_DELETE_WINDOW",self.cancel)
        self.grab_set()
        value.focus_set()

    def accept(self, _=None):
        value = self.value.get().strip()
        try:
            n=float(value)
            if not 0 < n <= 1e7 or len(value)>20 or not value.isprintable():
                raise ValueError
        except ValueError:
            self.note.set("请填入大于零的公差值，例如 0.1。")
            return "break"
        refs=[ref.get().strip().upper() for ref in self.references]
        while refs and not refs[-1]:
            refs.pop()
        text="|".join([self.kind.get(),("Ø" if self.diameter.get() else "")+value,*refs])
        try:
            engineering.check_label("形位公差",text)
            if any("|" in ref for ref in refs) or len(refs)!=len(set(refs)):
                raise ValueError
        except ValueError:
            self.note.set("请按顺序填写不同的基准字母，中间不留空。")
            return "break"
        self.cancel()
        if self.edit:
            self.panel.text.set(text)
            self.panel.update_text()
        else:
            self.panel.select("形位公差")
            self.panel.text.set(text)
            self.panel.note.set("由被标注处向外拖动，将公差框放在空白处。")
            self.panel.picture.focus_set()
        return "break"

    def cancel(self,_=None):
        self.destroy()
        self.panel.grab_set()
        return "break"



class SheetDialog(tk.Toplevel):
    def __init__(self, panel):
        from sw_drawing_print import PAPERS, FIELDS
        super().__init__(panel)
        self.panel=panel
        self.busy=False
        self.title("带图框和标题栏的 PDF")
        self.transient(panel)
        center_window(self,panel.app,584,512)
        frame=ttk.Frame(self,padding=(18,16))
        frame.pack(fill="both",expand=True)
        frame.columnconfigure(1,weight=1)
        frame.columnconfigure(3,weight=1)
        ttk.Label(frame,text="图框与标题栏",style="Heading.TLabel").grid(row=0,column=0,columnspan=4,sticky="w")
        ttk.Label(frame,text="底图按原始像素嵌入。批注、文字和图框可放大查看，图纸自动适配纸张。",
                  wraplength=527*panel.app.scale_ui,foreground="#526783").grid(
                      row=1,column=0,columnspan=4,sticky="w",pady=(6,12))
        defaults=getattr(panel,"sheet_fields",{})
        image=panel.picture.source
        orientation="A4 横向" if image.width>=image.height else "A4 纵向"
        self.values={key:tk.StringVar(value=defaults.get(key,"")) for key in ("纸张",*FIELDS)}
        self.values["纸张"].set(defaults.get("纸张",orientation))
        self.inputs=[]
        for key,row,column,span in [("纸张",2,0,1),("版本",2,2,1),("图名",3,0,3),
                                    ("图号",4,0,1),("材料",4,2,1),("制作",5,0,1),
                                    ("校对",5,2,1),("备注",6,0,3)]:
            ttk.Label(frame,text=key+(" *" if key=="图名" else "")).grid(
                row=row,column=column,padx=(10 if column else 0,10),sticky="w")
            if key=="纸张":
                entry=ttk.Combobox(frame,values=tuple(PAPERS),textvariable=self.values[key],state="readonly",width=12)
            else:
                entry=ttk.Entry(frame,textvariable=self.values[key],width=14)
            self.inputs.append(entry)
            entry.grid(row=row,column=column+1,columnspan=span,sticky="ew",pady=6)
            if key=="图名":
                entry.focus_set()
        self.note=tk.StringVar(value="本页按示意图排版，不能直接按打印比例量取。请填写图名，其他字段可留空。")
        self.values["图名"].trace_add("write",lambda *_:self.note.set("图纸自动适配纸张，不能直接按打印比例量取。"))
        ttk.Label(frame,textvariable=self.note,foreground="#245584",wraplength=510*panel.app.scale_ui).grid(
            row=7,column=0,columnspan=4,sticky="w",pady=14)
        footer=ttk.Frame(frame)
        footer.grid(row=8,column=0,columnspan=4,sticky="ew",pady=(8,0))
        self.save=ttk.Button(footer,text="另存图框 PDF",style="Primary.TButton",command=self.export)
        self.save.pack(side="right")
        self.close=ttk.Button(footer,text="关闭",command=self.cancel)
        self.close.pack(side="right",padx=(0,8))
        self.bind("<Escape>",self.cancel)
        self.protocol("WM_DELETE_WINDOW",self.cancel)
        self.grab_set()

    def export(self):
        from sw_drawing_print import checked,export_sheet
        from concurrent.futures import ThreadPoolExecutor
        if self.busy:
            return
        try:
            values=checked({key:var.get().strip() for key,var in self.values.items()})
        except ValueError as error:
            self.note.set(str(error))
            return
        target=filedialog.asksaveasfilename(parent=self,title="另存本页图纸，请用新文件名",
              defaultextension=".pdf",filetypes=[("单页 PDF","*.pdf")],initialfile="带图框的图纸.pdf",
              confirmoverwrite=False)
        if not target:
            return
        self.busy=True
        self.note.set("正在本机排版和生成图纸…")
        for widget in [self.save,self.close,*self.inputs]:
            widget.state(["disabled"])
        self.panel.sheet_fields=values
        pool=ThreadPoolExecutor(max_workers=1)
        task=pool.submit(export_sheet,Path(target),self.panel.picture.source,self.panel.items,values)
        pool.shutdown(wait=False)
        def finish():
            if not task.done():
                self.after(70,finish)
                return
            self.busy=False
            for widget in [self.save,self.close,*self.inputs]:
                widget.state(["!disabled"])
            try:
                result=task.result()
            except (OSError,ValueError) as error:
                self.note.set(str(error))
                return
            self.panel.note.set(f"已保存 {values['纸张']} 图纸    {result.name}。要继续编辑请另存批注工程。")
            self.cancel()
        self.after(70,finish)

    def cancel(self,_=None):
        if not self.busy:
            self.destroy()
            self.panel.grab_set()
        return "break"
