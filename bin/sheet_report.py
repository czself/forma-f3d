"""等宽折弯件的 A4 矢量展开图与直段、折弯、孔位坐标。"""
from math import pi


def fmt(n):
    return f"{n:.4f}".rstrip("0").rstrip(".")


def pdf(path,p,data):
    from drawing import pdf_canvas
    paper,c,dark,blue,muted,pale,light,text,line,rect,dim=pdf_canvas(path)
    w,h=data["length"],data["width"]
    up=(.01,.48,.40)
    down=(.79,.29,.09)
    rows=[]
    for i,panel in enumerate(data["panels"]):
        rows.append(("直段",str(i+1),fmt(panel["offset"]),fmt(panel["length"]),"",""))
        if i<len(data["bends"]):
            b=data["bends"][i]
            rows.append(("折弯",str(i+1),fmt(b["offset"]),fmt(b["allowance"]),
                         fmt(b["angle"])+"°","向上" if b["angle"]>0 else "向下"))
    count=max(1,(len(rows)+15)//16)+((len(p["holes"])+21)//22)

    def frame(title,page):
        text(35,43,title,18,dark,bold=True)
        text(805,42,f"看图建模     /     钣金     ·     {page} / {count}",10,muted,"right")
        line(35,58,806,58,blue,1.5)
        line(35,541,806,541,pale)
        text(35,564,"单位 mm    ·    按标注和坐标核对    ·    折弯以直段切点为界    ·    展开与工艺参数需由加工方复核",9,muted)
        text(806,564,"比例自适应",9,muted,"right")
        text(36,82,f"展开  {fmt(w)} × {fmt(h)}       板厚  {fmt(p['thickness'])}       内半径  {fmt(p['radius'])}       K 因子  {fmt(p['k'])}",11,blue,bold=True)

    page=0
    for offset in range(0,len(rows),16):
        page+=1
        frame("展开图与折弯表",page)
        x,y=60,301
        scale=min(363/w,305/h)
        x+=.5*(363-w*scale)
        y+=.5*(305-h*scale)
        def xy(u,v):
            return x+u*scale,y-v*scale
        rect(x,y-h*scale,w*scale,h*scale,light,True)
        rect(x,y-h*scale,w*scale,h*scale,dark,False,1.1)
        for b in data["bends"]:
            color=up if b["angle"]>0 else down
            a,t=xy(b["offset"],h)
            line(a,t,a,y,color,1,(4,3))
            if len(data["bends"])<=9:
                text(a,t-7,str(b["index"]),8,color,"center",True)
        for i,item in enumerate(data["flat"],1):
            a,b=xy(item["x"],item["y"])
            r=item["diameter"]*.5*scale
            d=item["travel"]*.5*scale
            c.save()
            c.translate(a,b)
            if item["alongWidth"]:
                c.rotate(pi/2)
            c.arc(d,0,r,-pi/2,pi/2)
            c.arc(-d,0,r,pi/2,3*pi/2)
            c.close_path()
            c.set_source_rgb(1,1,1)
            c.fill_preserve()
            c.set_line_width(.85)
            c.set_source_rgb(*dark)
            c.stroke()
            c.restore()
            if r>=5 and len(data["flat"])<=24:
                text(a,b+2.3,str(i),7,blue,"center",True)
        dim(x,y+23,x+w*scale,y+23,fmt(w))
        dim(x-14,y-h*scale,x-14,y,fmt(h))
        line(46,489,67,489,up,1.2,(4,3))
        text(73,492,"向上折",9,up)
        line(130,489,150,489,down,1.2,(4,3))
        text(156,492,"向下折",9,down)
        text(220,492,"折弯中心线不可切割",9,down)
        text(46,516,"原点为左下角    ·    X 向右，Y 向上",9,muted)
        text(444,113,"直段列起点，折弯列中心。由左向右依次转向。",9,muted)
        rect(443,126,363,24,light,True)
        xs=[450,503,544,625,708,766]
        for pos,label in zip(xs,["类型","序号","X 坐标","长度 / 弧长","转角","方向"]):
            text(pos,142,label,9,dark,bold=True)
        for j,row in enumerate(rows[offset:offset+16]):
            cy=167+j*22
            for pos,val in zip(xs,row):
                text(pos,cy,val,9,blue if row[0]=="折弯" else dark)
            line(444,cy+6,806,cy+6,pale,.5)
        paper.show_page()
    for offset in range(0,len(p["holes"]),22):
        page+=1
        frame("孔位坐标表",page)
        text(805,82,"槽长为圆心距加直径，局部 X 从所在直段起点计算。",9,muted,"right")
        xs=[44,106,188,285,390,490,600,717]
        rect(35,93,770,22,light,True)
        for pos,label in zip(xs,["孔号","直段","局部 X","展开 X","Y","直径","圆心距","槽方向"]):
            text(pos,108,label,10,dark,bold=True)
        for j,hole in enumerate(p["holes"][offset:offset+22]):
            idx=offset+j
            flat=data["flat"][idx]
            row=[str(idx+1),str(hole["panel"]),fmt(hole["x"]),fmt(flat["x"]),fmt(flat["y"]),
                 fmt(flat["diameter"]),fmt(flat["travel"]),("Y" if flat["alongWidth"] else "X") if flat["travel"] else "圆孔"]
            y=132+j*18
            for pos,label in zip(xs,row):
                text(pos,y,label,9,dark)
            line(35,y+5,805,y+5,pale,.5)
        paper.show_page()
    paper.finish()
