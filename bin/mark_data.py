"""看图批注保留图片副本和可移动标记，不存文件路径或聊天记录。"""
import io
import json
import math
from pathlib import Path
import stat
import tempfile
import zipfile
from functools import lru_cache
from PIL import Image,ImageDraw,ImageFont

from convert_model import publish
from layout_model import output_ok
import sw_drawing_marks as engineering

BASIC=("箭头","方框","椭圆","画笔","文字")
KINDS=BASIC+engineering.ENGINEERING
COLORS={"红":"#de302c","蓝":"#1265d3","绿":"#00855d","橙":"#bd5600","黑":"#152339"}
WIDTHS={"细":.0022,"中":.0035,"粗":.0055}
MAX_PIXELS=45000000
MAX_OBJECTS=500
MAX_SIZE=220*1024*1024
MAX_META=4*1024*1024


def validate(items):
    if not isinstance(items,list) or len(items)>MAX_OBJECTS:
        raise ValueError("每页最多 500 个批注。")
    total=0
    calibrated=False
    for item in items:
        if not isinstance(item,dict) or set(item)!={"kind","xy","color","width","text"}:
            raise ValueError("批注格式不正确。")
        kind=item["kind"]
        coords=item["xy"]
        text=item["text"]
        if (kind not in KINDS or not isinstance(item["width"],str) or item["width"] not in WIDTHS
                 or not isinstance(item["color"],str) or item["color"] not in COLORS):
            raise ValueError("批注样式无法识别。")
        if (not isinstance(text,str) or len(text)>80 or not text.isprintable() and text or
                kind in engineering.LABEL and not text.strip() or kind not in engineering.LABEL and text):
            raise ValueError("备注需要 1 至 80 个可读字符。")
        engineering.check_label(kind,text)
        if kind=="校准":
            if calibrated:
                raise ValueError("一张图片只保留一条校准线。")
            calibrated=True
        if not isinstance(coords,list) or len(coords)%2 or not (
                len(coords)==2 if kind=="文字" else 4<=len(coords)<=4096 if kind=="画笔" else len(coords)==4):
            raise ValueError("批注点数异常。")
        if any(type(value) not in (float,int) or not 0<=value<=1 for value in coords):
            raise ValueError("批注超出页面。")
        if kind in engineering.ENGINEERING and coords[:2]==coords[2:]:
            raise ValueError("标注的两个点不能重合。")
        total+=len(coords)
    if total>140000:
        raise ValueError("画笔点数超过限值，请另存图片后继续。")
    return items


def translated(item,dx,dy):
    coords=item["xy"]
    dx=min(max(dx,-min(coords[0::2])),1-max(coords[0::2]))
    dy=min(max(dy,-min(coords[1::2])),1-max(coords[1::2]))
    return dict(item,xy=[min(1,max(0,x+(dx if i%2==0 else dy))) for i,x in enumerate(coords)])


def arrow(x,y,u,v,w):
    angle=math.atan2(v-y,u-x)
    size=min(5*w,math.hypot(v-y,u-x)*.75)
    return [(u,v)]+[(u-size*math.cos(angle+a),v-size*math.sin(angle+a)) for a in (.46,-.46)]


def weight(mark, size):
    return max(1,min(48,round(WIDTHS[mark["width"]]*max(size))))


@lru_cache(maxsize=12)
def font(size):
    for name in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc","NotoSansCJK-Regular.ttc",
                 "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc","DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name,size,index=2 if "NotoSansCJK" in name else 0)
        except OSError:
            pass
    return ImageFont.load_default()


def render(image,items):
    validate(items)
    w,h=image.size
    if w*h>MAX_PIXELS:
        raise ValueError("图片太大，请先裁切到所需区域。")
    result=Image.new("RGB",(w,h),"white")
    result.paste(image,(0,0),image.getchannel("A") if "A" in image.getbands() else None)
    draw=ImageDraw.Draw(result)
    for mark in items:
        points=[min((w,h)[i%2]-1,round(v*(w,h)[i%2])) for i,v in enumerate(mark["xy"])]
        color=COLORS[mark["color"]]
        size=weight(mark,(w,h))
        kind=mark["kind"]
        if kind in engineering.ENGINEERING:
            face=font(max(9,round(size*5.8)))
            for mode,xy,value in engineering.geometry(mark,(w,h),size,face):
                if mode=="text":
                    draw.text(xy,value,fill=color,font=face,anchor="mm")
                elif mode=="line":
                    draw.line(xy,fill=color,width=value,joint="curve")
                elif mode=="arrow":
                    draw.polygon(xy,fill=color)
                elif mode=="white":
                    draw.rectangle(xy,fill="white")
                else:
                    draw_shape=draw.ellipse if mode in ("disc","oval") else draw.rectangle
                    draw_shape(xy,fill=None if mode=="oval" else "white",outline=color,width=value)
        elif kind=="文字":
            x,y=points
            face=font(max(9,round(size*5.8)))
            text=mark["text"]
            box=draw.textbbox((0,0),text,font=face,anchor="lt")
            width,height=box[2]-box[0]+size*3,box[3]-box[1]+size*3
            x,y=max(0,min(w-width-1,x)),max(0,min(h-height-1,y))
            draw.rounded_rectangle([x,y,x+width,y+height],radius=size*1.1,fill="white",outline=color,width=max(1,size//2))
            draw.text((x+size*1.5,y+size*1.5),text,font=face,fill=color,anchor="lt")
        elif kind in ("方框","椭圆"):
            x,y,u,v=points
            frame=(min(x,u),min(y,v),max(x,u),max(y,v))
            (draw.rectangle if kind=="方框" else draw.ellipse)(frame,outline=color,width=size)
        else:
            draw.line(points,fill=color,width=size,joint="curve")
            if kind=="箭头":
                draw.polygon(arrow(*points,size),fill=color)
    return result


def save(path,background,items):
    target=output_ok(path,(".ffmark",".png",".pdf"))
    validate(items)
    if background.width*background.height>MAX_PIXELS:
        raise ValueError("图片太大。")
    ext=target.suffix.lower()
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".mark-") as temp:
        staged=Path(temp)/("marked"+ext)
        if ext==".ffmark":
            meta=json.dumps({"version":1,"items":items},ensure_ascii=False,allow_nan=False).encode()
            if len(meta)>MAX_META:
                raise ValueError("请减少画笔点数。")
            with zipfile.ZipFile(staged,"x",zipfile.ZIP_STORED) as z:
                z.writestr("marks.json",meta)
                with z.open("sheet.png","w") as stream:
                    clean=background.copy()
                    clean.info.clear()
                    clean.save(stream,format="PNG")
            if staged.stat().st_size>MAX_SIZE:
                raise ValueError("批注文件超过上限。")
        else:
            image=render(background,items)
            if ext==".pdf":
                image.save(staged,"PDF",resolution=max(image.size)/11,quality=95,subsampling=0,title="图纸批注")
            else:
                image.save(staged,"PNG")
        publish(staged,target)
    return target


def load(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>MAX_SIZE:
        raise ValueError("批注文件不存在或超过大小上限。")
    try:
        with zipfile.ZipFile(path) as doc:
            if sorted(doc.namelist())!=["marks.json","sheet.png"] or doc.getinfo("marks.json").file_size>MAX_META:
                raise ValueError
            if any(i.flag_bits&1 or i.compress_type!=zipfile.ZIP_STORED or i.file_size>MAX_SIZE or
                   stat.S_IFMT(i.external_attr>>16) not in (0,stat.S_IFREG) for i in doc.infolist()):
                raise ValueError
            meta=json.loads(doc.read("marks.json"))
            if (not isinstance(meta,dict) or set(meta)!={"version","items"} or
                    type(meta["version"]) is not int or meta["version"]!=1):
                raise ValueError
            with Image.open(io.BytesIO(doc.read("sheet.png")),formats=["PNG"]) as image:
                if image.width*image.height>MAX_PIXELS:
                    raise ValueError
                background=image.convert("RGBA")
                background.info.clear()
            return background,validate(meta["items"])
    except (ValueError,KeyError,TypeError,OSError,RuntimeError,SyntaxError,RecursionError,zipfile.BadZipFile,
            Image.DecompressionBombError) as exc:
        raise ValueError("无法打开批注，请核对工程版本和文件完整性。") from exc
