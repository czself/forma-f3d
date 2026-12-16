"""在独立进程中预览 PDF、SVG 和 DXF 并输出板件图纸。"""

import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

from part import Part

# 可选的纯 Python DXF 模块，独立于用户其他 Python 项目。
sys.path.append(str(Path.home()/".local/share/forma-f3d/python"))
os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MPLBACKEND="Agg", LC_ALL="C.UTF-8")
for key in ("OPENAI_API_KEY", "FORMA_AI_COMMAND"):
    os.environ.pop(key, None)
SIDE = 3000


def pdf_page(path, output, page):
    job = subprocess.run(["pdfinfo", path],capture_output=True,timeout=12)
    match = re.search(rb"^Pages:\s+(\d+)",job.stdout,re.M)
    if job.returncode or not match:
        raise ValueError("无法读取 PDF，请检查文件是否损坏或加密。")
    total = int(match[1])
    if not 1<=page<=total:
        raise ValueError(f"请输入 1 到 {total} 之间的页码。")
    job = subprocess.run(["pdftoppm","-scale-to",str(SIDE),"-singlefile","-png",
                          "-f",str(page),"-l",str(page),path,output.with_suffix("")],
                         capture_output=True,timeout=35)
    if job.returncode or not output.is_file():
        raise ValueError("无法预览指定的 PDF 页面。")
    return {"pages":total,"page":page,"type":"PDF"}


def svg_image(path,output):
    import cairo
    import gi
    gi.require_version("Rsvg","2.0")
    from gi.repository import Rsvg
    # 无 base URI，SVG 不会加载本地文件或网络引用。
    doc = Rsvg.Handle.new_from_data(path.read_bytes())
    _,_,_,_,has_box,rect = doc.get_intrinsic_dimensions()
    ok,w,h = doc.get_intrinsic_size_in_pixels()
    if not ok:
        w,h = (rect.width,rect.height) if has_box else (1200,900)
    if not math.isfinite(w+h) or w<=0 or h<=0:
        raise ValueError("无法读取 SVG 的画布尺寸。")
    ratio = SIDE/max(w,h)
    view = Rsvg.Rectangle()
    view.width, view.height = max(1,round(w*ratio)), max(1,round(h*ratio))
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24,int(view.width),int(view.height))
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(1,1,1)
    ctx.paint()
    doc.render_document(ctx,view)
    surface.write_to_png(str(output))
    return {"pages":1,"page":1,"type":"SVG"}


def dxf_page(path,output,page,visible=None):
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.addons.drawing.properties import LayoutProperties
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from ezdxf.addons.drawing.config import Configuration,ImagePolicy
    doc = ezdxf.readfile(path)
    layouts = list(doc.layouts)
    layouts = [layout for layout in layouts if len(layout) and
               (layout.name=="Model" or any(e.dxftype()!="VIEWPORT" for e in layout))]
    if not layouts:
        raise ValueError("此 DXF 没有可显示的图元。")
    if not 1<=page<=len(layouts):
        raise ValueError(f"请输入 1 到 {len(layouts)} 之间的布局号。")
    layout=layouts[page-1]
    if len(layout)>100000:
        raise ValueError("此布局图元数超过 10 万，请另存较小的图纸。")
    from collections import Counter
    counts=Counter(e.dxf.layer.casefold() for e in layout)
    layers=[]
    if len(doc.layers)<=3000:
        if visible is not None:
            if not isinstance(visible,list) or not visible or not all(isinstance(s,str) for s in visible):
                raise ValueError("请保留至少一个图层。")
            wanted=set(visible)
            if not wanted.issubset({layer.dxf.name for layer in doc.layers}):
                raise ValueError("图层名称发生变化，请先重新打开图纸。")
        for layer in doc.layers:
            name=layer.dxf.name
            enabled=not layer.is_off() and not layer.is_frozen()
            show=enabled if visible is None else name in wanted
            layers.append([name,counts[name.casefold()],enabled,show])
            if visible is not None:
                if show:
                    layer.on()
                    layer.thaw()
                else:
                    layer.off()
    if visible is not None and not any(count and show for _,count,_,show in layers):
        raise ValueError("所选图层没有可直接显示的图元。")
    config=Configuration(image_policy=ImagePolicy.IGNORE,min_lineweight=3)
    # Keep the final world-to-image mapping for measurements. Do not infer it from the rendered margins.
    fig=Figure(figsize=(12,9),dpi=240)
    canvas=FigureCanvasAgg(fig)
    axes=fig.add_axes([0,0,1,1])
    style=LayoutProperties.from_layout(layout)
    style.set_colors("#ffffff","#172a45")
    backend=MatplotlibBackend(axes,adjust_figure=False)
    Frontend(RenderContext(doc),backend,config).draw_layout(layout,layout_properties=style,finalize=True)
    canvas.draw()
    canvas.print_png(str(output))
    scale={}
    factor={1:25.4,2:304.8,4:1,5:10,6:1000}.get(doc.units)
    if layout.name=="Model" and factor:
        dx,dy=axes.transData.get_matrix().diagonal()[:2]
        if math.isclose(dx,dy,rel_tol=1e-8) and math.isfinite(dx) and dx>0:
            candidates=set()
            for entity in layout:
                if len(candidates)>5000:
                    break
                if entity.dxf.invisible or (doc.layers.has_entry(entity.dxf.layer)
                        and (doc.layers.get(entity.dxf.layer).is_off() or doc.layers.get(entity.dxf.layer).is_frozen())):
                    continue
                if entity.dxftype()=="LINE":
                    for vertex in (entity.dxf.start,entity.dxf.end):
                        candidates.add((vertex.x,vertex.y))
                if entity.dxftype() in ("CIRCLE","ARC") and entity.dxf.extrusion.isclose((0,0,1)):
                    p=entity.dxf.center
                    candidates.add((p.x,p.y))
                if entity.dxftype()=="LWPOLYLINE" and entity.dxf.extrusion.isclose((0,0,1)):
                    for p in entity:
                        candidates.add((float(p[0]),float(p[1])))
                        if len(candidates)>5000:
                            break
            snap=[]
            if 0<len(candidates)<=5000:
                w,h=canvas.get_width_height()
                snap=[[float(x),float(h-y)] for x,y in axes.transData.transform(sorted(candidates))
                      if 0<=x<=w and 0<=y<=h]
            scale={"mmPerPixel":float(factor/dx),"snap":snap}
    units={1:"英寸",2:"英尺",4:"mm",5:"cm",6:"m"}.get(doc.units,"单位未指定")
    return {"pages":len(layouts),"page":page,"type":"DXF",
            "title":"模型空间" if layout.name=="Model" else layout.name,
            "units":units,"entities":len(layout),"layers":layers,
            "shown":sum(n for _,n,_,on in layers if on) if layers else len(layout),**scale}


def preview(path,output,page=1,visible=None):
    if not path.is_file() or path.stat().st_size > 150*1024*1024:
        raise ValueError("找不到图纸，或文件超过 150 MB。")
    ext=path.suffix.lower()
    if ext==".pdf":
        return pdf_page(path,output,page)
    if ext==".svg" and page==1:
        return svg_image(path,output)
    if ext==".dxf":
        return dxf_page(path,output,page,visible)
    raise ValueError("请使用 PDF、SVG 或 DXF 图纸。")


def dxf_profile(p, output):
    """1:1，原点为底面中心。采用圆和带圆弧的闭合多段线，无三角网格投影。"""
    import ezdxf
    doc = ezdxf.new("R2010",units=4)
    doc.header["$MEASUREMENT"] = 1
    for key,color in {"OUTLINE":7,"THROUGH":5,"BLIND":3,"COUNTERBORE":1,"CHAMFER":6}.items():
        doc.layers.add(key,color=color)
    space=doc.modelspace()

    def outline(offset,layer):
        a,b=p.width/2-offset,p.height/2-offset
        r=max(0,p.corner-offset)
        attr={"layer":layer}
        if p.profile=="circle":
            space.add_circle((0,0),a,dxfattribs=attr)
        elif r:
            bend=math.tan(math.pi/8)
            points=[(-a+r,-b,0),(a-r,-b,bend),(a,-b+r,0),(a,b-r,bend),
                    (a-r,b,0),(-a+r,b,bend),(-a,b-r,0),(-a,-b+r,bend)]
            space.add_lwpolyline(points,format="xyb",close=True,dxfattribs=attr)
        else:
            space.add_lwpolyline([(-a,-b),(a,-b),(a,b),(-a,b)],close=True,dxfattribs=attr)
    outline(0,"OUTLINE")
    if p.edge:
        outline(p.edge,"CHAMFER")
    for hole in p.holes:
        r=hole.diameter/2
        attr={"layer":"BLIND" if hole.depth else "THROUGH"}
        if hole.length:
            (x1,y1),(x2,y2)=hole.endpoints()
            t=math.radians(hole.angle)
            u,v=r*math.sin(t),-r*math.cos(t)
            points=[(x1+u,y1+v,0),(x2+u,y2+v,1),(x2-u,y2-v,0),(x1-u,y1-v,1)]
            space.add_lwpolyline(points,format="xyb",close=True,dxfattribs=attr)
        else:
            space.add_circle((hole.x,hole.y),r,dxfattribs=attr)
            if hole.counterbore:
                space.add_circle((hole.x,hole.y),hole.counterbore/2,dxfattribs={"layer":"COUNTERBORE"})
    doc.set_modelspace_vport(height=max(p.height,p.width)*1.25)
    doc.saveas(output)


def fmt(value):
    return f"{value:.6g}" if abs(value)>1e-9 else "0"


def pdf_canvas(output):
    import cairo
    paper=cairo.PDFSurface(str(output),842,595)
    c=cairo.Context(paper)
    dark=(.08,.17,.28)
    blue=(.065,.32,.68)
    muted=(.29,.39,.51)
    pale=(.79,.84,.9)
    light=(.93,.96,.99)
    def text(x,y,s,size=10,color=dark,align="left",bold=False):
        c.select_font_face("Noto Sans CJK SC",cairo.FONT_SLANT_NORMAL,
                           cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_source_rgb(*color)
        c.set_font_size(size)
        ext=c.text_extents(s)
        if align=="center":
            x-=ext.x_advance/2
        elif align=="right":
            x-=ext.x_advance
        c.move_to(x,y)
        c.show_text(s)

    def line(x,y,xx,yy,color=dark,width=1,dashes=()):
        c.set_line_width(width)
        c.set_source_rgb(*color)
        c.set_dash(dashes)
        c.move_to(x,y)
        c.line_to(xx,yy)
        c.stroke()
        c.set_dash(())

    def rectangle(x,y,w,h,color,fill=False,width=1):
        c.rectangle(x,y,w,h)
        c.set_source_rgb(*color)
        c.set_line_width(width)
        c.fill() if fill else c.stroke()

    def dimension(x1,y1,x2,y2,s):
        horizontal=y1==y2
        line(x1,y1,x2,y2,blue,.8)
        for x,y,sign in [(x1,y1,1),(x2,y2,-1)]:
            for k in (-1,1):
                line(x,y,x+5*sign if horizontal else x+k*2,y+k*2 if horizontal else y+5*sign,blue,.8)
        c.save()
        c.translate((x1+x2)/2,(y1+y2)/2)
        if not horizontal:
            c.rotate(-math.pi/2)
        text(0,-5,s,10,blue,"center",True)
        c.restore()

    return paper,c,dark,blue,muted,pale,light,text,line,rectangle,dimension


def pdf_sheet(p,output):
    """A4 横向尺寸图和孔位表。纸面比例按外形自动缩放，坐标与孔号对应。"""
    paper,c,dark,blue,muted,pale,light,text,line,rectangle,dimension=pdf_canvas(output)
    rows=16
    total=max(1,math.ceil(len(p.holes)/rows))
    height=p.width if p.profile=="circle" else p.height
    scale=min(345/p.width,278/height)
    cx,cy=247,251
    a,b=p.width*scale/2,height*scale/2
    def contour(delta):
        ca,cb=a-delta,b-delta
        radius=max(0,p.corner*scale-delta)
        c.new_path()
        if p.profile=="circle":
            c.arc(cx,cy,ca,0,math.tau)
        elif radius:
            for n,(x,y) in enumerate(((cx+ca-radius,cy+cb-radius),(cx-ca+radius,cy+cb-radius),
                                       (cx-ca+radius,cy-cb+radius),(cx+ca-radius,cy-cb+radius))):
                c.arc(x,y,radius,n*math.pi/2,(n+1)*math.pi/2)
            c.close_path()
        else:
            c.rectangle(cx-ca,cy-cb,2*ca,2*cb)
        c.set_source_rgb(*dark)
        c.set_line_width(1.25 if not delta else .55)
        c.stroke()
    for page in range(total):
        rectangle(16,16,810,563,dark)
        line(16,63,826,63,dark)
        title="圆盘" if p.profile=="circle" else "矩形板"
        text(30,46,title+"   /   尺寸与孔位图",17,dark,bold=True)
        text(810,43,"FORMA   /   F3D       ·       单位 mm       ·       "+str(page+1)+" / "+str(total),
             10,muted,"right")
        line(456,63,456,537,pale)
        text(30,84,"俯视图   XY",11,dark,bold=True)
        contour(0)
        if p.edge:
            contour(p.edge*scale)
        line(cx-a-12,cy,cx+a+12,cy,muted,.55,(8,2,2,2))
        line(cx,cy-b-12,cx,cy+b+12,muted,.55,(8,2,2,2))
        for x in [cx-a,cx+a]:
            line(x,cy+b+4,x,cy+b+28,blue,.55)
        dimension(cx-a,cy+b+23,cx+a,cy+b+23,("Ø" if p.profile=="circle" else "")+fmt(p.width))
        if p.profile!="circle":
            for y in [cy-b,cy+b]:
                line(cx-a-30,y,cx-a-5,y,blue,.55)
            dimension(cx-a-25,cy-b,cx-a-25,cy+b,fmt(height))
        first=page*rows
        for i,h in enumerate(p.holes):
            active=first<=i<first+rows
            x,y=cx+h.x*scale,cy-h.y*scale
            c.save()
            c.translate(x,y)
            c.rotate(-math.radians(h.angle))
            r=h.diameter*scale/2
            u=(h.length-h.diameter)*scale/2 if h.length else 0
            c.new_path()
            c.arc(u,0,r,-math.pi/2,math.pi/2)
            c.arc(-u,0,r,math.pi/2,3*math.pi/2)
            c.close_path()
            c.set_source_rgb(*(dark if active else pale))
            c.set_line_width(1.1)
            c.stroke()
            if h.counterbore:
                c.arc(0,0,h.counterbore*scale/2,0,math.tau)
                c.stroke()
            c.restore()
            if active:
                line(x-3,y,x+3,y,blue,.65)
                line(x,y-3,x,y+3,blue,.65)
                text(x+5,y-5,str(i+1),9,blue,bold=True)
        text(30,452,"外形侧视   XZ",11,dark,bold=True)
        hside=min(49,max(4,p.depth*scale))
        rectangle(cx-a,487-hside/2,2*a,hside,dark)
        dimension(cx+a+21,487-hside/2,cx+a+21,487+hside/2,fmt(p.depth))
        text(470,84,"孔位表   /   原点在底面中心，X 向右、Y 向上",11,dark,bold=True)
        xs=(482,524,577,667,773)
        rectangle(468,96,346,23,light,True)
        for x,label in zip(xs,("序号","X","Y","孔径或槽长 × 宽","深度")):
            text(x,112,label,9,muted,"center",True)
        if not p.holes:
            text(480,142,"本零件没有孔槽。",11,muted)
        for i,h in enumerate(p.holes[first:first+rows],first):
            y=135+(i-first)*23
            info="Ø"+fmt(h.diameter)
            depth=fmt(h.depth) if h.depth else "通"
            if h.length:
                info=fmt(h.length)+" × "+fmt(h.diameter)+"  "+fmt(h.angle)+"°"
            elif h.counterbore:
                info+=" / 沉 Ø"+fmt(h.counterbore)
                depth+=" / 沉 "+fmt(h.counter_depth)
            for j,(x,label) in enumerate(zip(xs,(str(i+1),fmt(h.x),fmt(h.y),info,depth))):
                text(x,y,label,min(10,(28,43,43,117,69)[j]/max(1,len(label)*.7)),
                     blue if j==0 else dark,"center")
            line(468,y+7,814,y+7,pale,.5)
        text(470,522,"深度自顶面向下。槽角度从 X 正向逆时针计算。",9,muted)
        line(16,537,826,537,dark)
        desc=("外径 Ø"+fmt(p.width) if p.profile=="circle" else
              "长 "+fmt(p.width)+"    宽 "+fmt(height)+"    四角 R"+fmt(p.corner))
        text(30,562,desc+"    厚 "+fmt(p.depth)+"    顶边倒角 "+fmt(p.edge)+"    孔槽 "+str(len(p.holes))+" 处",11,dark,bold=True)
        text(811,561,"示意图   以标注尺寸为准",10,muted,"right")
        c.show_page()
    paper.finish()


if __name__=="__main__":
    try:
        cmd,source,target=sys.argv[1:4]
        src,out=Path(source).resolve(),Path(target).resolve()
        if cmd=="preview" and out.suffix.lower()==".png":
            visible=json.loads(Path(sys.argv[5]).read_text()) if len(sys.argv)>5 else None
            print(json.dumps(preview(src,out,int(sys.argv[4]),visible),ensure_ascii=False))
        elif cmd in ("project","sheet") and out.suffix.lower()==".pdf":
            from projection import draw_projection
            draw_projection(src,out,pdf_canvas,fmt)
            if cmd=="sheet":
                print(json.dumps(pdf_page(out,Path(sys.argv[4]),1)))
        elif cmd=="part" and out.suffix.lower() in (".dxf",".pdf"):
            p=Part.loads(src.read_text())
            (dxf_profile if out.suffix.lower()==".dxf" else pdf_sheet)(p,out)
        else:
            raise ValueError("图纸操作不受支持。")
    except ImportError:
        sys.exit("图纸组件尚未安装，请检查 ezdxf、Cairo、Rsvg 和 Matplotlib。")
    except subprocess.TimeoutExpired:
        sys.exit("渲染图纸超时，请尝试较小的文件。")
    except ValueError as exc:
        sys.exit(str(exc)[:180])
    except Exception:
        sys.exit("图纸读取或导出失败，请检查文件格式和权限。")
