"""STEP cross sections, with mm geometry in DXF and a dimensioned vector sheet."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import sys
import csv

BIN=Path(__file__).resolve().parent


def fmt(n):
    return f"{n:,.4f}".rstrip("0").rstrip(".") if abs(n)>.00005 else "0"


def groups(data):
    by_id={}
    for region in data["regions"]:
        row=by_id.setdefault(region["id"],dict(id=region["id"],area=0.,length=0.,loops=0,zones=0))
        row["area"]+=region["area"]
        row["length"]+=region["length"]
        row["loops"]+=len(region["loops"])
        row["zones"]+=1
    return list(by_id.values())


def palette(key):
    colors=((.10,.36,.68),(.06,.51,.46),(.78,.36,.13),(.41,.31,.66),(.26,.44,.24))
    return colors[key%len(colors)]


def sheet(path,data):
    from drawing import pdf_canvas
    import cairo
    paper,c,dark,blue,muted,pale,light,text,line,rect,dim=pdf_canvas(path)
    rows=groups(data)
    a,b=data["min"]
    u,v=data["max"]
    w,h=u-a,v-b
    if min(w,h)<=0:
        raise ValueError("截面过小。")
    scale=min(469/w,335/h)
    px=lambda x:303+(x-(a+u)*.5)*scale
    py=lambda y:283-(y-(b+v)*.5)*scale
    pos={row["id"]:k for k,row in enumerate(rows)}
    location=data["axis"]+" = "+fmt(data["value"])+" mm"
    labels=["XYZ"[data[k]] for k in ("u","v")]
    rect(0,0,842,595,(1,1,1),True)
    rect(20,20,802,555,pale)
    rect(20,20,5,48,blue,True)
    text(37,51,"剖面图",20,dark,bold=True)
    text(125,50,location,16,blue,bold=True)
    text(804,49,"Forma + F3D    /    实体截面",12,muted,"right",True)
    line(20,68,822,68,pale)
    line(580,68,580,534,pale)
    text(38,94,"剖切平面    "+labels[0]+"  /  "+labels[1],10,muted)
    text(563,94,"轮廓含内孔    ·    单位 mm",10,muted,"right")
    # Each face uses even/odd filling so inner holes remain open.
    for region in data["regions"]:
        color=palette(pos[region["id"]])
        c.save()
        for ring in region["loops"]:
            c.move_to(px(ring[0][0]),py(ring[0][1]))
            for x,y in ring[1:]:
                c.line_to(px(x),py(y))
            c.close_path()
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.set_source_rgba(*color,.115)
        c.fill_preserve()
        c.save()
        c.clip_preserve()
        c.new_path()
        c.set_source_rgba(*color,.48)
        c.set_line_width(.58)
        down=pos[region["id"]]%2==0
        for k in range(-450,700,9):
            c.move_to(k,475 if down else 90)
            c.line_to(k+385,90 if down else 475)
        c.stroke()
        c.restore()
        c.new_path()
        for ring in region["loops"]:
            c.move_to(px(ring[0][0]),py(ring[0][1]))
            for x,y in ring[1:]:
                c.line_to(px(x),py(y))
            c.close_path()
        c.set_source_rgb(*color)
        c.set_line_width(1.28)
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        c.stroke()
        c.restore()
    center=data["center"]
    x,y=px(center[data["u"]]),py(center[data["v"]])
    ochre=(.85,.30,.065)
    line(x-7,y,x+7,y,ochre,1.3)
    line(x,y-7,x,y+7,ochre,1.3)
    c.arc(x,y,4,0,6.28318530718)
    c.stroke()
    for x in (px(a),px(u)):
        line(x,py(b)+4,x,py(b)+29,pale,.8)
    for y in (py(b),py(v)):
        line(px(a)-29,y,px(a)-4,y,pale,.8)
    dim(px(a),py(b)+23,px(u),py(b)+23,fmt(w))
    dim(px(a)-23,py(v),px(a)-23,py(b),fmt(h))
    line(51,507,77,507,muted)
    line(51,507,51,481,muted)
    line(73,504,77,507,muted)
    line(73,510,77,507,muted)
    line(48,485,51,481,muted)
    line(54,485,51,481,muted)
    text(83,511,labels[0],9,muted)
    text(41,481,labels[1],9,muted)
    text(563,515,"橙色十字为截面形心",9,ochre,"right")
    for k,(title,value) in enumerate((("面积合计    mm²",data["area"]),("轮廓总长    mm",data["length"]))):
        y=84+72*k
        rect(595,y,211,62,light,True)
        text(607,y+20,title,10,muted)
        string=fmt(value)
        text(607,y+47,string,min(18,285/len(string)),blue,bold=True)
    text(596,251,"形心坐标    /    mm",11,dark,bold=True)
    for i,k in enumerate("XYZ"):
        text(601,274+19*i,k,10,muted)
        text(800,274+19*i,fmt(center[i]),11,dark,"right")
    line(596,327,805,327,pale)
    text(596,350,f"截到 {len(rows)} 个实体",11,dark,bold=True)
    text(801,350,"面积    mm²",9,muted,"right")
    for i,row in enumerate(rows[:6]):
        y=375+i*23
        rect(599,y-9,9,9,palette(i),True)
        text(616,y,f"实体 {row['id']}",10,dark)
        text(800,y,fmt(row["area"]),10,dark,"right")
    if len(rows)>6:
        text(596,515,"其余实体见导出的明细表",9,muted)
    line(20,534,822,534,pale)
    text(37,559,"各实体分别求交，重叠区域与共边分别计入。曲线按轮廓采样显示。",9,muted)
    text(804,559,"请以实体计算结果为准    /    不按纸面比例量取",9,muted,"right")
    paper.show_page()
    paper.finish()


def outline(file,data):
    import ezdxf
    doc=ezdxf.new("R2010",units=4)
    doc.header["$MEASUREMENT"]=1
    for i,row in enumerate(groups(data)):
        doc.layers.add("BODY_"+str(row["id"]),color=(5,3,1,6,4)[i%5])
    space=doc.modelspace()
    for region in data["regions"]:
        for ring in region["loops"]:
            space.add_lwpolyline(ring,close=True,dxfattribs={"layer":"BODY_"+str(region["id"])})
    doc.saveas(file)


def write_files(data,folder,*,preview):
    from drawing import pdf_page
    pdf=folder/"section.pdf"
    sheet(pdf,data)
    outline(folder/"section.dxf",data)
    with (folder/"regions.csv").open("x",encoding="utf-8-sig",newline="") as f:
        table=csv.writer(f)
        table.writerow(["剖切轴","坐标 mm","实体号","分区号","面积 mm²","轮廓长 mm","轮廓数","形心 X mm","形心 Y mm","形心 Z mm"])
        for i,region in enumerate(data["regions"],1):
            table.writerow([data["axis"],data["value"],region["id"],i,region["area"],region["length"],
                            len(region["loops"]),*region["center"]])
    if preview:
        pdf_page(pdf,folder/"section.png",1)
    return {**{key:val for key,val in data.items() if key!="regions"},"items":groups(data)}


def main():
    path,folder=map(Path,sys.argv[1:3])
    raw=sys.stdin.buffer.read(1024*1024)
    job=subprocess.run([BIN/"step-tool","section",path],input=raw,capture_output=True,timeout=100)
    if job.returncode:
        raise ValueError(job.stderr.decode("utf8",errors="replace")[:185] or "无法求出剖面。")
    data=json.loads(job.stdout)
    print(json.dumps(write_files(data,folder,preview=len(sys.argv)==3),allow_nan=False))


if __name__=="__main__":
    try:
        main()
    except (ValueError,RuntimeError,OverflowError,KeyError,OSError,subprocess.TimeoutExpired,ImportError) as exc:
        print(str(exc).strip() or "生成截面图纸失败。",file=sys.stderr)
        sys.exit(1)
