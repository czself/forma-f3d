"""装配中直接引用本机工程和实体文件。临时 STEP 只写入装配会话目录。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import layout_model as model
from local_tools import geometry,instance_name

GROUPS=[
    ("STEP","step stp"),("板件和钣金","fpart ffsheet"),("模型与子装配工程","ff3d ffasm"),
    ("SolidWorks 实体","sldprt sldasm"),("其他实体","igs iges brep")
]
ALL=" ".join(ext for _,ext in GROUPS)
FILTERS=[(key," ".join("*."+t for e in exts.split() for t in (e,e.upper())))
         for key,exts in [("零件或子装配",ALL),*GROUPS]]


def choose_config(parent,source):
    """Return False on cancel, None for the current design, or the picked variant."""
    if source.suffix.lower()!=".fpart":
        return None
    import tkinter as tk
    from tkinter import ttk
    from properties_panel import tree
    from part import Part
    from part_configs import variants
    if source.is_symlink() or not source.is_file() or source.stat().st_size>model.MAX_INPUT:
        raise ValueError("请打开本地板件工程。")
    part=Part.loads(source.read_text(encoding="utf-8"))
    if not part.configurations:
        return None
    win=tk.Toplevel(parent)
    win.title("选用尺寸配置")
    win.transient(parent)
    win.result=False
    body=ttk.Frame(win,padding=14)
    body.pack(fill="both",expand=True)
    ttk.Label(body,text=source.name[:50],style="Heading.TLabel").pack(anchor="w")
    ttk.Label(body,text="选中一行并双击或按回车。尺寸单位为 mm，原件保持不变。").pack(anchor="w",pady=(4,10))
    cols=[("name","尺寸配置",210),("width","板长 / 直径",105),("height","板宽",86),("depth","厚度",70)]
    owner=getattr(parent,"owner",parent)
    table=win.table=tree(body,cols,owner.app.scale_ui)
    table.configure(selectmode="browse",height=min(9,len(part.configurations)+1))
    rows=variants(part)
    for i,v in enumerate(rows):
        table.insert("","end",iid=str(i),values=(v["name"],f"{v['width']:g}",
                     "—" if part.profile=="circle" else f"{v['height']:g}",f"{v['depth']:g}"))
    table.selection_set("0")
    table.focus("0")
    def finish(_=None):
        if table.selection():
            win.result=rows[int(table.selection()[0])]["name"]
            win.destroy()
    table.bind("<Double-Button-1>",lambda e:finish() if table.identify_row(e.y) else None)
    win.bind("<Return>",finish)
    win.bind("<Escape>",lambda _:win.destroy())
    row=ttk.Frame(body)
    row.pack(fill="x",pady=(10,0))
    ttk.Button(row,text="使用此配置",style="Primary.TButton",command=finish).pack(side="right")
    ttk.Button(row,text="取消",command=win.destroy).pack(side="right",padx=5)
    win.update_idletasks()
    w,h=win.winfo_reqwidth(),win.winfo_reqheight()
    x=parent.winfo_rootx()+(parent.winfo_width()-w)//2
    y=parent.winfo_rooty()+(parent.winfo_height()-h)//2
    win.geometry(f"+{max(0,min(x,win.winfo_screenwidth()-w-10))}+{max(0,min(y,win.winfo_screenheight()-h-45))}")
    previous=win.grab_current()
    win.grab_set()
    table.focus_set()
    parent.wait_window(win)
    if previous and previous.winfo_exists():
        previous.grab_set()
    return win.result


def execute(command,env,timeout,payload=None,*,cwd=None):
    # Inherit the parent job's process group. The Cancel button ends the whole import.
    result=subprocess.run(command,env=env,cwd=cwd,input=json.dumps(payload),text=True,
                          timeout=timeout,capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.strip()[:186] or "原件没有可用于装配的实体。")
    return json.loads(result.stdout)


def stage(work,source,asset,config=None):
    src=Path(source)
    ext=src.suffix.lower()
    if (src.is_symlink() or not src.is_file() or src.name.startswith("~$") or
            ext[1:] not in ALL.split()):
        raise ValueError("请选择本机实体文件或工程。")
    if ext in (".step",".stp"):
        return model.copy_source(work,src,asset)
    with tempfile.TemporaryDirectory(dir=work) as d:
        temp=Path(d)
        if ext in (".sldprt",".sldasm"):
            from sw_import import read_sw
            result=read_sw(src,temp,"solid")
            if not result.get("complete") or result.get("type")!="step":
                raise ValueError("无法完整读取 SolidWorks 实体。请用原件导出的 STEP。")
            return model.copy_source(work,temp/"model.step",asset)
        if ext in (".iges",".igs",".brep"):
            from convert_model import convert
            step=temp/"model.step"
            convert(src,step)
            return model.copy_source(work,step,asset)
        if ext in (".fpart",".ff3d",".ffasm") and src.stat().st_size>257*model.MB:
            raise ValueError("单个工程超过 257 MB。")
        with geometry(src,None,execute,configuration=config) as (step,_):
            return model.copy_source(work,step,asset)


if __name__=="__main__":
    try:
        items=json.load(sys.stdin)
        for item in items:
            stage(Path.cwd(),item["path"],item["asset"],item["configuration"])
        print(json.dumps({"count":len(items)}))
    except subprocess.TimeoutExpired:
        sys.exit("读取超时，原装配未修改。请尝试打开单件或另存为 STEP。")
    except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError) as exc:
        sys.exit(str(exc)[:180] or "无法读取原件。")
