"""看图和建模入门。所有入口都只准备文件或文字，由用户决定何时调用 AI。"""

from pathlib import Path
import tkinter as tk
from tkinter import ttk


DESCRIPTION=(
    "做一块长100、宽70、厚12毫米的长方形底座，四角R4。顶面正中做直径30、高8的圆柱凸台。"
    "中心开直径10的通孔，贯穿凸台和底座。右面开直径6、深15的盲孔，孔中心Y=20、Z=6。"
    "保留可修改的基体和加工特征。"
)


def guide(app):
    current=getattr(app,"guide_window",None)
    if current and current.winfo_exists():
        current.lift()
        current.focus_set()
        return current
    window=app.guide_window=tk.Toplevel(app)
    window.title("怎么用")
    window.transient(app)
    window.bind("<Escape>",lambda _:window.destroy())
    window.withdraw()
    body=ttk.Frame(window,padding=(16,12))
    body.pack(fill="both",expand=True)
    top=ttk.Frame(body)
    top.pack(fill="x",pady=(0,9))
    ttk.Label(top,text="先试一件事",style="Heading.TLabel").pack(side="left")
    ttk.Button(top,text="关闭",width=-4,command=window.destroy).pack(side="right")
    info=tk.StringVar(value="F9 切换界面    ·    Ctrl + K 找功能    ·    Ctrl + J 问 AI")
    width=min(round(445*app.scale_ui),max(230,window.winfo_screenwidth()-round(207*app.scale_ui)))

    def example():
        if app.new_ai():
            app.ai.example(DESCRIPTION)

    def run(fn):
        if app.task:
            info.set("正在处理文件。请等当前任务完成，或关闭帮助后点“取消”。")
            return
        window.destroy()
        fn()

    def plate_example():
        from part import linked_demo
        from tkinter import messagebox
        if (app.design.modified() or app.design.part!=app.design.saved) and not messagebox.askyesno(
                "练习零件","零件设计里有未保存的修改，仍要载入示例吗？",parent=app):
            return
        if app.design.commit(linked_demo()):
            app.edit_sources.pop("part",None)
            app.status.set("试试「尺寸配置」切换长板和短板。用 Ctrl + S 可另存一份。")

    docs=Path(__file__).resolve().parents[1]/"docs"
    tutorial=docs/"本机/快速上手.pdf"
    if not tutorial.is_file():
        tutorial=docs/"快速上手.pdf"
    if tutorial.is_file():
        window.tutorial=ttk.Button(top,text="图文教程",command=lambda:run(lambda:app.load(tutorial)))
        window.tutorial.pack(side="right",padx=(0,6))

    holder=ttk.Frame(body)
    holder.pack(fill="both",expand=True)
    canvas=tk.Canvas(holder,borderwidth=0,highlightthickness=0,width=1,height=1)
    canvas.pack(side="left",fill="both",expand=True)
    rows=ttk.Frame(canvas)
    frame=canvas.create_window(0,0,window=rows,anchor="nw")
    buttons=[]
    for name,tip,label,fn in [
        ("打开图纸或模型","左键拖动，滚轮缩放。按 Ctrl + D 固定到首页。\nPDF 按 Ctrl + F 查文字，F3 看下一处。","打开文件",app.choose),
        ("在文件夹里找零件","选最外层文件夹，输入名称的一部分。\n双击打开，按 Ctrl + 回车可单独开窗口。","找零件",app.browser.find_in_folder),
        ("量孔距和间距","STEP 选“只选圆心”，每点两个孔记一条。\n点“记住标注”可下次恢复，按 F12 存标注图。","量尺寸",app.choose_measure),
        ("对照两版图纸","首页点“同窗对照”选两份图，可同步旋转和缩放。\n点“叠加”看看哪里变了。","对照示例",app.pair_demo),
        ("查元件和资料","在“部件”里选一件，点“元件资料”关联手册。\n按 Ctrl + Shift + J 查 PDF，点“试用示例”练习。","元件清单",app.show_library),
        ("画日志曲线","拖入 CSV 或 TSV，勾选数据列，左键框选放大。\n点“两点差值”比较 A、B。可以先试用示例。","日志曲线",app.show_logs),
        ("查看 SolidWorks 原件","点「设计树」查特征和明细。装配树双击定位零件。\n在「部件」选中后点「另开」可单独查看三维。","打开模型",app.choose),
        ("对照编号找零件","在「部件」里打开「装配编号图」，按名称或 #序号查找。\n点图中编号，再点「回三维定位此件」。","收纳盒示例",
          lambda:app.load(docs/"示例/08-收纳盒装配.step")),
        ("核对安装位置和方向","在「部件」选相机或电机，点「安装坐标」。\n也能在测量时依次取原点、X 正向和 Y 正侧三个点。","打开模型",app.choose),
        ("把安装孔带进草图","测量中选圆心，取点后点「孔位做板」。\nSTEP 也可从「质量属性 → 整圆孔壁」多选生成。","打开样件",
          lambda:app.load(docs/"示例/02-沉孔槽板.step")),
        ("同一块板做多种尺寸","在「零件设计」用草图约束固定孔距或边距。\n点「尺寸配置」可切换规格，批量导出模型和图纸。","联动四孔板",
          plate_example),
        ("做钣金安装支架","在模板上改直段和折角，按 Ctrl + B 更新。\n点展开图放孔，保存工程或导出 STEP、DXF 和折弯表。","钣金支架",app.start_sheet),
        ("检查装配运动","打开 STEP 装配，在「部件」里选移动的零件。\n点「运动检查」设置方向和行程，检查各个位置。","打开装配",app.choose),
        ("估算零件变形","单件 STEP 或钣金支架点「静力分析」。\n先点固定面，再点受力面，核对材料和合力后求解。","打开零件",app.choose),
        ("需要时再用 AI","看图时按 Ctrl + J 提问。按 F9 切到完整界面可建模。\n填入例句后，按 Ctrl + 回车才会发出生成请求。","填入例句",example),
    ]:
        ttk.Separator(rows).pack(fill="x")
        row=ttk.Frame(rows)
        row.pack(fill="x",pady=1 if app.winfo_screenheight()/app.scale_ui<805 else 4)
        button=ttk.Button(row,text=label,width=-6,command=lambda f=fn:run(f))
        button.pack(side="right",padx=(14,0))
        buttons.append(button)
        text=ttk.Frame(row)
        text.pack(side="left",expand=True,fill="x")
        ttk.Label(text,text=name,font=("Sans",10,"bold"),foreground="#142641").pack(anchor="w")
        ttk.Label(text,text=tip,foreground="#526783",font=("Sans",10),wraplength=width).pack(anchor="w",pady=(1,0))
    ttk.Separator(body).pack(fill="x")
    ttk.Label(body,text="SolidWorks 保存网格上的读数仅供参考。确定安装尺寸请核对 STEP 实体或标注图。",
              wraplength=width+round(116*app.scale_ui)).pack(anchor="w",pady=(10,3))
    ttk.Label(body,textvariable=info,foreground="#1463ce",wraplength=width+round(116*app.scale_ui),
              font=("Sans",9)).pack(anchor="w")
    window.update_idletasks()
    sw,sh=window.winfo_screenwidth(),window.winfo_screenheight()
    h=rows.winfo_reqheight()
    visible=max(round(136*app.scale_ui),sh-100-window.winfo_reqheight())
    canvas.configure(width=rows.winfo_reqwidth(),height=min(h,visible),scrollregion=canvas.bbox("all"),
                     yscrollincrement=round(18*app.scale_ui))
    canvas.bind("<Configure>",lambda e:canvas.itemconfigure(frame,width=e.width))
    rows.bind("<Configure>",lambda _:canvas.configure(scrollregion=canvas.bbox("all")))
    if h>visible:
        scroll=ttk.Scrollbar(holder,command=canvas.yview)
        scroll.pack(side="right",fill="y")
        canvas.configure(yscrollcommand=scroll.set)
        window.bind("<Button-4>",lambda _:canvas.yview_scroll(-3,"units"))
        window.bind("<Button-5>",lambda _:canvas.yview_scroll(3,"units"))
        window.bind("<Prior>",lambda _:canvas.yview_scroll(-1,"pages"))
        window.bind("<Next>",lambda _:canvas.yview_scroll(1,"pages"))
        def reveal(event,content_height=h):
            y=event.widget.master.winfo_y()
            if y<canvas.canvasy(0) or y+event.widget.master.winfo_height()>canvas.canvasy(canvas.winfo_height()):
                canvas.yview_moveto(y/max(content_height,1))
        for button in buttons:
            button.bind("<FocusIn>",reveal)
    window.update_idletasks()
    w,h=window.winfo_reqwidth(),window.winfo_reqheight()
    x=max(0,min(sw-w,app.winfo_rootx()+(app.winfo_width()-w)//2))
    y=max(0,min(sh-h-60,app.winfo_rooty()+(app.winfo_height()-h)//2))
    window.geometry(f"+{x}+{y}")
    window.resizable(False,False)
    window.deiconify()
    window.actions=buttons
    return window
