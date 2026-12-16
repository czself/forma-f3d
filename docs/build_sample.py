"""本机离线练习册，文字和示例曲线使用同一份虚构温室记录。"""
from pathlib import Path
import sys
import cairo

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"bin"))
from drawing import pdf_canvas  # noqa: E402


def build():
    paper,c,dark,blue,muted,pale,light,text,line,rect,_=pdf_canvas(HERE/"示例/09-温室记录手册.pdf")
    paper.set_metadata(cairo.PDF_METADATA_TITLE,"温室记录手册  /  练习样本")
    white=(1,1,1)
    teal=(.03,.42,.4)
    pages=[
        ("温室记录手册","文件与字段",[
            ("记录内容","这是一组虚构的温室数据，用于练习查资料和读曲线。没有连接任何设备。"),
            ("表头定义","时间以秒为单位。温度单位为摄氏度，湿度单位为百分比，电压单位为伏。"),
            ("取样范围","示例共 2,401 行。每行代表一次读取，时间从 0 秒开始。"),
        ],"在首页打开“日志曲线”，点“试用示例”，就能直接查看对应的数据。"),
        ("怎样核对记录","时间与空值",[
            ("记录周期","温室的记录周期为 1 秒。正常情况下，相邻两行的时间相差 1 秒。"),
            ("时间跳变","第 1,359 秒之后的下一行是第 1,385 秒。这两行之间相隔 26 秒，中间没有记录。"),
            ("湿度空值","第 890 秒到第 896 秒的湿度没有读数。空值表示未知，不能直接当成零。"),
        ],"试着查找“温室的记录周期是多少秒”，再打开命中页核对原文。实际记录请以自己的资料为准。")
    ]
    for n,(title,section,items,tip) in enumerate(pages,1):
        rect(0,0,842,56,dark,True)
        text(38,35,"Forma  /  F3D",15,white,bold=True)
        text(191,35,"练习手册     /     温室示例",12,(.74,.88,1))
        text(802,35,f"{n}    /    {len(pages)}",12,white,align="right")
        text(42,119,title,28,dark,bold=True)
        text(799,117,section,15,teal,align="right",bold=True)
        line(42,147,800,147,pale)
        for i,(head,body) in enumerate(items):
            y=181+i*93
            text(42,y,str(i+1).zfill(2),14,blue,bold=True)
            text(82,y,head,16,dark,bold=True)
            text(82,y+32,body,14,muted)
        rect(42,445,758,92,light,True)
        rect(42,445,4,92,teal,True)
        text(62,477,"动手试试",13,teal,bold=True)
        text(62,508,tip,13,dark)
        text(42,568,"本页仅用于教学，数据均为合成。",10,muted)
        c.show_page()
    paper.finish()


if __name__=="__main__":
    build()
