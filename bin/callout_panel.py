"""装配编号与明细表的预览、重命名、翻页、导出。"""
import json
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk,filedialog
from PIL import Image,ImageTk

from callout_report import COUNT,layout
from geometry_job import Job
from properties_panel import center_window,write_table,tree
from sheet_metal import copy_result


class Numbered(tk.Toplevel):
    def __init__(self,channel):
        self.app=app=channel.app
        self.channel=channel
        super().__init__(app)
        self.transient(app)
        self.title("装配编号图")
        center_window(self,app,1150,734)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda _:self.close())
        self.temp=tempfile.TemporaryDirectory(prefix="numbered-",dir=channel.root)
        self.root=Path(self.temp.name)
        self.job=Job(self,self.done,self.failed)
        self.page=1
        self.pages=0
        self.ready=False
        self.image=None
        self.rows=[]
        self.current=None
        self.parts={}
        self.query=tk.StringVar()
        self.pending_page=None
        self.selected=tk.BooleanVar(value=False)
        self.title_text=tk.StringVar()
        self.name=tk.StringVar()
        self.note=tk.StringVar(value="正在获取当前视图和可见部件…")
        self.counter=tk.StringVar()
        self.step=hasattr(channel,"panel")
        panel=channel.panel if self.step else channel
        if self.step:
            from assembly import part_label
            src=app.sw_files.get(panel.step,(panel.step,))[0]
            self.items={i-1:[part_label(panel.names[i]),f"实体 {i}    {panel.sizes[i]} mm"] for i in panel.visible}
            self.chosen={i-1 for i in panel.selection()}
            cut=channel.cut
        else:
            src=channel.source
            self.items={}
            for i in panel.visible:
                n=panel.index.nodes[i]
                tag="  补显" if n.recovered else "  网格不全" if n.partial else ""
                self.parts[i]=" / ".join(n.path)
                self.items[i]=[Path(n.name).stem,n.path[-1]+"    "+n.config+tag]
            self.chosen=panel.selected.copy()
            cut=channel.cut_axis
        self.title_text.set(src.stem[:72])
        self.view="爆炸视图" if panel.amount else f"{cut} 剖切" if cut else "当前视图"
        self.selected.set(bool(self.chosen) and (len(self.chosen)>1 or len(self.items)>COUNT))
        body=ttk.Frame(self,padding=12)
        body.pack(fill="both",expand=True)
        top=ttk.Frame(body)
        top.pack(fill="x",pady=(0,8))
        ttk.Label(top,text="装配编号图",style="Heading.TLabel").pack(side="left")
        ttk.Entry(top,width=23,textvariable=self.title_text).pack(side="left",padx=8,expand=True,fill="x")
        ttk.Button(top,text="关闭",command=self.close).pack(side="right")
        self.export_button=ttk.Button(top,text="导出 PDF",style="Primary.TButton",command=self.export,state="disabled")
        self.export_button.pack(side="right",padx=5)
        self.csv_button=ttk.Button(top,text="明细 CSV",command=self.csv,state="disabled")
        self.csv_button.pack(side="right")
        self.filter=ttk.Checkbutton(top,text="只编号所选",variable=self.selected,command=self.populate,state="disabled")
        self.filter.pack(side="left")
        self.redraw=ttk.Button(top,text="更新预览",command=self.refresh,state="disabled")
        self.redraw.pack(side="left",padx=6)
        ttk.Label(body,textvariable=self.note,foreground="#1a578a",width=8,wraplength=round(1070*app.scale_ui)).pack(
            side="bottom",fill="x",pady=(8,0))
        left=ttk.Frame(body,width=round(260*app.scale_ui))
        left.pack(side="left",fill="y",padx=(0,12))
        left.pack_propagate(False)
        ttk.Label(left,text="查名称、层级或 #序号",foreground="#486580").pack(anchor="w",pady=4)
        row=ttk.Frame(left)
        row.pack(fill="x",pady=(0,5))
        self.search=ttk.Entry(row,textvariable=self.query,width=8)
        self.search.pack(side="left",fill="x",expand=True)
        self.search.bind("<Return>",self.first_match)
        self.bind("<Control-f>",self.find)
        ttk.Button(row,text="清空",width=-4,command=lambda:self.query.set("")).pack(side="right",padx=(5,0))
        self.locate_button=ttk.Button(left,text="回三维定位此件",command=self.locate,state="disabled")
        self.locate_button.pack(side="bottom",fill="x",pady=(6,0))
        self.table=tree(left,[("id","序号",56),("name","部件",180)],app.scale_ui)
        self.table.configure(selectmode="browse")
        self.table.bind("<<TreeviewSelect>>",self.pick)
        self.table.bind("<Return>",self.locate)
        self.table.bind("<Double-Button-1>",lambda e:self.locate() if self.table.identify_row(e.y) else None)
        self.query.trace_add("write",self.filter_list)
        row=ttk.Frame(left)
        row.pack(fill="x",pady=(7,0))
        entry=ttk.Entry(row,textvariable=self.name,width=10)
        entry.pack(side="left",fill="x",expand=True)
        entry.bind("<Return>",lambda _:self.rename())
        ttk.Button(row,text="改名",command=self.rename,width=-4).pack(side="right",padx=(5,0))
        right=ttk.Frame(body)
        right.pack(fill="both",expand=True)
        row=ttk.Frame(right)
        row.pack(side="bottom",fill="x",pady=(8,0))
        self.prev=ttk.Button(row,text="上一页",command=lambda:self.go(self.page-1),state="disabled")
        self.prev.pack(side="left")
        self.next=ttk.Button(row,text="下一页",command=lambda:self.go(self.page+1),state="disabled")
        self.next.pack(side="right")
        ttk.Label(row,textvariable=self.counter,anchor="center").pack(fill="x",expand=True)
        self.canvas=tk.Canvas(right,background="#e6edf6",highlightthickness=0)
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",self.paint)
        self.canvas.bind("<Button-1>",self.chart_pick)
        self.bind("<Prior>",lambda _:self.go(self.page-1))
        self.bind("<Next>",lambda _:self.go(self.page+1))
        self.title_text.trace_add("write",self.dirty)
        self.grab_set()
        self.deadline=self.after(45000,lambda:self.failed("获取三维视图超时。请关闭后再试。"))
        channel.send("numbered",self.root.name)

    def received(self,event):
        if event.get("numbered")!=self.root.name:
            return
        if self.deadline:
            self.after_cancel(self.deadline)
            self.deadline=None
        if "failure" in event:
            return self.failed(event["failure"])
        with Image.open(self.root/"view.png") as original:
            self.source_size=original.size
        self.anchors={int(k):v for k,v in event["anchors"].items() if int(k) in self.items}
        self.populate()

    def populate(self):
        ids=self.chosen if self.selected.get() else set(self.items)
        available=sorted(ids & self.anchors.keys())
        self.rows=[dict(id=i,key=k,anchor=self.anchors[k],name=self.items[k][0],detail=self.items[k][1])
                   for i,k in enumerate(available,1)]
        self.pending_page=None
        self.ready=False
        self.query.set("")
        scope=f"已编号 {len(self.rows)} 件    范围内 {len(ids)} 件    遮挡、过小或画面外 {len(ids)-len(self.rows)} 件"
        self.scope=scope+("    ·    三维显示网格" if not self.step else "    ·    STEP 实体")
        self.page=1
        self.refresh()

    def find(self,_=None):
        self.search.focus_set()
        self.search.selection_range(0,"end")
        return "break"

    def filter_list(self,*_):
        query=self.query.get().strip().casefold()
        self.current=None
        self.name.set("")
        self.locate_button.state(["disabled"])
        self.table.delete(*self.table.get_children())
        number=query.removeprefix("#")
        for row in self.rows:
            i=str(row["id"])
            labels=(row["name"],row["detail"],self.parts.get(row["key"],""))
            if query and i!=number and (query.startswith("#") or query not in " ".join(labels).casefold()):
                continue
            self.table.insert("","end",iid=i,values=(i,row["name"]))
        if self.ready:
            self.paint()
            self.hint()

    def first_match(self,_=None):
        ids=self.table.get_children()
        number=self.query.get().strip().removeprefix("#")
        if ids:
            iid=number if number in ids else ids[0]
            self.table.selection_set(iid)
            self.table.focus(iid)
            self.table.see(iid)
            self.table.focus_set()
        return "break"

    def locate(self,_=None):
        if self.current is None:
            return "break"
        key=self.current["key"]
        channel=self.channel
        self.close()
        channel.ghost=True
        if self.step:
            table=channel.panel.tree
            table.selection_set(str(key+1))
            table.see(str(key+1))
            table.focus(str(key+1))
            channel.push()
        else:
            channel.set_selection({key})
            channel.push(False)
        channel.send("fit")
        hint=channel.panel.note if self.step else channel.tip
        hint.set(f"已定位 {self.current['id']} 号。点空白处取消选择，或点「淡化其他」恢复。")
        return "break"

    def controls(self):
        prepared=hasattr(self,"anchors") and not self.job.proc
        for b,enable in [(self.filter,prepared and self.chosen),(self.redraw,prepared and self.rows),
                         (self.csv_button,self.ready),(self.export_button,self.ready),
                         (self.prev,self.ready and self.page>1),(self.next,self.ready and self.page<self.pages)]:
            b.state(["!disabled" if enable else "disabled"])

    def dirty(self,*_):
        self.ready=False
        self.controls()
        self.note.set("图名已改，点「更新预览」后导出。")

    def pick(self,_=None):
        picked=self.table.selection()
        if not picked:
            return
        self.current=self.rows[int(picked[0])-1]
        self.name.set(self.current["name"])
        self.locate_button.state(["!disabled"])
        page=1+(self.current["id"]-1)//COUNT
        if self.job.proc:
            self.pending_page=page
        elif self.ready:
            self.go(page)
            self.paint()
            self.hint()

    def rename(self):
        if self.job.proc or not self.current:
            return
        name=self.name.get().strip()
        if not name or not name.isprintable() or len(name)>100:
            self.note.set("请为部件填写不超过 100 字的名称。")
            return
        self.items[self.current["key"]][0]=self.current["name"]=name
        self.table.item(str(self.current["id"]),values=(self.current["id"],name))
        self.refresh()

    def go(self,page):
        if self.ready and 1<=page<=self.pages and page!=self.page:
            if self.current and 1+(self.current["id"]-1)//COUNT!=page:
                self.table.selection_remove(*self.table.selection())
                self.current=None
                self.name.set("")
                self.locate_button.state(["disabled"])
            self.run(dict(page=page,pages=self.pages))

    def refresh(self):
        if self.job.proc or not hasattr(self,"anchors"):
            return
        if not self.rows:
            self.image=None
            self.canvas.delete("all")
            return self.failed("所选件未露出表面。可取消「只编号所选」，或关闭后调整视角。")
        title=self.title_text.get().strip()
        if not title or len(title)>90 or not title.isprintable():
            return self.failed("请填写不超过 90 字的图名。")
        self.run(dict(rows=self.rows,title=title,scope=self.scope,view=self.view,page=self.page))

    def run(self,data):
        self.ready=False
        self.title_at_start=self.title_text.get()
        try:
            self.job.run(["/usr/bin/python3",Path(__file__).with_name("callout_report.py"),self.root],data,timeout=80)
            self.note.set("正在生成编号图和对应明细…")
            self.controls()
        except (OSError,ValueError) as exc:
            self.failed(str(exc))

    def done(self,text):
        data=json.loads(text)
        self.page,self.pages=data["page"],data["pages"]
        with Image.open(self.root/"preview.png") as image:
            self.image=image.convert("RGB")
        self.paint()
        self.counter.set(f"第 {self.page} / {self.pages} 页    ·    每页最多 {COUNT} 件")
        if self.title_at_start!=self.title_text.get():
            return self.dirty()
        self.ready=True
        self.controls()
        self.hint()
        page,self.pending_page=self.pending_page,None
        if page:
            self.go(page)

    def hint(self):
        if not self.ready:
            return
        if self.current is not None:
            key=self.current["key"]
            info=self.parts.get(key,self.current["detail"])
            self.note.set(f"#{self.current['id']}    "+(info if len(info)<=108 else "…"+info[-107:]))
        elif self.query.get().strip():
            self.note.set(f"查到 {len(self.table.get_children())} 件。选一行跳到对应页，搜索不会删减导出内容。")
        else:
            self.note.set(self.scope+"    点图中编号可选中。改名仅在本图生效。")

    def failed(self,message):
        self.ready=False
        self.note.set(message)
        self.controls()

    def paint(self,*_):
        if self.image is None:
            return
        w,h=self.canvas.winfo_width(),self.canvas.winfo_height()
        if min(w,h)<30:
            return
        img=self.image.copy()
        img.thumbnail((w,h),Image.Resampling.LANCZOS)
        self.photo=ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(w/2,h/2,image=self.photo)
        width,height=img.size
        ox,oy=(w-width)/2,(h-height)/2
        sx,sy=width/842,height/595
        first=(self.page-1)*COUNT
        _,_,_,points=layout(self.rows[first:first+COUNT],*self.source_size)
        self.targets={}
        for i,(x,y,cx,cy) in points.items():
            x,y,cx,cy=ox+sx*x,oy+sy*y,ox+sx*cx,oy+sy*cy
            top=oy+sy*(96+34.8*(i-first-1))
            bounds=(ox+sx*579,top,ox+sx*814,top+sy*33)
            self.targets[i]=(cx,cy,bounds)
            if self.current and self.current["id"]==i:
                for px,py,r in ((cx,cy,14*sx),(x,y,7*sx)):
                    self.canvas.create_oval(px-r,py-r,px+r,py+r,outline="#e27218",width=2)
                self.canvas.create_rectangle(*bounds,outline="#e27218",width=2)

    def chart_pick(self,event):
        if not self.ready or not hasattr(self,"targets"):
            return
        for i,(cx,cy,(x,y,x2,y2)) in self.targets.items():
            if (cx-event.x)**2+(cy-event.y)**2<=max(7,(y2-y)*.4)**2 or (x<=event.x<=x2 and y<=event.y<=y2):
                if not self.table.exists(str(i)):
                    self.query.set("")
                self.table.selection_set(str(i))
                self.table.see(str(i))
                self.table.focus(str(i))
                return

    def export(self):
        if not self.ready:
            return
        dest=filedialog.asksaveasfilename(parent=self,title="导出装配编号图",initialfile="装配编号图.pdf",
                                         defaultextension=".pdf",filetypes=[("PDF 图纸","*.pdf")])
        if dest:
            try:
                copy_result(self.root/"drawing.pdf",dest)
                self.note.set("已保存 "+str(dest))
            except (OSError,ValueError) as exc:
                self.note.set("导出失败。"+str(exc)[:110])

    def csv(self):
        if self.ready:
            try:
                target=write_table(self,"装配编号明细",[["序号","部件","实例信息","所在页","装配层级"],
                    *[[r["id"],r["name"],r["detail"],(r["id"]-1)//COUNT+1,
                       self.parts.get(r["key"],"")] for r in self.rows]])
                if target:
                    self.note.set("已保存 "+str(target))
            except (OSError,ValueError) as exc:
                self.note.set(str(exc))

    def close(self):
        if self.deadline:
            self.after_cancel(self.deadline)
        self.job.stop()
        self.channel.numbering=None
        self.temp.cleanup()
        self.destroy()
