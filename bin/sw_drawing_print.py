"""在独立的图纸工作进程中绘制标题栏和矢量批注。底图始终是用户当前查看的原始像素。"""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __name__=="__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from convert_model import publish
from layout_model import output_ok
import mark_data as marks
import sw_drawing_marks as engineering


PAPERS = {"A4 横向":(297,210), "A4 纵向":(210,297), "A3 横向":(420,297), "A3 纵向":(297,420)}
FIELDS = {"图名":36, "图号":24, "版本":12, "制作":16, "校对":16, "材料":18, "备注":56}
MM = 72 / 25.4


def checked(options):
    if not isinstance(options,dict) or set(options) != {"纸张", *FIELDS}:
        raise ValueError("标题栏内容不完整。")
    if not isinstance(options["纸张"],str) or options["纸张"] not in PAPERS:
        raise ValueError("请选 A4 或 A3，并指定方向。")
    for key,limit in FIELDS.items():
        value = options[key]
        if not isinstance(value,str) or (value and not value.isprintable()) or len(value)>limit:
            raise ValueError(f"{key}最多 {limit} 个可读字符。")
    if not options["图名"].strip():
        raise ValueError("请填写图名。")
    return options


def export_sheet(path, image, items, options):
    target = output_ok(path, (".pdf",))
    checked(options)
    marks.validate(items)
    if image.width*image.height > marks.MAX_PIXELS or max(image.size)>32000:
        raise ValueError("图片太大，请先裁切到需要的范围。")
    python = Path("/usr/bin/python3")
    if not python.is_file():
        python = Path(sys.executable)
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".forma-print-") as temp:
        folder = Path(temp)
        clean = image.convert("RGBA")
        clean.info.clear()
        clean.save(folder/"background.png", format="PNG")
        data = json.dumps({"fields":options,"marks":items},allow_nan=False,ensure_ascii=False).encode("utf-8")
        env = {k:os.environ[k] for k in ("HOME","PATH","TMPDIR","XDG_CACHE_HOME") if k in os.environ}
        env.update(LC_ALL="C.UTF-8",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
        try:
            result = subprocess.run([python, "-IB", Path(__file__).resolve()], cwd=folder,
                                    input=data, capture_output=True, timeout=35, env=env)
        except subprocess.TimeoutExpired:
            raise ValueError("排版超时，请减少批注或缩小底图后重试。") from None
        if result.returncode:
            if result.returncode == 3:
                raise ValueError("当前未安装图纸导出组件，请先使用“导出图片 / PDF”。")
            raise ValueError("图纸排版未完成，原图与已有文件保持不变。")
        staged = folder/"sheet.pdf"
        publish(staged,target)
    return target


def color(ctx, value):
    ctx.set_source_rgb(*(int(value[n:n+2],16)/255 for n in (1,3,5)))


def centered(ctx, x, y, value, size, ink, width=None):
    if not value:
        return
    color(ctx,ink)
    ctx.set_font_size(size)
    ext = ctx.text_extents(value)
    if width and ext.width > width:
        ctx.set_font_size(size*width/ext.width)
        ext = ctx.text_extents(value)
    ctx.move_to(x-ext.x_bearing-ext.width/2,y-ext.y_bearing-ext.height/2)
    ctx.show_text(value)


def path(ctx, xy):
    ctx.move_to(xy[0],xy[1])
    for x,y in zip(xy[2::2],xy[3::2]):
        ctx.line_to(x,y)


def draw_marks(ctx, items, size):
    w,h=size
    for item in items:
        ink = marks.COLORS[item["color"]]
        stroke = marks.weight(item,size)
        fs = max(9, round(stroke*5.8))
        face = marks.font(fs)
        kind = item["kind"]
        if kind in engineering.ENGINEERING:
            shapes = engineering.geometry(item,size,stroke,face)
        else:
            xy = [min(size[i%2]-1,x*size[i%2]) for i,x in enumerate(item["xy"])]
            if kind=="文字":
                left,top,right,bottom=face.getbbox(item["text"])
                width,height=right-left+stroke*3,bottom-top+stroke*3
                x,y=max(0,min(w-width-1,xy[0])),max(0,min(h-height-1,xy[1]))
                shapes=[("box",(x,y,x+width,y+height),max(1,stroke//2)),
                        ("text",(x+width/2,y+height/2),item["text"])]
            elif kind in ("方框","椭圆"):
                shapes=[("oval" if kind=="椭圆" else "outline",xy,stroke)]
            else:
                shapes=[("line",xy,stroke)]
                if kind=="箭头":
                    shapes.append(("arrow",[v for p in marks.arrow(*xy,stroke) for v in p],stroke))
        for mode,xy,value in shapes:
            color(ctx,ink)
            if mode=="text":
                centered(ctx,*xy,value,fs,ink)
                continue
            ctx.set_line_width(max(.1,value))
            if mode in ("line","arrow"):
                path(ctx,xy)
                if mode=="arrow":
                    ctx.close_path()
                    ctx.fill()
                else:
                    ctx.stroke()
                continue
            x,y,u,v=xy
            if mode in ("oval","disc"):
                if abs(u-x)<1e-5 or abs(v-y)<1e-5:
                    continue
                ctx.save()
                ctx.translate((u+x)/2,(v+y)/2)
                ctx.scale(abs(u-x)*.5,abs(v-y)*.5)
                ctx.arc(0,0,1,0,2*math.pi)
                ctx.restore()
            else:
                ctx.rectangle(x,y,u-x,v-y)
            if mode in ("white","disc","box"):
                ctx.set_source_rgb(1,1,1)
                ctx.fill_preserve()
                color(ctx,ink)
            if mode=="white":
                ctx.new_path()
            else:
                ctx.stroke()


def title_block(ctx, x, y, width, height, options):
    dark, blue, pale = "#172f4d","#185588","#edf3f9"
    def cell(left, top, w, h, key, text, bold=False):
        ctx.rectangle(left,top,w,h)
        if bold:
            color(ctx,pale)
            ctx.fill_preserve()
        color(ctx,dark)
        ctx.set_line_width(.55)
        ctx.stroke()
        centered(ctx,left+19,top+h/2,key,8,blue,34)
        centered(ctx,left+w/2+17,top+h/2,text,12 if bold else 9,dark,w-48)
    row = height / 3
    cell(x,y,width*.51,row,"图名",options["图名"],True)
    cell(x+width*.51,y,width*.31,row,"图号",options["图号"])
    cell(x+width*.82,y,width*.18,row,"版本",options["版本"])
    for key,left,fraction in (("材料",0,.29),("制作",.29,.24),("校对",.53,.24)):
        cell(x+width*left,y+row,width*fraction,row,key,options[key])
    cell(x+width*.77,y+row,width*.23,row,"纸张",options["纸张"])
    cell(x,y+row*2,width*.64,row,"备注",options["备注"])
    cell(x+width*.64,y+row*2,width*.36,row,"比例","示意图 · 请勿按图量取")


def render_pdf(source, output, items, options):
    import cairo
    checked(options)
    marks.validate(items)
    width,height = [n*MM for n in PAPERS[options["纸张"]]]
    sheet = cairo.PDFSurface(str(output),width,height)
    ctx = cairo.Context(sheet)
    ctx.select_font_face("Noto Sans CJK SC",cairo.FONT_SLANT_NORMAL,cairo.FONT_WEIGHT_NORMAL)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgb(1,1,1)
    ctx.paint()
    border = 9*MM
    title_height = 24*MM
    x,y = border,border
    w,h = width-2*border,height-2*border
    image = cairo.ImageSurface.create_from_png(str(source))
    iw,ih = image.get_width(),image.get_height()
    scale = min((w-10*MM)/iw,(h-title_height-10*MM)/ih)
    ctx.save()
    ctx.translate(x+(w-iw*scale)/2,y+(h-title_height-ih*scale)/2)
    ctx.scale(scale,scale)
    ctx.rectangle(0,0,iw,ih)
    ctx.clip()
    ctx.set_source_surface(image)
    ctx.paint()
    draw_marks(ctx,items,(iw,ih))
    ctx.restore()
    title_block(ctx,x,y+h-title_height,w,title_height,options)
    color(ctx,"#172f4d")
    ctx.set_line_width(1.05)
    ctx.rectangle(x,y,w,h)
    ctx.stroke()
    ctx.show_page()
    sheet.finish()


if __name__=="__main__":
    try:
        args=json.loads(sys.stdin.buffer.read(marks.MAX_META+65536))
        render_pdf("background.png","sheet.pdf",args["marks"],args["fields"])
    except ImportError:
        sys.exit(3)
