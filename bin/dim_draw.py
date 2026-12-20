"""Keep dimension lines visible while rotating a model or zooming a sheet."""
from math import dist
from pathlib import Path
import tempfile

from convert_model import publish
from layout_model import output_ok

BLUE="#0e59b7"
TEAL="#007065"
PURPLE="#6c4bab"
ORANGE="#b6440b"
INK="#173454"


def segments(history):
    result=[]
    for i,pair in enumerate(history.rows):
        color=ORANGE if i==history.active else (BLUE,TEAL,PURPLE)[i%3]
        result.append(([p["point"] for p in pair],f"#{i+1}  "+history.caption(pair),color))
    if history.draft:
        text="A"
        if history.mesh and "diameter" in history.draft:
            text+=f"   D ~ {history.draft['diameter']:.2f} mm"
        result.append(([history.draft["point"]],text,ORANGE))
    return result


def position(pair,extent,bounds,scale,used):
    """Choose a nearby free label position. Coordinates are in screen pixels."""
    w,h=bounds
    a,b=pair[0],pair[-1]
    x,y=(a[0]+b[0])/2,(a[1]+b[1])/2
    tw,th=extent
    tw,th=tw/2+6*scale,th/2+4*scale
    gap=10*scale
    top=(0,-th-gap)
    right=(tw+gap,0)
    vertical=abs(b[0]-a[0])<.65*abs(b[1]-a[1])
    first,second=(right,top) if vertical else (top,right)
    best=None
    for k in range(1,7):
        for dx,dy in (first,second):
            for sign in (1,-1):
                px=min(w-tw-2,max(tw+2,x+sign*dx*k))
                py=min(h-th-2,max(th+2,y+sign*dy*k))
                rect=(px-tw,py-th,px+tw,py+th)
                overlap=sum(max(0,min(r,rect[2])-max(l,rect[0]))*max(0,min(v,rect[3])-max(u,rect[1]))
                            for l,u,r,v in used)
                candidate=overlap,px,py,rect
                if not overlap:
                    used.append(rect)
                    return px,py
                if best is None or overlap<best[0]:
                    best=candidate
    _,px,py,rect=best
    used.append(rect)
    return px,py


def layout(lines,bounds,scale,measure):
    """Returns visible lines and labels in top-left origin coordinates."""
    w,h=bounds
    used=[]
    for points,label,color in lines:
        x1,y1=points[0]
        x2,y2=points[-1]
        if max(x1,x2)<0 or min(x1,x2)>w or max(y1,y2)<0 or min(y1,y2)>h:
            continue
        mid=((x1+x2)/2,(y1+y2)/2)
        # Do not clamp off-screen labels over unrelated parts when zoomed in.
        if not 0<=mid[0]<=w or not 0<=mid[1]<=h:
            yield points,label,color,None,None
            continue
        extent=measure(label)
        pos=position(points,extent,bounds,scale,used)
        lead=(mid,pos) if dist(mid,pos)>35*scale else None
        yield points,label,color,pos,lead


def save_png(target,source,lines,scale):
    from mark_data import font
    from PIL import Image,ImageDraw
    target=output_ok(target,(".png",))
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".measure-") as root:
        staged=Path(root)/"marks.png"
        image=Image.new("RGB",source.size,"white")
        image.paste(source,mask=source.getchannel("A") if "A" in source.getbands() else None)
        image.info.clear()
        draw=ImageDraw.Draw(image)
        face=font(max(14,round(15*scale)))
        def measure(label):
            box=draw.textbbox((0,0),label,font=face)
            return box[2]-box[0],box[3]-box[1]
        items=list(layout(lines,image.size,scale,measure))
        for points,_,color,_,lead in items:
            if len(points)==2:
                draw.line(points,fill="white",width=max(3,round(scale*4)))
                draw.line(points,fill=color,width=max(2,round(scale*2)))
            if lead:
                draw.line(lead,fill=color,width=max(1,round(scale)))
            for x,y in points:
                r=scale*4.5
                draw.ellipse((x-r,y-r,x+r,y+r),fill=color,outline="white",width=max(1,round(1.2*scale)))
        for _,text,color,pos,_ in items:
            if pos:
                x,y=pos
                w,h=measure(text)
                r,s=w/2+scale*6,h/2+scale*4
                draw.rounded_rectangle((x-r,y-s,x+r,y+s),radius=4*scale,fill=color,
                                       outline="white",width=max(1,round(scale)))
                box=draw.textbbox((0,0),text,font=face)
                draw.text((x-w/2-box[0],y-h/2-box[1]),text,font=face,fill="white")
        image.save(staged,format="PNG")
        publish(staged,target)


def save_csv(target,history):
    if not history.rows:
        raise ValueError("还没有测量结果。")
    target=output_ok(target,(".csv",))
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".measure-") as root:
        staged=Path(root)/"measure.csv"
        staged.write_bytes(history.csv().encode("utf-8-sig"))
        publish(staged,target)
