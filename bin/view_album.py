"""将 F3D 的多个观察方向排为本机 PDF。每页保留完整渲染分辨率。"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import cairo
from PIL import Image, ImageChops

from drawing import pdf_canvas, pdf_page


VIEWS = (
    ("总装全景", "-0.65,-0.53,-1", "0,1,0", False),
    ("背面全景", "0.77,-0.51,1", "0,1,0", False),
    ("正视", "1,0,0", "0,1,0", True),
    ("侧视", "0,0,-1", "0,1,0", True),
    ("俯视", "0,-1,0", "0,0,-1", True),
)
WIDTH,HEIGHT=3600,2700


def render(src, view, output):
    _,direction,up,orthogonal=view
    env=os.environ.copy()
    for name in ("OPENAI_API_KEY","FORMA_AI_COMMAND"):
        env.pop(name,None)
    env.update(LP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
    command=["f3d-clip","--rendering-backend=egl","--verbose=error","--grid=false","--axis=false",
             "--filename=false",f"--resolution={WIDTH},{HEIGHT}","--ambient-occlusion",
             "--anti-aliasing=fxaa","--light-intensity=1.3",f"--camera-view-up={up}",
             f"--camera-direction={direction}","--camera-zoom-factor=0.95","--background-color=#e7edf5",
             "--camera-orthographic="+("true" if orthogonal else "false"),"--output="+str(output),str(src)]
    job=subprocess.run(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,timeout=55,env=env)
    if job.returncode or not output.is_file():
        raise ValueError("未能生成三维视图，已保留原模型。")


def draw_pdf(dest, title, pages):
    """Each page is (label, path, visibility, note). Only renderer outputs are passed here."""
    paper,c,navy,blue,muted,_,_,text,line,rect,_=pdf_canvas(dest)
    paper.set_metadata(cairo.PDF_METADATA_TITLE, title+" · 三维看图")
    bg=(231/255,237/255,245/255)
    for index,(label,path,visibility,note) in enumerate(pages,1):
        pic=cairo.ImageSurface.create_from_png(str(path))
        w,h=pic.get_width(),pic.get_height()
        if (w,h)!=(WIDTH,HEIGHT):
            raise ValueError("高清图的分辨率不符合要求。")
        # Fit the complete non-background bounds within the right-hand panel.
        # A wide or off-centre view may otherwise extend underneath the legend.
        with Image.open(path) as image:
            rgb=image.convert("RGB")
            top_left=rgb.getpixel((0,0))
            bounds=ImageChops.difference(rgb,Image.new("RGB",rgb.size,top_left)).getbbox()
        if not bounds:
            raise ValueError("未检测到三维画面。")
        left,top,right,bottom=bounds
        scale=min(593/(right-left),537/(bottom-top),595/h)
        rect(0,0,842,595,tuple(v/255 for v in top_left),True)
        c.save()
        c.translate(523.5-(left+right)*scale/2,297.5-(top+bottom)*scale/2)
        c.scale(scale,scale)
        c.set_source_surface(pic)
        c.get_source().set_filter(cairo.FILTER_BEST)
        c.paint()
        c.restore()
        pic.finish()
        del rgb
        rect(0,0,205,595,(1,1,1),True)
        rect(0,0,205,5,blue,True)
        text(22,36,"Forma  /  F3D",13,navy,bold=True)
        text(22,90,"三维看图",10,blue,bold=True)
        text(22,126,label,22,navy,bold=True)
        # Wrap Chinese and Latin names using the actual font, without showing source paths.
        rest=" ".join(title.split())[:250]
        for i in range(4):
            if not rest:
                break
            text(22,155,"",11,muted)
            row=""
            for char in rest:
                if c.text_extents(row+char).x_advance>158:
                    break
                row+=char
            rest=rest[len(row):]
            if i==3 and rest:
                row=row[:-1]+"…"
            text(22,155+16*i,row,11,muted)
        line(22,256,180,256,bg,1.5)
        text(22,281,"显示范围",10,blue,bold=True)
        for j,row in enumerate(visibility.splitlines()[:3]):
            text(22,304+18*j,row,10.5,navy)
        if note:
            for j,row in enumerate(note.splitlines()[:4]):
                text(22,388+17*j,row,9.5,muted)
        text(22,514,"仅供看图，图像不按比例。",9.5,muted)
        text(22,532,"尺寸以原始工程标注为准。",9.5,muted)
        text(22,572,f"{index:02d}  /  {len(pages):02d}",12,navy,bold=True)
        text(180,572,f"{w} × {h}",9,muted,"right")
        paper.show_page()
    paper.finish()


def descriptions(info):
    shown=info["count"]
    hidden=info.get("hiddenCount",0)
    enabled=info.get("hiddenShown",False)
    extra=hidden-info.get("hiddenMissing",0) if enabled else 0
    visible=info["expected"]-(hidden if enabled else 0)
    if info.get("selection"):
        return f"单独查看  {shown} 个实例","\n".join(info["notices"])
    lines=[f"原图可见  {shown-extra} / {visible}"]
    if hidden:
        lines.append(f"隐藏件  {extra} / {hidden}" if enabled else f"按原图隐藏  {hidden} 个")
    lines.append(f"已显示  {shown} 个实例")
    notes=[]
    if info.get("retained"):
        notes.append(f"留存三维  {info['retained']}")
    if info.get("missing"):
        kind="隐藏实例" if info.get("missing")==info.get("hiddenMissing") else "实例"
        notes.append(f"{info['missing']} 个{kind}没有可读网格。")
    if info.get("gaps"):
        notes.append(f"{info['gaps']} 处显示网格不完整。")
    if info.get("skipped"):
        notes.append("已压缩的引用保持停用。")
    notes.append("颜色和材质为近似显示。")
    return "\n".join(lines),"\n".join(notes)


def build(src, dest, preview, metadata):
    if not src.is_file() or src.suffix.lower()!=".glb" or dest.exists() or preview.exists():
        raise ValueError("无法准备高清图册。")
    info=json.loads(metadata.read_text())
    summary,note=descriptions(info)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        folder=Path(td)
        pages=[]
        for i,view in enumerate(VIEWS,1):
            print(f"正在生成高清图册  {i} / {len(VIEWS)}   {view[0]}",file=sys.stderr,flush=True)
            target=folder/f"{i}.png"
            render(src,view,target)
            pages.append((view[0],target,summary,note))
        print("正在合并高清图册",file=sys.stderr,flush=True)
        staged=folder/"album.pdf"
        draw_pdf(staged,info["label"],pages)
        data=pdf_page(staged,preview,1)
        staged.replace(dest)
        return data


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("src","dest","preview","metadata"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    try:
        print(json.dumps(build(args.src,args.dest,args.preview,args.metadata)))
    except (ValueError,KeyError,OSError,cairo.Error,subprocess.TimeoutExpired):
        sys.exit("高清图册生成失败，请检查可用空间和三维显示。")

