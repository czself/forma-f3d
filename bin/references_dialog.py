"""生成前逐张核对和整理参考图的顺序。"""

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk


def show_list(app):
    refs = app.refs
    if not refs.items:
        return
    window=tk.Toplevel(app)
    window.title("管理参考图")
    window.transient(app)
    window.grab_set()
    panel=ttk.Frame(window,padding=14)
    panel.pack(fill="both",expand=True)
    ttk.Label(panel,text="发送给 AI 的参考图",style="Heading.TLabel").pack(anchor="w")
    ttk.Label(panel,text="按列表顺序发送。描述里可以写“以图 1 的尺寸为准，图 2 看外形”。",
              foreground="#526783").pack(anchor="w",pady=6)
    area=ttk.Frame(panel)
    area.pack(fill="both",expand=True)
    table=ttk.Treeview(area,show="headings",columns=("index","file"),height=6,selectmode="browse")
    for col,name,size in (("index","顺序",52),("file","图片 / 图纸页",260)):
        table.heading(col,text=name)
        table.column(col,width=round(size*app.scale_ui),anchor="w",minwidth=40)
    table.pack(side="left",expand=True,fill="both")
    size=round(190*app.scale_ui)
    preview=tk.Canvas(area,highlightthickness=0,width=size,height=size,bg="#eaf1fa")
    preview.pack(side="right")
    buttons=ttk.Frame(panel)
    buttons.pack(fill="x",pady=(10,0))

    def index():
        return int(table.selection()[0]) if table.selection() else refs.position

    def redraw(event=None):
        if not refs.items:
            return
        ref=refs.items[index()]
        preview.delete("all")
        try:
            with Image.open(ref.image) as img:
                img.draft("RGB",(size,size))
                image=ImageOps.exif_transpose(img)
                image.thumbnail((size-12,size-12))
                preview.pic=ImageTk.PhotoImage(image)
            preview.create_image(size/2,size/2,image=preview.pic)
        except (OSError,ValueError,Image.DecompressionBombError):
            preview.create_text(size/2,size/2,text="无法打开，请移除")

    def refresh():
        table.delete(*table.get_children())
        for i,r in enumerate(refs.items):
            table.insert("","end",iid=str(i),values=(i+1,r.label))
        table.selection_set(str(refs.position))
        table.see(str(refs.position))
        redraw()

    def edit(delta):
        refs.position=index()
        if delta:
            refs.reorder(delta)
        else:
            refs.remove()
        app.ai_version+=1
        if refs.items:
            refresh()
        else:
            window.destroy()
            app.show_ai()

    def close(event=None):
        chosen=index()
        window.destroy()
        app.change_reference(chosen-refs.position)

    for label,delta in (("上移",-1),("下移",1),("移除",0)):
        ttk.Button(buttons,text=label,width=-4,command=lambda d=delta:edit(d)).pack(side="left",padx=(0,4))
    ttk.Button(buttons,text="查看所选图片",command=close,style="Primary.TButton").pack(side="right")
    table.bind("<<TreeviewSelect>>",redraw)
    table.bind("<Double-1>",close)
    window.bind("<Return>",close)
    window.bind("<Escape>",close)
    window.protocol("WM_DELETE_WINDOW",close)
    refresh()
    return window
