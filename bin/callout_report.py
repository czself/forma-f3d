"""生成装配编号图和当前显示范围的实例表，序号与物料编码相互独立。"""
import math
import json
from pathlib import Path
import subprocess
import sys

COUNT=12


def layout(sheet,w,h):
    scale=min(483/w,437/h)
    x0,y0=299-w*scale/2,295-h*scale/2
    points=[]
    for item in sheet:
        px,py=item["anchor"]
        points.append((x0+px*w*scale,y0+py*h*scale,item["id"]))
    result={}
    # Keep dots outside the image. The same coordinates drive the PDF and preview hit tests.
    for side in (0,1):
        items=sorted((p for p in points if int(p[0]>=299)==side),key=lambda p:p[1])
        ys=[min(501,max(90,p[1])) for p in items]
        for j in range(1,len(items)):
            ys[j]=max(ys[j-1]+28,ys[j])
        if ys:
            ys[-1]=min(ys[-1],501)
        for j in reversed(range(len(items)-1)):
            ys[j]=min(ys[j+1]-28,ys[j])
        for (x,y,i),cy in zip(items,ys):
            result[i]=(x,y,557 if side else 41,cy)
    return x0,y0,scale,result


def draw(folder,data):
    import cairo
    from drawing import pdf_canvas
    surface=cairo.ImageSurface.create_from_png(str(folder/"view.png"))
    w,h=surface.get_width(),surface.get_height()
    doc,c,dark,blue,muted,pale,light,text,line,rect,_=pdf_canvas(folder/"drawing.pdf")
    doc.set_metadata(cairo.PDF_METADATA_TITLE,data["title"])
    white=(1.,1.,1.)
    def dot(x,y,r,color):
        c.set_source_rgb(*color)
        c.arc(x,y,r,0,math.tau)
        c.fill()
    def fit(label,width,size):
        c.set_font_size(size)
        if c.text_extents(label).x_advance<=width:
            return label
        # Repeated SW parts often differ only in the component suffix or configuration.
        end=label[-min(11,len(label)//3):] if len(label)>8 else ""
        label=label[:len(label)-len(end)]
        while label and c.text_extents(label+"…"+end).x_advance>width:
            label=label[:-1]
        return label+"…"+end
    rows=data["rows"]
    pages=math.ceil(len(rows)/COUNT)
    for page in range(pages):
        sheet=rows[page*COUNT:(page+1)*COUNT]
        x0,y0,scale,points=layout(sheet,w,h)
        rect(0,0,842,595,white,True)
        rect(0,0,842,5,blue,True)
        text(26,41,fit(data["title"],520,19),18,dark,bold=True)
        text(814,40,f"装配编号图     /     {data['view']}     /     {page+1}  ·  {pages}",10,muted,"right")
        line(26,57,814,57,pale)
        c.save()
        c.translate(x0,y0)
        c.scale(scale,scale)
        c.set_source_surface(surface)
        c.get_source().set_filter(cairo.FILTER_BEST)
        c.paint()
        c.restore()
        rect(x0,y0,w*scale,h*scale,pale,width=.5)
        text(581,83,"序号",10,blue,bold=True)
        text(628,83,"部件 / 实例",10,blue,bold=True)
        line(581,94,815,94,blue,width=1.1)
        for row,item in enumerate(sheet):
            i=item["id"]
            y=112+34.8*row
            if row%2==0:
                rect(579,y-15,235,33.5,light,True)
            dot(596,y,10,blue)
            text(596,y+3.3,str(i),9.5,white,"center",True)
            text(620,y-1,fit(item["name"],189,10),9.8,dark,bold=True)
            text(620,y+11,fit(item["detail"],189,8.5),8.5,muted)
        for i,(x,y,cx,cy) in points.items():
            line(x,y,cx,cy,white,2.9)
            line(x,y,cx,cy,blue,1.05)
            dot(x,y,3.5,white)
            dot(x,y,2.4,blue)
        for i,(_,_,cx,cy) in points.items():
            dot(cx,cy,11,blue)
            text(cx,cy+3.2,str(i),9.5,white,"center",True)
        line(26,534,814,534,pale)
        text(26,557,fit(data["scope"],771,10),10,dark,bold=True)
        text(26,576,"按当前视角编号，每个序号对应一个可见实例。引线指向可见表面，尺寸请查原图。",9,muted)
        text(814,576,"看图建模",9,blue,"right",True)
        doc.show_page()
    doc.finish()
    return pages


if __name__=="__main__":
    try:
        folder=Path(sys.argv[1])
        spec=json.load(sys.stdin)
        page=spec.get("page",1)
        if "rows" in spec:
            total=draw(folder,spec)
        else:
            total=spec["pages"]
        if not 1<=page<=total:
            raise ValueError("请检查页码。")
        subprocess.run(["pdftoppm","-png","-scale-to","1460","-f",str(page),"-l",str(page),"-singlefile",
                        folder/"drawing.pdf",folder/"preview"],capture_output=True,check=True,timeout=15)
        print(json.dumps({"pages":total,"page":page}))
    except (OSError,ImportError,ValueError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc)[:175] or "生成装配编号图失败。")
