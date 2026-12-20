"""看图优先的桌面导航、文件标签和命令查找。只记录本窗口里的文件。"""

from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk

from guide import guide
from model_settings import settings_dialog
import pinned_files
import parts_library

ROOT=Path(__file__).resolve().parent.parent
INK="#112640"
SLATE="#526981"
NAVY="#10263f"
BLUE="#1262cb"
TINT="#e7f1ff"
PAPER="#f1f5fa"
WHITE="#ffffff"
VIEWS=("正视","右视","俯视","轴测","正交","左视","后视","仰视","复位","四视图","适合窗口")
# Show complete descriptions in the command finder. Menu and button labels stay short.
TIPS={
    "安装坐标":"读取部件的相对位置和朝向，或用三个测量点建立坐标系，复制 JSON / URDF",
    "装配编号图":"按当前视角生成部件序号和明细，可用爆炸视图，支持 PDF 与 CSV",
    "另开":"将选中的三维网格单独开窗，保留总装位置，无需原零件    Ctrl + 回车",
    "元件资料":"为选中件登记型号、数量和关联手册，或查看已有记录",
    "元件清单":"按项目查元件，关联本机手册和图纸，或导入导出 CSV    Ctrl + I",
    "资料问答":"先在本机查 PDF 文字，勾选摘录后再决定是否提问    Ctrl + Shift + J",
    "日志曲线":"打开 CSV 或 TSV，选列查看曲线、数据间隔和选段统计    Ctrl + L",
    "核对资料版本":"比对清单中资料的文件内容，检查缺失或变更",
    "批注":"在页面副本上画箭头、圈出区域或写中文备注",
    "继续批注":"恢复刚才交给 AI 读图的批注副本",
    "核对结果":"查看本次生成的尺寸、差异和待确认项，可将修订要求带回 AI",
    "查找文字":"在 PDF 本页或全文搜索文字和尺寸，点击结果定位    Ctrl + F",
    "图层":"显示或隐藏 DXF 图层    Ctrl + F",
    "保存当前图层图片":"只将当前显示的图层另存为 PNG",
    "质量属性":"选择实体填写密度，计算质量、重心、惯量，查看整圆孔壁并导出 CSV 表",
    "孔位做板":"选圆心后，按测量记录中的孔距做可编辑的安装板",
    "尺寸配置":"同一份草图保存多种尺寸，切换配置并批量生成 STEP、DXF、PDF",
    "草图约束":"锁定孔距、板边距离、中心和孔径，编辑水平、等径、对称或均布关系",
    "新建装配":"放入 STEP，移动、旋转和对齐零件，或由 AI 定位",
    "加入装配":"用当前 STEP 开始装配，随后可以添加其他零件",
    "转换格式":"将当前模型另存为其他格式，支持 STEP、IGES、BREP 和网格",
    "批量转换":"选择本机文件批量导出，原件不变",
    "打包装配":"检查装配引用，连同零件另存 ZIP，原件不变",
    "部件":"打开装配树，选择、隐藏或单独查看部件",
    "框选部件":"左键拖过要选的可见表面。也可以直接 Shift 拖框，按 Ctrl 追加。",
    "剖面图":"沿 X、Y 或 Z 轴求真实截面，显示面积和形心并导出 PDF 或 DXF",
    "修改并放回":"选中一个 STEP 实体，修改、移动或替换后检查整份装配，再另存新文件",
    "同窗对照":"并排看两份文件，可同步旋转、缩放或叠加。Ctrl + Shift + D",
    "更换 B":"选择另一份模型、图纸或图片来对照",
    "AI 看对照":"只取当前画面，核对后再向 AI 提问",
    "命名视图":"保存和恢复当前的角度、缩放与可见部件    F8",
    "高清图册":"按当前模型生成五页高清 PDF",
    "三视图":"在本机生成或打开尺寸图纸",
    "图上测距":"按图上已知尺寸校准距离，再量两点",
    "测量":"选择表面、孔或两点，查看距离与夹角",
    "留存三维":"把当前三维网格和装配树保存在本机，单独留存一份看图副本",
    "查看留存":"打开上次留存的三维视图，文件变更后仅可手动查看",
    "看原文件":"从 SolidWorks 原件重新读取保存网格，不替换留存视图",
    "补查引用":"继续查找其他原零件或子装配中的显示数据",
    "配套 STEP":"查找同一目录中的同名 STEP 或 STP 文件",
    "静力分析":"点选固定面和受力面，计算单个实体上的位移和等效应力",
    "运动检查":"平移或旋转选中部件，查看沿途采样位置的接触和干涉",
    "近似测距":"选择网格上的表面点或顶点，每两个点记一条近似尺寸",
    "设计树":"查看原生文件保存的特征、尺寸、配置、材料和自定义属性",
    "配套图纸":"查找同名的 SolidWorks 工程图、PDF 或 DXF",
    "配套模型":"查找原图对应的三维模型",
    "图页列表":"查看保存的图页、图幅和比例",
    "清晰图纸":"查找这份工程图对应的 PDF 或 DXF",
    "查图中文字":"查找原生图纸中可读取的文字和尺寸   Ctrl + F",
    "AI 读图":"查看发送范围并向 AI 提问",
    "问当前视图":"从当前角度取图，可预览、另存或提问",
    "AI 参考建模":"以模型的多视图为参考描述新设计",
    "AI 看所选":"单独显示选中的部件，取图后再提问",
    "AI 读所选":"本机提取所选实体，仅用它们的几何摘要提问",
    "框选读图":"在图上拖动矩形，只问框里的内容",
    "单独打开":"在独立窗口打开所选实体的临时 STEP",
    "AI 修改":"输入中文要求，生成新版本，保留原件",
    "添加特征":"编辑拉伸、旋转、扫描、放样、孔槽、凸台、抽壳和倒角",
    "剖切":"逐次切换剖面轴向，再次切换可关闭剖切",
    "层级":"切换显示层级",
    "独立 F3D":"使用独立的 F3D Clip 查看器打开",
    "快速三维":"读取 SolidWorks 文件里保存的三角网格",
    "转为实体":"尝试提取 STEP 实体，大装配可能耗时较长",
    "爆炸视图":"分开展示部件，原始位置不会改变",
    "按原图显示":"恢复图中保存的隐藏状态",
    "文件列表":"按类型筛选，找到其他文件，或另开窗口",
    "新窗口打开":"在独立窗口打开原件，与当前视图对照",
    "打开文件夹":"浏览目录中的模型、图纸和图片",
    "另存副本":"复制当前原件，不包含装配引用的其他文件",
    "历史记录":"找回本地建模版本",
    "存图":"将当前三维画面保存为 PNG",
    "−":"沿剖切轴反向移动剖面",
    "+":"沿剖切轴正向移动剖面",
}
ALIASES={
    "配套 STEP":"同名 stp step 实体 另存 高清",
    "补查引用":"恢复 缺件 补齐 完整",
    "安装坐标":"坐标系 位姿 相机 电机 雷达 外参 四元数 朝向 RPY URDF XYZ 三点",
    "装配编号图":"爆炸图 气泡 序号 标号 编号图 明细图 组装图 安装图 零件图 图册",
    "孔位做板":"安装板 转接板 孔距 螺丝孔 底板 孔位 生成",
    "尺寸配置":"配置管理 多个规格 多版本 配置表 设计表 批量导出 尺寸表 系列零件",
    "草图约束":"参数 关联 联动 几何关系 尺寸驱动 孔距 等径 等距 对称 水平 竖直 锁定 固定 边距",
    "静力分析":"有限元 网格 仿真 力学 受力 挠度 载荷 强度 位移 应力 变形 云图 FEA FEM CalculiX",
    "运动检查":"运动仿真 移动 旋转 碰撞 干涉 滑动 机构 运动算例 间隙",
    "两件间距":"最短距离 最近距离 间隙 碰撞 网格 表面间距",
    "装配明细":"BOM 零件清单 材料表 用量 隐藏件 配置 引用",
    "近似测距":"表面 顶点 XYZ 测量 角度 平行面 近似尺寸 导出标注",
    "设计树":"特征树 SolidWorks 原生 属性 配置 材料 质量 查看尺寸 零件信息 设计记录 文件信息",
    "配套图纸":"关联 查看图纸 PDF DXF SLDDRW",
    "配套模型":"关联 打开模型 SLDPRT SLDASM STEP",
    "图页列表":"SLDDRW 图幅 比例 多页 图纸",
    "清晰图纸":"高清 PDF DXF 图纸",
    "查图中文字":"搜索 SLDDRW 工程图 文字 尺寸",
    "元件清单":"电控 电子 元器件 物料 资料 电路 手册 原理图 接线图 型号 清单 BOM",
    "资料问答":"AI 数据手册 资料 文献 跨页 问 PDF 引用 说明书",
    "日志曲线":"时序 日志 CSV TSV 数据 可视化 折线 统计 波形",
    "核对资料版本":"检查 关联 文件 更新 变化 资料 版本核对",
    "精简看图":"简洁 简单 极简 简化 界面 F9",
    "完整界面":"还原 恢复 设计 界面 F9",
    "部件":"装配 文件树 组件 选择 零件树 隐藏 分解 装配树",
    "框选部件":"选择零件 多选 部件 组件 鼠标 拖框 选区",
    "剖面图":"切面 截面 断面 剖视 面积 形心 剖切 DXF PDF 明细",
    "修改并放回":"换件 替换实体 修改单件 编辑零件 移动旋转 原位修改 放回装配 AI局部修改",
    "同窗对照":"左右 分屏 双窗口 双图 比较 同步 联动 同比例 图纸 叠加",
    "命名视图":"收藏 视角 保存 恢复 书签 F8",
    "测量":"测距 尺寸 量尺寸 距离 角度 孔距", "另存副本":"复制 备份 另存为",
    "保存":"另存为 工程", "三视图":"投影 pdf 视图", "框选读图":"裁剪 识别 局部",
    "新窗口打开":"独立 单独打开", "另开":"新窗口 单独打开 网格 分离 总装 独立", "单独看":"隔离", "复位":"还原 适应 重置",
    "按原图显示":"隐藏件", "高清图册":"pdf 多视图 工程图", "正交":"透视 投影",
    "所在目录":"打开位置 文件夹", "存图":"截图 保存 png", "AI 读图":"识别 问题 提问",
    "打开文件":"open", "剖切":"切面 剖面 内部 截面", "命令搜索":"查找",
    "清单 CSV":"bom 明细 材料表", "部件清单 CSV":"bom 明细 材料表",
    "核对结果":"验证 生成结果 复核 要求 外形尺寸 校对 生成报告",
    "查找文字":"文字 搜索 查找 页内查找 全文查找 文本 pdf", "图层":"dxf 隐藏 显示",
    "质量属性":"物理属性 重量 密度 材料 重心 惯性 惯量 面积 体积 孔表 csv",
    "添加特征":"轮廓 拉伸 旋转凸台 拉伸切除 放样 扫描 孔向导 直孔 圆柱沉孔 锥形沉头孔 阵列 镜像 抽壳 倒角",
    "钣金支架":"折弯 展开 板金 钣金 长圆孔 DXF 角码 支架 K因子 ffsheet",
    "明细表":"工程图 SLDDRW BOM 材料表 数量",
    "新建装配":"组合 文件 合并 组装 配合 对齐 STEP 摆放 AI 定位 ffasm 同轴 重合 平行",
    "加入装配":"组合 文件 合并 组装 配合 对齐 STEP 摆放 AI 定位 ffasm",
    "批注":"圈画 画笔 注释 箭头 文字 标记 评审 保存图片 ffmark","继续批注":"恢复 标记",
    "转换格式":"格式转换 导出 另存 stl 3mf obj glb png svg step iges brep",
    "批量转换":"批量导出 转换格式 多文件",
    "模型设置":"接口 供应商 cc switch 模型配置", "怎么用":"说明 教程 帮助 文档",
    "AI 生成":"建模 文生图 文生模型", "版本对比":"比较 差异", "对比上一版":"比较 差异",
}


def trim(name,limit):
    if len(name)<=limit:
        return name
    tail=min(max(len(Path(name).suffix),4),max(4,limit//2))
    return name[:limit-tail-1]+"…"+name[-tail:]


def popup(parent,entries,anchor,event=None):
    old=getattr(parent,"_popup",None)
    if old and old.winfo_exists():
        old.destroy()
    menu=parent._popup=tk.Menu(parent,tearoff=False,bd=1,relief="solid",background=WHITE,
                               activebackground=TINT,activeforeground="#084ca4",foreground=INK,
                               font=("Sans",10),activeborderwidth=5)
    for entry in entries:
        if entry is None:
            menu.add_separator()
        else:
            title,callback,*extra=entry
            menu.add_command(label=title,command=callback,accelerator=extra[0] if extra else "",
                             state="normal" if callback else "disabled")
    x,y=(event.x_root,event.y_root) if event else (anchor.winfo_rootx(),anchor.winfo_rooty()+anchor.winfo_height())
    menu.update_idletasks()
    available=max(270,menu.winfo_screenheight()-95)
    if menu.winfo_reqheight()>available:
        # Split at command boundaries so even the bottom entries are reachable on
        # short displays. Keep native menu navigation and all keyboard bindings.
        n=menu.index("end")
        if n is not None:
            y_positions=[menu.yposition(i) for i in range(n+1)]+[menu.winfo_reqheight()]
            level=y_positions[0]
            for i in range(1,n+1):
                if menu.type(i)=="separator":
                    continue
                end=y_positions[i+1]
                if end-level>available:
                    level=y_positions[i]
                    menu.entryconfigure(i,columnbreak=True)
            menu.update_idletasks()
    if not event:
        root=anchor.winfo_toplevel()
        x=max(0,min(x,root.winfo_rootx()+root.winfo_width()-menu.winfo_reqwidth()-5))
    try:
        menu.tk_popup(x,y)
    finally:
        menu.grab_release()
    return "break"


def simple(parent,label,callback,bg=WHITE,fg=INK,hover=TINT,active=None,pad=12,bold=False,**kw):
    return tk.Button(parent,text=label,command=callback,bd=0,relief="flat",highlightthickness=0,
                     font=("Sans",10,"bold" if bold else "normal"),takefocus=True,
                     cursor="hand2",bg=bg,fg=fg,activebackground=hover,activeforeground=active or fg,
                     padx=pad,**kw)


class Hint:
    def __init__(self,app):
        self.app=app
        self.timer=self.hint=None

    def bind(self,button,text):
        if text:
            button.bind("<Enter>",lambda _:self.wait(button,text),add="+")
            for event in ("<Leave>","<ButtonPress>","<Unmap>","<Destroy>"):
                button.bind(event,self.stop,add="+")

    def wait(self,button,text):
        self.stop()
        self.timer=self.app.after(560,lambda:self.show(button,text))

    def show(self,button,text):
        self.timer=None
        if not button.winfo_ismapped():
            return
        w=self.hint=tk.Toplevel(self.app)
        w.wm_overrideredirect(True)
        w.withdraw()
        tk.Label(w,text=text,fg=WHITE,bg="#263f60",justify="left",padx=10,pady=6,
                 wraplength=round(320*self.app.scale_ui),font=("Sans",9)).pack()
        w.update_idletasks()
        x=min(button.winfo_rootx(),w.winfo_screenwidth()-w.winfo_reqwidth()-12)
        y=button.winfo_rooty()+button.winfo_height()+5
        w.geometry(f"+{max(0,x)}+{y}")
        w.deiconify()

    def stop(self,_=None):
        if self.timer:
            self.app.after_cancel(self.timer)
            self.timer=None
        if self.hint:
            self.hint.destroy()
            self.hint=None


class Start:
    def __init__(self,ui,home):
        self.ui=ui
        self.home=home
        app=ui.app
        home.configure(bg=PAPER)
        s=app.scale_ui
        unit=lambda n:round(s*n)
        wrap=unit(376)
        center=self.center=tk.Frame(home,bg=PAPER)
        center.place(relx=.5,rely=.49,anchor="center")
        top=tk.Frame(center,bg=PAPER)
        top.pack(fill="x",pady=(0,unit(15)))
        tk.Label(top,text="开始看图",bg=PAPER,fg=INK,font=("Sans",20,"bold")).pack(side="left")
        simple(top,"怎么用   F1",lambda:guide(app),PAPER,BLUE).pack(side="right",anchor="s")
        main=tk.Frame(center,bg=WHITE,highlightthickness=1,highlightbackground="#d7e3f0")
        main.pack(fill="x")
        left=tk.Frame(main,bg=WHITE,padx=unit(25),pady=unit(23))
        left.pack(side="left",fill="both",expand=True)
        tk.Label(left,text="把文件拖到这里" if app.drop_enabled else "打开模型或图纸",
                 font=("Sans",15,"bold"),anchor="w",bg=WHITE,fg=INK).pack(anchor="w")
        tk.Label(left,text="SolidWorks   ·   STEP   ·   3MF   ·   PDF   ·   DXF   ·   图片",
                 font=("Sans",9),fg=SLATE,bg=WHITE,justify="left",wraplength=wrap).pack(anchor="w",pady=(6,unit(20)))
        self.open=simple(left,"打开文件                             Ctrl + O",app.choose,BLUE,WHITE,"#0952b6",
                         pad=18,anchor="w",pady=unit(11),bold=True)
        self.open.pack(fill="x")
        row=tk.Frame(left,bg=WHITE)
        row.pack(fill="x",pady=(unit(8),unit(12)))
        simple(row,"打开文件夹",app.browser.show_folder,"#eef4fc",pad=6,pady=unit(8)).pack(side="left",fill="x",expand=True)
        simple(row,"粘贴截图  Ctrl + V",app.paste,"#eef4fc",pad=6,pady=unit(8)).pack(side="right",fill="x",expand=True,padx=(8,0))
        self.note=tk.Label(left,bg=WHITE,fg=SLATE,justify="left",font=("Sans",9),wraplength=wrap,
                           text="同时选中多份文件，就能切换标签查看。")
        self.note.pack(anchor="w",pady=(4,2))
        panel=tk.Frame(main,bg="#ebf2fa",width=unit(360),height=unit(255),cursor="hand2")
        panel.pack(side="right",fill="both")
        panel.pack_propagate(False)
        example=lambda:app.load(ROOT/"docs/示例/06-侧孔底座.step")
        desc=tk.Frame(panel,bg="#ebf2fa",padx=unit(16))
        desc.pack(side="bottom",fill="x",pady=(3,unit(10)))
        tk.Label(desc,text="示例   /   侧孔底座",font=("Sans",10,"bold"),bg="#ebf2fa",fg=INK).pack(side="left")
        simple(desc,"打开示例  →",example,"#ebf2fa",BLUE,pad=4).pack(side="right")
        try:
            with Image.open(ROOT/"examples/overview.png") as img:
                img.thumbnail((unit(280),unit(181)),Image.Resampling.LANCZOS)
                self.photo=ImageTk.PhotoImage(img,master=home)
            tk.Label(panel,bg="#ebf2fa",image=self.photo,bd=0).pack(expand=True,pady=(unit(10),0))
        except OSError:
            pass
        for child in (panel,*panel.winfo_children()):
            child.bind("<Button-1>",lambda _:example())
        bottom=self.bottom=tk.Frame(center,bg=PAPER)
        bottom.pack(fill="x",pady=(unit(14),0))
        cards=[
            ("找零件","按文件名搜索子文件夹",app.browser.find_in_folder),
            ("量尺寸","打开 STEP，量孔距和间距",app.choose_measure),
            ("同窗对照","两份图同步旋转、缩放",app.choose_pair),
            ("元件清单","查型号、数量和关联资料",app.show_library),
            ("资料问答","查 PDF 文字，点引用看原页",app.ask_manual),
            ("日志曲线","拖入 CSV，或试用示例",app.show_logs),
        ]
        self.shortcuts={}
        for i,(title,tip,fn) in enumerate(cards):
            cell=tk.Frame(bottom,bg=WHITE,padx=unit(14),pady=unit(10),cursor="hand2",
                          highlightbackground="#d7e3f0",highlightthickness=1)
            row,col=divmod(i,3)
            cell.grid(row=row,column=col,sticky="nsew",padx=(0,unit(10) if col<2 else 0),pady=(unit(9) if row else 0,0))
            bottom.columnconfigure(col,weight=1,uniform="equal")
            self.shortcuts[title]=cell
            cell.configure(takefocus=True,highlightcolor=BLUE)
            cell.bind("<Return>",lambda _,f=fn:f())
            cell.bind("<space>",lambda _,f=fn:f())
            heading=tk.Frame(cell,bg=WHITE)
            heading.pack(fill="x")
            tk.Label(heading,text=title,bg=WHITE,fg=BLUE if not row else "#096a65",font=("Sans",11,"bold")).pack(side="left")
            if row:
                tk.Label(heading,text=("Ctrl + I","Ctrl + Shift + J","Ctrl + L")[col],bg=WHITE,fg=SLATE,font=("Sans",8)).pack(side="right")
            tk.Label(cell,text=tip,bg=WHITE,fg=SLATE,font=("Sans",9)).pack(anchor="w",pady=(3,0))
            for widget in (cell,*cell.winfo_children(),*heading.winfo_children()):
                widget.bind("<Button-1>",lambda _,f=fn:f())
        self.recent=tk.Frame(center,bg=PAPER)
        self.recent.pack(fill="x",pady=(unit(14),0))
        self.panel=panel
        self.head=top
        home.bind("<Configure>",self.fit)

    def fit(self,event):
        s=self.ui.app.scale_ui
        if event.width<755*s:
            self.panel.pack_forget()
        elif not self.panel.winfo_manager():
            self.panel.pack(side="right",fill="both")
        if event.height<436*s:
            self.bottom.pack_forget()
        elif not self.bottom.winfo_manager():
            self.bottom.pack(fill="x",before=self.recent,pady=(round(14*s),0))
        if event.height<526*s:
            self.head.pack_forget()
        elif not self.head.winfo_manager():
            self.head.pack(fill="x",before=self.center.winfo_children()[1],pady=(0,round(15*s)))

    def refresh(self):
        for w in self.recent.winfo_children():
            w.destroy()
        ui=self.ui
        pinned=pinned_files.load()
        self.pinned_buttons={}
        if pinned:
            tk.Label(self.recent,text="常用文件",fg=SLATE,bg=PAPER,font=("Sans",10,"bold")).pack(side="left")
            for path in pinned[:2]:
                btn=simple(self.recent,trim(path.name,17),lambda p=path:ui.activate(p),PAPER,INK,pad=8)
                btn.pack(side="left")
                ui.hint.bind(btn,str(path))
                self.pinned_buttons[path]=btn
                btn.bind("<Button-3>",lambda event,p=path:ui.tab_menu(p,event))
            simple(self.recent,"管理",ui.pins,PAPER,BLUE,pad=6).pack(side="right")
            simple(self.recent,"最近打开",ui.app.browser.show_recent,PAPER,BLUE,pad=6).pack(side="right")
            return
        paths=[p for p in ui.app.browser.recent if p.is_file()][:2]
        if not paths:
            tk.Label(self.recent,text="用 Ctrl + K 搜索功能     ·     常用视角按 1、3、7、9     ·     F11 全屏",
                     fg=SLATE,bg=PAPER,font=("Sans",9)).pack(anchor="w")
            return
        tk.Label(self.recent,text="最近打开",fg=SLATE,bg=PAPER,font=("Sans",10,"bold")).pack(side="left")
        for path in paths:
            btn=simple(self.recent,trim(path.name,16),lambda p=path:ui.activate(p),PAPER,INK,pad=8)
            btn.pack(side="left")
            ui.hint.bind(btn,str(path))
        simple(self.recent,"查看全部",ui.app.browser.show_recent,PAPER,BLUE,pad=6).pack(side="right")


def group(label):
    if label.startswith(("上一","下一","返回")) or " / " in label or label in ("文件列表","另存图纸","打开对应模型"):
        return "浏览"
    if label in VIEWS:
        return "视角"
    if label in ("剖切","−","+","边线","层级","淡化其他","爆炸视图","全部显示","撤销显示","按原图显示",
                 "显示隐藏件","命名视图","放大","缩小","复位","全屏","叠加对比","只看变化","旧版","新版","换旧版"):
        return "显示"
    if label=="核对结果" or label.startswith(("AI","问当前","框选读图")) or "建模" in label:
        return "AI"
    if label in ("静力分析","运动检查","装配编号图","安装坐标","两件间距","装配明细","设计树","配套图纸","配套 STEP","留存三维","查看留存","看原文件","补查引用","配套模型","清晰图纸","图页列表","查图中文字","测量","资料问答","剖面图","框选部件","近似测距","图上测距","查找文字","图层","检查模型","质量属性","两点测距","同窗对照","版本对比","对比上一版","清空测量",
                 "测距 / 干涉","批注","部件","三视图","尺寸图","工程图","高清图册","清单 CSV","部件清单 CSV"):
        return "查看"
    if label in ("孔位做板","草图约束","尺寸配置","提取草图","添加特征","镜像孔槽","新建草图","改基体尺寸","重建三维","转为实体",
                 "草图","移动复制","阵列","撤销","重做","修改尺寸"):
        return "编辑"
    return "文件"


def priority(label):
    if label.startswith("返回") or label in ("静力分析","运动检查","装配编号图","安装坐标","两件间距","装配明细","明细表","设计树","图页列表","清晰图纸","查图中文字","部件","命名视图","资料问答","查找文字","图层","核对结果","测量","清空测量","剖面图","框选部件","适合窗口","新建草图","草图",
                                         "高清图册","图上测距","另存图纸","全部显示","爆炸视图","近似测距","同窗对照","AI 看对照","更换 B"):
        return 0
    if group(label)=="浏览" or label in ("配套图纸","配套 STEP","留存三维","查看留存","看原文件","补查引用","配套模型","添加特征","三视图","剖切","轴测","复位","−","+","正视","AI 读图",
         "问当前视图","框选读图","AI 修改","按原图显示","显示隐藏件","隐藏","淡化其他","只看变化","两点测距"):
        return 1
    if label in ("正交","俯视","右视","边线","旧版","新版","全屏","版本对比","尺寸图","存图",
                 "放大","缩小","对比上一版","撤销显示","镜像孔槽","阵列","转换格式","质量属性"):
        return 2
    return 3


class Workbench:
    def __init__(self,app):
        self.app=app
        self.hint=Hint(app)
        self.paths=[]
        self.last=None
        self.current=None
        self.models={}
        self.home=None
        self.palette=None
        self._fit=None
        self.buttons={}
        self.header_state=None
        self.simple=parts_library.simple_mode()
        self.tab_buttons={}
        self.build_header()
        self.tabs=tk.Frame(app,bg="#dce6f2",height=round(34*app.scale_ui))
        self._tab_width=None
        self.tabs.bind("<Configure>",self.tab_size)
        self.commands=[]
        app.bind("<Control-k>",lambda _:self.search())
        app.bind("<F9>",lambda _:self.toggle_mode())
        app.bind("<Control-i>",lambda _:app.show_library())
        app.bind("<Control-l>",lambda _:app.show_logs())
        app.bind("<Control-Shift-J>",lambda _:app.ask_manual())
        app.bind("<Control-d>",lambda _:self.pin(self.original()))
        app.bind("<Control-j>",lambda _:self.assist())
        app.bind("<Control-w>",lambda _:self.close_tab())
        app.bind("<Control-Shift-D>",lambda _:app.choose_pair() if app.surface is app.empty else app.start_pair())
        app.bind("<Control-Shift-O>",lambda _:app.browser.show_folder())
        app.bind("<Control-Tab>",lambda _:self.next_tab(1))
        app.bind("<Control-Shift-ISO_Left_Tab>",lambda _:self.next_tab(-1))
        app.bind("<Control-Shift-N>",lambda _:self.new_window())
        app.bind("<Control-Shift-S>",lambda _:app.browser.save_copy(self.original()) if self.original() else app.save())
        app.bind("<Control-Shift-F>",lambda _:app.browser.show())

    def build_header(self):
        a=self.app
        bar=self.bar=tk.Frame(a,bg=NAVY)
        bar.pack(fill="x")
        s=a.scale_ui
        brand=self.brand=tk.Frame(bar,bg=NAVY,cursor="hand2",padx=round(15*s),pady=round(11*s))
        brand.pack(side="left",fill="y")
        icon=tk.Canvas(brand,bg=NAVY,highlightthickness=0,width=round(29*s),height=round(30*s))
        for points,color in [((1,8,14,1,27,8,14,15),"#8ce5fa"),((1,10,13,16.5,13,29,1,22),"#337ef3"),
                             ((15,16.5,27,10,27,22,15,29),"#4cb7ec")]:
            icon.create_polygon(*(round(i*s) for i in points),fill=color)
        icon.pack(side="left")
        label=self.wordmark=tk.Label(brand,bg=NAVY,fg=WHITE,text="Forma + F3D",font=("Sans",12,"bold"))
        label.pack(side="left",padx=(round(8*s),0))
        for w in (brand,icon,label):
            w.bind("<Button-1>",lambda _:self.start())
        self.hint.bind(brand,"回到首页，保留已打开的标签")
        a.nav={}
        for key, title,cmd in [("view","看图",self.return_view),("part","零件设计",a.show_sketch),("ai","AI 生成",a.show_ai)]:
            btn=simple(bar,title,cmd,NAVY,"#f2f7ff","#204569",WHITE,pad=round(13*s),bold=True)
            btn.pack(side="left",fill="y")
            a.nav[key]=btn
        for label,fn,tip in [
            ("怎么用",lambda:guide(a),"打开中文帮助    F1"),("导出",a.export,"导出当前图纸或模型"),
            ("保存",a.save,"保存工程或副本    Ctrl + S"),
            ("文件 ▾",self.files,"新窗口、最近打开、文件位置和副本"),("打开",a.choose,"打开文件    Ctrl + O"),
            ("AI 助手",self.assist,"根据当前画面或所选内容进入问答    Ctrl + J"),
            ("找功能  Ctrl K",self.search,"按名称查找可用操作    Ctrl + K"),
            ("电控工具 ▾",self.tools,"元件清单、资料问答、版本核对和日志曲线"),
            ("界面",self.toggle_mode,"精简和完整界面之间切换    F9")]:
            btn=simple(bar,label,fn,NAVY,WHITE,"#254768",pad=round(9*s))
            if label in ("AI 助手","找功能  Ctrl K","电控工具 ▾"):
                tint="#0d5e61" if label=="电控工具 ▾" else "#254764" if label!="AI 助手" else "#0f5a83"
                btn.configure(bg=tint,fg="#e5f4ff",activebackground="#2469aa",pady=round(4*s))
            self.buttons[label]=btn
            self.hint.bind(btn,tip)
        bar.bind("<Configure>",self.fit_header)
        self._bar_size=None
        self.header()

    def header(self):
        a=self.app
        small=self.simple and a.mode in ("view","")
        size=self._bar_size or (False,False)
        state=(small,self.simple,*size)
        if state==self.header_state:
            return
        self.header_state=state
        for w in (*self.buttons.values(),*a.nav.values()):
            w.pack_forget()
        for key,b in a.nav.items():
            if key=="view" or not small:
                b.pack(side="left",fill="y")
        self.buttons["电控工具 ▾"].pack(side="left",padx=round(5*a.scale_ui))
        self.buttons["界面"].configure(text=("完整界面" if self.simple else "精简看图")+("" if size[0] else "  F9"))
        for label in ("怎么用","界面","导出","保存","文件 ▾","打开","AI 助手","找功能  Ctrl K"):
            if (small and label in ("导出","保存")) or (size[1] and label in ("怎么用","导出","保存")):
                continue
            btn=self.buttons[label]
            if label in ("AI 助手","找功能  Ctrl K"):
                btn.pack(side="right",padx=round(4*a.scale_ui))
            else:
                btn.pack(side="right",fill="y")
        self.brand.configure(pady=round((6 if small else 11)*a.scale_ui))

    def fit_header(self,event):
        width=event.width/self.app.scale_ui
        if width<50:
            return
        compact=width<1110
        tiny=width<930
        if (compact,tiny)==self._bar_size:
            return
        self._bar_size=compact,tiny
        self.buttons["找功能  Ctrl K"].configure(text="找功能" if compact else "找功能  Ctrl K")
        self.wordmark.configure(text="" if tiny else "Forma" if compact else "Forma + F3D")
        for btn in (*self.buttons.values(),*self.app.nav.values()):
            btn.configure(padx=round(self.app.scale_ui*(4 if tiny else 7 if compact else 10)))
        self.header()

    def tool_commands(self):
        a=self.app
        entries=[("元件清单",a.show_library,"Ctrl + I"),("资料问答",a.ask_manual,"Ctrl + Shift + J"),
                 ("核对资料版本",lambda:a.show_library(verify=True)),("日志曲线",a.show_logs,"Ctrl + L")]
        if a.mesh_panel or a.assembly:
            entries.insert(0,("元件资料",lambda:a.show_library(part=True)))
        return entries

    def tools(self):
        return popup(self.app,self.tool_commands(),self.buttons["电控工具 ▾"])

    def toggle_mode(self):
        a=self.app
        self.simple=not self.simple
        try:
            parts_library.save_mode(self.simple)
        except (OSError,ValueError):
            a.status.set("已切换界面，本机设置暂时无法保存。")
        else:
            a.status.set(("精简看图    其他命令在“更多”或 Ctrl + K，按 F9 恢复完整界面。" if a.mode=="view"
                          else "已选择精简看图，返回看图页生效。") if self.simple else
                         "完整界面    已展开零件设计和 AI 生成。按 F9 可切换到精简看图。")
        self.header()
        self._fit=None
        self.fit_tools()
        if a.assembly:
            a.assembly.compact(self.simple and a.mode=="view")
        return "break"

    def attach(self):
        a=self.app
        self.home=Start(self,a.empty)
        from view_shortcuts import DrawingKeys
        self.drawing_keys=DrawingKeys(a.stage,{
            (0xffbe,0):lambda:guide(a), (0xffc6,0):self.toggle_mode,
            (ord("i"),4):a.show_library, (ord("l"),4):a.show_logs, (ord("j"),5):a.ask_manual,
            (ord("k"),4):self.search, (ord("j"),4):self.assist, (ord("d"),4):lambda:self.pin(self.original()),
        })
        a.toolbar.configure(padding=(8,5))
        style=ttk.Style(a)
        style.configure("Tool.TButton",font=("Sans",10),background=WHITE,padding=(7,6),
                        relief="flat",borderwidth=0,focuscolor="#bddaff",foreground=INK)
        style.map("Tool.TButton",background=[("active",TINT)],foreground=[("active",BLUE)])
        style.configure("Action.Tool.TButton",background=TINT,foreground="#0a55ac")
        style.configure("Menu.Tool.TButton",background="#eef3f9",foreground="#274768",padding=(8,6))
        style.map("Primary.TButton",background=[("disabled","#e7edf5"),("active","#0f50ae")],
                  foreground=[("disabled","#8394a9"),("active",WHITE)])

    def new_window(self):
        try:
            p=subprocess.Popen([sys.executable,ROOT/"bin/forma-f3d-studio.py"],stdin=subprocess.DEVNULL,start_new_session=True)
            self.app.browser._watch(p,"新窗口")
        except OSError as exc:
            self.app.error(f"无法启动新窗口。\n{exc}")

    def start(self):
        a=self.app
        if a.task:
            a.status.set("请等待当前任务完成，或先点“取消任务”。")
            return
        a.file=None
        a.open_view()

    def return_view(self):
        a=self.app
        if self.last and self.last in self.paths and (a.mode!="view" or a.surface is a.empty):
            return self.activate(self.last)
        a.open_view()

    def original(self):
        a=self.app
        if a.mode=="view":
            if a.file and a.surface is not a.empty:
                path=a.sw_files.get(a.file,(a.file,))[0]
                if path.is_file() and not path.is_relative_to(a.reference_dir.name):
                    return path
            return None
        path=a.edit_sources.get(a.mode)
        if path and path.is_file():
            return path
        if a.mode=="ai" and a.result:
            path=a.result/"model.glb"
            if path.is_file() and not path.is_relative_to(a.reference_dir.name):
                return path
        return None

    def pin(self,path,add=None):
        if not path:
            self.app.status.set("先打开要固定的文件。")
            return "break"
        if add is None:
            add=path not in pinned_files.load()
        try:
            pinned_files.update(path,add)
            self.app.status.set(("已固定到首页    " if add else "已取消固定    ")+path.name)
            if self.app.surface is self.app.empty:
                self.home.refresh()
        except (OSError,ValueError) as exc:
            self.app.error(str(exc))
        return "break"

    def pin_entry(self,path):
        add=path not in pinned_files.load()
        return ("固定到首页" if add else "取消固定",lambda:self.pin(path,add),"Ctrl + D")

    def pins(self):
        a=self.app
        paths=pinned_files.load()
        win=tk.Toplevel(a)
        win.transient(a)
        win.title("常用文件")
        from properties_panel import center_window,tree
        center_window(win,a,738,436)
        frame=ttk.Frame(win,padding=15)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="常用文件",style="Heading.TLabel").pack(anchor="w")
        note=tk.StringVar(value="选中一行打开。取消固定会保留原文件。" if paths else
                          "还没有常用文件。看图时按 Ctrl + D，即可固定到首页。")
        ttk.Label(frame,textvariable=note,foreground=SLATE).pack(anchor="w",pady=(5,9))
        row=ttk.Frame(frame)
        row.pack(fill="x",side="bottom",pady=(9,0))
        grid=tree(frame,[("file","文件",250),("folder","所在目录",386)],a.scale_ui)
        grid.configure(selectmode="browse")
        for i,p in enumerate(paths):
            grid.insert("","end",iid=str(i),values=(p.name,str(p.parent)))
        if paths:
            grid.selection_set("0")
        def run(action):
            if not grid.selection():
                note.set("请先选择文件。")
                return
            choice=grid.selection()[0]
            p=paths[int(choice)]
            if action=="remove":
                self.pin(p,False)
                if p not in pinned_files.load():
                    grid.delete(choice)
                    note.set("已从常用文件移除，原文件保留。")
                return
            if p.is_symlink() or not p.is_file():
                note.set("文件已移动或不可用。可以取消固定。")
                return
            win.destroy()
            if action=="new":
                a.browser.open_new(p)
            else:
                self.activate(p)
        for label,action in (("打开","open"),("新窗口打开","new"),("取消固定","remove")):
            ttk.Button(row,text=label,command=lambda kind=action:run(kind),
                       style="Primary.TButton" if action=="open" else "TButton").pack(side="right",padx=3)
        ttk.Button(row,text="关闭",command=win.destroy).pack(side="left")
        grid.bind("<Double-1>",lambda _:run("open"))
        win.bind("<Return>",lambda _:run("open"))
        win.bind("<Escape>",lambda _:win.destroy())
        win.grid_files=grid
        grid.focus_set()
        return win

    def file_commands(self):
        a=self.app
        source=self.original()
        entries=[("打开文件",a.choose,"Ctrl + O"),("打开文件夹",a.browser.show_folder,"Ctrl + Shift + O"),
                 ("找零件",a.browser.find_in_folder),("新建窗口",self.new_window,"Ctrl + Shift + N"),("最近打开",a.browser.show_recent),
                 ("常用文件",self.pins),("钣金支架",a.start_sheet),("新建装配",a.start_layout),("装配示例",lambda:a.open_example("layout"))]
        if a.surface is a.empty:
            entries.extend([("量尺寸",a.choose_measure),("同窗对照",a.choose_pair),("对照示例",a.pair_demo)])
        if a.mode=="view" and a.file and a.file.suffix.lower() in (".step",".stp"):
            entries.append(("加入装配",lambda:a.start_layout(source=a.file)))
        if a.mode=="view" and a.file and a.file.suffix.lower() in (".step",".stp",".igs",".iges",".brep",".stl",".3mf"):
            entries.append(("转换格式",lambda:a.convert_files(a.file)))
        if a.mode=="view" and a.surface in (a.picture,a.viewport) and a.file and not a.linked_view and not a.assembly and not a.comparison:
            from pair_data import SUPPORTED
            if source and source.suffix.lower() in SUPPORTED:
                entries.append(("同窗对照",a.start_pair,"Ctrl + Shift + D"))
        if a.mark_draft:
            entries.append(("继续批注",lambda:a.markup_view(resume=True)))
        if source:
            entries.extend([None,("原件   "+trim(source.name,23),None),self.pin_entry(source),*a.browser.file_actions(source)])
        entries.extend([None,("批量转换",a.convert_files),("保存",a.save,"Ctrl + S"),("导出",a.export),("回到首页",self.start)])
        if self.current:
            entries.append(("关闭当前标签",self.close_tab,"Ctrl + W"))
        entries.extend([None,("历史记录",a.design_history),("模型设置",lambda:settings_dialog(a)),
                        ("怎么用",lambda:guide(a),"F1")])
        return entries

    def files(self):
        return popup(self.app,self.file_commands(),self.buttons["文件 ▾"])

    def register(self,source,model=None):
        if source not in self.paths:
            self.paths.append(source)
        self.last=source
        self.current=source
        if model and model in self.app.sw_files:
            from sw_sources import stamp
            self.models[source]=(model,stamp(source))
        else:
            self.models.pop(source,None)

    def add_batch(self,paths):
        for path in paths[:24]:
            if path not in self.paths:
                self.paths.append(path)

    def activate(self,path):
        if self.app.task:
            self.app.status.set("请先完成当前操作或点“取消任务”。")
            return
        if not path.is_file():
            self.app.status.set("文件已移动或删除，请重新选择。")
            return
        model,modified=self.models.get(path,(None,None))
        from sw_sources import stamp
        if (model and modified and model in self.app.sw_files and model.is_file()
                and modified==stamp(path)):
            self.app.load(model)
        else:
            self.app.load(path)

    def next_tab(self,direction):
        if self.paths:
            i=self.paths.index(self.current) if self.current in self.paths else (-1 if direction>0 else 0)
            self.activate(self.paths[(i+direction)%len(self.paths)])
        return "break"

    def close_tab(self,path=None):
        path=path or self.current
        if not path or path not in self.paths:
            return "break"
        if self.app.task:
            self.app.status.set("请先完成当前操作或点“取消任务”。")
            return "break"
        i=self.paths.index(path)
        self.paths.remove(path)
        self.models.pop(path,None)
        replacement=self.paths[min(i,len(self.paths)-1)] if self.paths else None
        if path==self.last:
            self.last=replacement
        if self.current==path:
            self.current=None
            if replacement and replacement.is_file():
                self.activate(replacement)
            else:
                self.start()
        self.layout_tabs()
        return "break"

    def tab_menu(self,path,event):
        a=self.app
        items=[("在此窗口查看",lambda:self.activate(path)),self.pin_entry(path),*a.browser.file_actions(path)]
        from pair_panel import current_source,SUPPORTED
        base=current_source(a)
        if base and path!=base and path.suffix.lower() in SUPPORTED:
            items.append(("与当前图对照",lambda:a.start_pair(path,base)))
        if path in self.paths:
            items.extend([None,("关闭标签",lambda:self.close_tab(path))])
        return popup(a,items,self.tabs,event)

    def all_tabs(self):
        entries=[(("✓  " if p==self.current else "")+trim(p.name,32)+"   ·   "+trim(p.parent.name,20),
                  lambda path=p:self.activate(path)) for p in self.paths]
        popup(self.app,entries,self.list_tabs)

    def tab_size(self,event):
        if abs(event.width-(self._tab_width or 0))>=5:
            self.layout_tabs(event.width)

    def layout_tabs(self,width=None):
        a=self.app
        s=a.scale_ui
        if not self.paths or a.surface is a.empty:
            self.tabs.pack_forget()
            return
        self.tabs.pack(fill="x",before=a.toolbar)
        w=self._tab_width=width or a.winfo_width()
        limit=max(1,min(7,int((w/s-135)//178)))
        n=len(self.paths)
        index=self.paths.index(self.current) if self.current in self.paths else 0
        start=max(0,min(index-limit//2,n-limit))
        shown=self.paths[start:start+limit]
        for child in self.tabs.winfo_children():
            child.destroy()
        self.tab_buttons={}
        self.list_tabs=simple(self.tabs,f"已打开  {n}  ▾",self.all_tabs,"#dce6f2","#405873","#d1dfef",pad=8)
        self.list_tabs.pack(side="right",fill="y")
        simple(self.tabs,"＋",a.choose,"#dce6f2",SLATE,"#d1dfef",pad=6).pack(side="right",fill="y")
        span=max(105,min(286,int((w/s-142)/len(shown))))
        for path in shown:
            is_current=self.current==path
            bg=WHITE if is_current else "#e7eef7"
            tab=tk.Frame(self.tabs,bg=bg,width=round(span*s),height=round(32*s))
            tab.pack(side="left",padx=(1,0),pady=(2,0))
            tab.pack_propagate(False)
            close=simple(tab,"×",lambda p=path:self.close_tab(p),bg,SLATE,"#d4e4f8",pad=6)
            close.pack(side="right",fill="y")
            label=simple(tab,trim(path.name,max(6,int((span-28)/14))),lambda p=path:self.activate(p),
                         bg,BLUE if is_current else INK,"#e0edfd",pad=6,anchor="w")
            label.pack(side="left",fill="both",expand=True)
            label.bind("<Button-3>",lambda e,p=path:self.tab_menu(p,e))
            label.bind("<Button-2>",lambda _,p=path:self.close_tab(p))
            self.hint.bind(label,str(path))
            self.tab_buttons[path]=label

    def switch(self,surface,actions):
        a=self.app
        self.hint.stop()
        self.header()
        if self.palette and self.palette.winfo_exists():
            self.palette.destroy()
        self.current=None
        if a.mode=="view" and surface is not a.empty and a.file:
            source=a.sw_files.get(a.file,(a.file,))[0]
            if a.browser._available(source):
                self.register(source,a.file)
        if surface is a.empty:
            self.home.refresh()
        self.commands=list(actions)
        self.buttons_by_group={}
        self._fit=None
        self.separators=[]
        self.menus={}
        self.menu_items={}
        if surface is a.empty:
            self.layout_tabs()
            a.toolbar.pack_forget()
            a.tool_buttons=[]
            return
        if not a.toolbar.winfo_manager():
            a.toolbar.pack(fill="x",before=a.stage.master)
        self.layout_tabs()
        a.tool_buttons=[]
        for label,cmd in actions:
            style="Action.Tool.TButton" if label in ("部件","测量","AI 读图","返回三维","返回模型","近似测距",
                 "新建草图","AI 修改","问当前视图","框选读图","图上测距") else "Tool.TButton"
            btn=ttk.Button(a.toolbar,text=label,command=cmd,width=-2,style=style,cursor="hand2")
            self.hint.bind(btn,TIPS.get(label))
            a.tool_buttons.append(btn)
            self.buttons_by_group.setdefault(group(label),[]).append(btn)
        order=("浏览","查看","视角","显示","编辑","AI","文件")
        self.order=[key for key in order if key in self.buttons_by_group]
        for name in self.order+["更多"]:
            title=(name if name not in ("文件","AI") else "工具" if name=="文件" else "AI 工具")+" ▾"
            menu=ttk.Button(a.toolbar,text=title,command=lambda g=name:self.more(g),
                            width=-3,style="Menu.Tool.TButton",cursor="hand2")
            self.menus[name]=menu
            self.separators.append(ttk.Separator(a.toolbar,orient="vertical"))
        self.fit_tools()


    def fit_tools(self,event=None):
        a=self.app
        if not a.tool_buttons or not self.commands:
            return
        width=(event.width if event else a.winfo_width())-24
        if width<80:
            return
        if self._fit==width:
            return
        self._fit=width
        ranked=sorted(a.tool_buttons,key=lambda b:priority(b["text"]))
        sizes={b:b.winfo_reqwidth()+4 for b in a.tool_buttons}
        def layout(picked):
            rows=[]
            hidden=[]
            for name in self.order:
                items=self.buttons_by_group[name]
                shown=[btn for btn in items if btn in picked]
                hidden.extend(btn for btn in items if btn not in picked)
                if shown:
                    rows.append(shown)
            total=sum(sizes[b] for b in picked)+max(0,len(rows)-1)*10
            if hidden:
                total+=self.menus["更多"].winfo_reqwidth()+14
            return rows,hidden,total
        simple_view=self.simple and a.mode=="view"
        if simple_view:
            # Keep room for the model. All commands remain searchable and in the overflow menu.
            always={"孔位做板","静力分析","运动检查","装配编号图","安装坐标","设计树","装配明细","两件间距","明细表","配套图纸","配套 STEP","留存三维","查看留存","看原文件","补查引用","配套模型","清晰图纸","图页列表","查图中文字","部件","适合窗口","测量","近似测距","图上测距","资料问答","查找文字","图层","批注",
                    "同窗对照","轴测","正视","俯视","右视","复位","全部显示","命名视图","全屏","边线",
                    "清空测量","存标注图","按原图显示","显示隐藏件","定位","上一页","下一页","剖切","交换位置",
                    "反向","−","+","更换 B","存图","放大","缩小","快速三维","框选读图","AI 读图",
                    "上一件","下一件","上一张","下一张","文件列表","爆炸视图","校准","清空","撤销"}
            ranked=[b for b in ranked if b["text"] in always or b["text"].startswith("返回") or " / " in b["text"]]
            if a.surface in (a.picture,a.viewport) and not a.ruler:
                ranked=ranked[:10]
        take=set(ranked)
        while True:
            rows,hidden,total=layout(take)
            if total<=width or not take:
                break
            take.remove(ranked[len(take)-1])
        for child in a.toolbar.pack_slaves():
            child.pack_forget()
        self.menu_items={"更多":hidden}
        if hidden:
            self.menus["更多"].pack(side="right",padx=2)
            # If space allows, surface a high-priority domain as a separate dropdown.
            for category in (() if simple_view else ("编辑","视角","AI","查看")):
                items=[b for b in hidden if group(b["text"])==category]
                if len(items)>1 and len(items)<len(hidden):
                    needed=self.menus[category].winfo_reqwidth()+5
                    if total+needed<=width:
                        total+=needed
                        self.menu_items[category]=items
                        self.menus[category].pack(side="right",padx=2)
                        hidden[:]=[b for b in hidden if b not in items]
        for i,row in enumerate(rows):
            if i:
                self.separators[i-1].pack(side="left",fill="y",padx=(4,5),pady=4)
            for button in row:
                button.pack(side="left",padx=2)

    def more(self,category):
        entries=[]
        last=None
        for button in self.menu_items.get(category,[]):
            label=button["text"]
            name=group(label)
            if last and last!=name:
                entries.append(None)
            last=name
            tip=TIPS.get(label,"")
            entries.append((label,button.invoke,tip if len(tip)<22 else ""))
        popup(self.app,entries,self.menus[category])

    def assist(self):
        a=self.app
        if a.reader:
            a.reader.query.focus_set()
            return "break"
        if a.task:
            a.status.set("请等待当前任务完成后再使用 AI 助手。")
            return "break"
        if a.pair:
            a.pair.capture("ask")
        elif a.comparison:
            a.comparison.explain()
        elif a.measurement:
            if a.measurement.points:
                a.measurement.to_ai()
            else:
                a.status.set("先在三维模型上点一下，再把所选位置带给 AI。")
        elif a.ruler:
            a.ruler.to_design()
        elif a.mesh_panel:
            if a.mesh_panel.selected:
                a.mesh_panel.ask_selection()
            else:
                a.mesh_panel.capture("ask")
        elif a.assembly and a.assembly.selection():
            a.assembly.ask_selection()
        elif a.assembly:
            a.read_view(a.assembly.step)
        else:
            tools=dict(self.commands)
            for label in ("AI 读图","问当前视图","AI 修改"):
                if label in tools:
                    tools[label]()
                    break
            else:
                a.show_ai()
                a.prompt.focus_set()
        return "break"

    def all_commands(self):
        a=self.app
        seen=set()
        def commands():
            if a.reader:
                r=a.reader
                yield "读图","查看发送范围",r.show_scope,""
                yield "读图","退出问答",r.close,"Esc"
                if r.history:
                    yield "读图","复制回答",r.copy,""
                    yield "读图","保存记录",r.save_record,""
                    yield "读图","带到建模",r.to_design,""
            elif a.mesh_panel or a.assembly:
                panel=a.mesh_panel or a.assembly
                if a.mesh_panel and panel.measuring and panel.dims:
                    yield "测量","孔位做板",panel.dims.plate.invoke,""
                for key,b in panel.buttons.items():
                    if not b.instate(["disabled"]):
                        yield "装配",key,b.invoke,""
            for label,cmd in self.commands:
                yield group(label),label,cmd,""
            for key,fn,*shortcut in self.tool_commands():
                yield "电控工具",key,fn,shortcut[0] if shortcut else ""
            yield "页面","完整界面" if self.simple else "精简看图",self.toggle_mode,"F9"
            yield "AI","AI 助手",self.assist,"Ctrl + J"
            yield "页面","看图",self.return_view,""
            yield "页面","零件设计",a.show_sketch,""
            yield "页面","AI 生成",a.show_ai,""
            for item in self.file_commands():
                if item and item[1]:
                    yield "文件",item[0],item[1],item[2] if len(item)>2 else ""
            for label,key in (("四孔板","plate"),("沉孔槽板","slot"),("阶梯轴","shaft"),("木椅装配","chair"),("侧孔底座","stock"),("收纳盒","box"),("收纳盒装配","layout")):
                yield "示例",label,lambda k=key:a.open_example(k),""
            for path in self.paths:
                if path!=self.current and path.is_file():
                    yield "标签",trim(path.name,44),lambda p=path:self.activate(p),path.parent.name
        for kind,label,callback,key in commands():
            if label not in seen or kind=="标签":
                seen.add(label)
                yield kind,label,callback,key

    def search(self):
        a=self.app
        if self.palette and self.palette.winfo_exists():
            self.palette.lift()
            self.search_entry.focus_set()
            return "break"
        self.hint.stop()
        self.palette=w=tk.Toplevel(a)
        w.withdraw()
        w.title("找功能")
        w.transient(a)
        panel=ttk.Frame(w,padding=14)
        panel.pack(fill="both",expand=True)
        query=tk.StringVar(w)
        entry=self.search_entry=ttk.Entry(panel,textvariable=query,font=("Sans",12))
        entry.pack(fill="x")
        ttk.Label(panel,text="输入功能名、用途或文件名。用 ↑ ↓ 选择，回车执行，Esc 返回。",
                  foreground=SLATE).pack(anchor="w",pady=7)
        table=self.results=ttk.Treeview(panel,columns=("kind","label","key"),show="tree",selectmode="browse",height=9)
        table.column("#0",width=0,stretch=False,minwidth=0)
        for k,n in (("kind",80),("label",290),("key",160)):
            table.column(k,width=round(a.scale_ui*n),anchor="w",stretch=k=="label")
        table.pack(fill="both",expand=True)
        note=tk.StringVar(w)
        ttk.Label(panel,textvariable=note,foreground=BLUE).pack(anchor="w",pady=(8,0))
        choices=list(self.all_commands())
        def info(*_):
            sel=table.selection()
            if sel:
                kind,label,_,shortcut=choices[int(sel[0])]
                note.set(TIPS.get(label,"打开  "+label if kind=="标签" else f"{kind}    {label}    {shortcut}"))
        def filter_items(*_):
            table.delete(*table.get_children())
            words=query.get().strip().casefold().split()
            matches=[]
            for i,(kind,label,_,key) in enumerate(choices):
                exact=label.casefold()
                hay=" ".join((exact,kind,key,TIPS.get(label,""),ALIASES.get(label,""))).casefold()
                if all(word in hay for word in words):
                    score=0 if not words or " ".join(words)==exact else 1 if all(word in exact for word in words) else 2
                    matches.append((score,i))
            for score,i in sorted(matches):
                kind,label,_,key=choices[i]
                table.insert("","end",iid=str(i),values=(kind,label,key))
            if matches:
                row=table.get_children()[0]
                table.selection_set(row)
                table.focus(row)
                table.see(row)
                info()
            else:
                note.set("本页没有匹配的功能。可先打开相应类型的文件再搜索。")
        def move(n):
            rows=table.get_children()
            if rows:
                sel=table.selection()
                i=rows.index(sel[0]) if sel else -1
                row=rows[(i+n)%len(rows)]
                table.selection_set(row)
                table.focus(row)
                table.see(row)
            return "break"
        def run(_):
            selection=table.selection()
            if selection:
                fn=choices[int(selection[0])][2]
                w.destroy()
                a.after_idle(fn)
            return "break"
        table.bind("<<TreeviewSelect>>",info)
        table.bind("<Double-Button-1>",run)
        entry.bind("<Down>",lambda _:move(1))
        entry.bind("<Up>",lambda _:move(-1))
        w.bind("<Return>",run)
        w.bind("<Escape>",lambda _:w.destroy())
        query.trace_add("write",filter_items)
        filter_items()
        w.update_idletasks()
        width,height=min(w.winfo_reqwidth(),a.winfo_screenwidth()-24),min(w.winfo_reqheight(),a.winfo_screenheight()-70)
        x=max(4,a.winfo_rootx()+(a.winfo_width()-width)//2)
        y=max(4,a.winfo_rooty()+max(0,(a.winfo_height()-height)//3))
        w.geometry(f"{width}x{height}+{x}+{y}")
        w.deiconify()
        w.grab_set()
        entry.focus_set()
        return "break"

