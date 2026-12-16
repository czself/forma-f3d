"""单实体 STEP 三视图。可见性由 OCCT 在原实体上计算，尺寸取自几何检查。"""

from pathlib import Path
import json
import math
import subprocess

TOOL=Path(__file__).with_name("step-tool")


def project_step(source):
    if source.stat().st_size>100*1024*1024:
        raise ValueError("请选用 100 MB 以内的 STEP 文件。")
    job=subprocess.run([TOOL,"project",source],capture_output=True,timeout=36)
    if job.returncode:
        raise ValueError(job.stderr.decode(errors="replace")[-220:] or "不能对此实体计算三视图。")
    data=json.loads(job.stdout)
    # Detect projections missing any outer extreme before adding dimensions.
    for view,i,j in (("top",0,1),("front",0,2),("right",1,2)):
        m=data["metrics"]
        pts=[xy for line in data["views"][view]["visible"] for xy in line]
        tolerance=max(1.e-5,max(m["size"])/2500)
        for values,axis in zip(zip(*pts),(i,j)):
            if abs(min(values)-m["min"][axis])>tolerance or abs(max(values)-m["max"][axis])>tolerance:
                raise ValueError("投影轮廓与实体尺寸不一致，请改用三维测量。")
    return data


def draw_projection(source,output,canvas,fmt):
    data=project_step(source)
    metrics=data["metrics"]
    x,y,z=metrics["size"]
    mid=[(a+b)/2 for a,b in zip(metrics["min"],metrics["max"])]
    scale=min(334/x,234/y,136/z)
    cylinders=[c for c in metrics["cylinders"] if c["arc"]>=359.999 and c["axis"] in "XYZ"]
    cylinders.sort(key=lambda c:(c["kind"]!="bore",c["axis"],c["center"]))
    rows=8
    limit=rows*5
    total=max(1,math.ceil(min(len(cylinders),limit)/rows))
    paper,c,dark,blue,muted,pale,light,text,line,rect,dim=canvas(output)
    hidden=(.40,.49,.61)
    def draw_view(name,cx,cy,i,j):
        panel=data["views"][name]
        def xy(pt):
            return cx+(pt[0]-mid[i])*scale,cy-(pt[1]-mid[j])*scale
        for group,ink,weight in (("hidden",hidden,.68),("visible",dark,1.2)):
            c.set_source_rgb(*ink)
            c.set_line_width(weight)
            c.set_dash([4,2.6] if group=="hidden" else [])
            for path in panel[group]:
                c.move_to(*xy(path[0]))
                for point in path[1:]:
                    c.line_to(*xy(point))
                c.stroke()
            c.set_dash([])
        # Full cylindrical faces are shown with centre marks on the axial view.
        centres=set()
        for cylinder in cylinders[:limit]:
            if cylinder["axis"]!="XYZ"[3-i-j]:
                continue
            px,py=cylinder["center"][i],cylinder["center"][j]
            if (px,py) in centres:
                continue
            centres.add((px,py))
            a,b=xy([px,py])
            d=min(10,max(2.5,cylinder["diameter"]*scale/3))
            line(a-d,b,a+d,b,blue,.65)
            line(a,b-d,a,b+d,blue,.65)

    def horizontal(cx,y0,size):
        x1,x2=cx-size*scale/2,cx+size*scale/2
        for xx in (x1,x2):
            line(xx,y0+4,xx,y0+26,blue,.6)
        dim(x1,y0+22,x2,y0+22,fmt(size))

    def vertical(x0,cy,size):
        y1,y2=cy-size*scale/2,cy+size*scale/2
        for yy in (y1,y2):
            line(x0+4,yy,x0+26,yy,blue,.6)
        dim(x0+22,y1,x0+22,y2,fmt(size))

    def cell(cx,cy,label,width):
        c.set_font_size(9.6)
        size=min(9.6,9.6*width/max(c.text_extents(label).x_advance,1))
        text(cx,cy,label,size,dark,"center")

    for page in range(total):
        rect(16,16,810,563,dark,width=1.15)
        text(30,43,"零件三视图",17,dark,bold=True)
        text(148,42,"第三角投影    /    单位 mm",10,muted)
        text(810,42,f"STEP     ·     第 {page+1} / {total} 页",10,blue,"right",True)
        line(16,57,826,57,dark)
        line(16,359,826,359,pale,.75)
        line(467,57,467,537,pale,.75)
        for x0,y0,label in [(31,80,"俯视   X · Y"),(31,381,"正视   X · Z"),(482,381,"右视   Y · Z")]:
            text(x0,y0,label,10.5,blue,bold=True)
        draw_view("top",222,203,0,1)
        draw_view("front",222,453,0,2)
        draw_view("right",636,453,1,2)
        horizontal(222,203+y*scale/2,x)
        vertical(222+x*scale/2,203,y)
        vertical(222+x*scale/2,453,z)
        text(482,80,"整圆柱面   /   轴心与尺寸",11,dark,bold=True)
        text(809,80,"按实体坐标",9,muted,"right")
        cols=(503,546,591,674,770)
        rect(480,94,332,23,light,True)
        for xx,label in zip(cols,("类型","轴","直径","轴心坐标","轴向长度")):
            text(xx,109,label,9,muted,"center",True)
        for row,face in enumerate(cylinders[page*rows:(page+1)*rows]):
            yy=134+row*22
            axis=face["axis"]
            pos="  ".join(name+fmt(value) for name,value in zip("XYZ",face["center"]) if name!=axis)
            values=("内圆" if face["kind"]=="bore" else "外圆",axis,"Ø"+fmt(face["diameter"]),pos,fmt(face["height"]))
            for xx,value,w in zip(cols,values,(36,26,50,102,62)):
                cell(xx,yy,value,w)
            line(480,yy+6,812,yy+6,pale,.5)
        if not cylinders:
            text(482,143,"未识别出沿 X、Y、Z 轴的完整圆柱面。",10,muted)
        if metrics.get("cylindersTruncated") or len(cylinders)>limit:
            text(482,307,"圆柱面较多，仅列出部分记录。",9,blue,bold=True)
        text(482,325,"表中一行表示一个完整圆柱面，同轴台阶分行列出。",9,muted)
        text(482,342,"虚线表示不可见的边。轴向长度不一定等于加工深度。",9,muted)
        line(16,537,826,537,dark)
        text(30,562,"外形   "+ " × ".join(fmt(n) for n in (x,y,z))+" mm",11,dark,bold=True)
        text(810,562,"投影视图供核对，未标公差。请勿直接按纸面比例量取。",9.5,muted,"right")
        c.show_page()
    paper.finish()
