"""等宽平行折弯钣金，尺寸使用折弯切点间的直段长度，孔位使用各段起点。"""

import csv
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BIN=Path(__file__).resolve().parent
MAX_SIZE=128*1024
KEYS={"width","thickness","radius","k","lengths","angles","holes"}
NAMES=("L 形角码","U 形底座","Z 形过渡板","帽形安装架","平板")


def default(index=0):
    lengths,angles=(
        ([55,36],[90]),([22,78,22],[90,90]),([35,24,35],[90,-90]),
        ([20,28,75,28,20],[90,-90,-90,90]),([82],()),
    )[index]
    mid=1+len(lengths)//2
    data=dict(width=60,thickness=2,radius=2,k=.4,lengths=list(lengths),angles=list(angles),holes=[])
    for panel in ([1,2] if index==0 else [1,3] if index==2 else [mid]):
        for y in (10,50):
            data["holes"].append(dict(panel=panel,x=lengths[panel-1]*.5,y=y,diameter=4.5,
                                      travel=8 if panel==1 and index==0 else 0,alongWidth=False))
    return data


def valid(n,lo,hi):
    return type(n) in (int,float) and lo<=n<=hi and math.isfinite(n)


def identities(p):
    if type(p)!=dict or set(p)!=KEYS:
        raise ValueError("钣金参数不完整。")
    if not valid(p["width"],1,5000) or not valid(p["thickness"],.1,32) or not valid(p["radius"],.1,1000):
        raise ValueError("板宽 1–5000 mm，板厚 0.1–32 mm，内半径 0.1–1000 mm。")
    if not valid(p["k"],0,1):
        raise ValueError("K 因子应为 0 到 1 之间的数。")
    lengths,angles=p["lengths"],p["angles"]
    if type(lengths)!=list or type(angles)!=list or not 1<=len(lengths)<=20 or len(angles)!=len(lengths)-1:
        raise ValueError("直段最多 20 段。每两段之间填一个折弯角度。")
    if not all(valid(t,.1,5000) for t in lengths) or sum(lengths)>30000:
        raise ValueError("直段长度需在 0.1–5000 mm 内，总长不超过 30000 mm。")
    if not all(valid(t,-175,175) and abs(t)>=.5 for t in angles):
        raise ValueError("折角填 ±0.5° 到 ±175°。正数向上转，负数向下转。")
    holes=p["holes"]
    if type(holes)!=list or len(holes)>96:
        raise ValueError("一次最多开 96 个圆孔或长圆孔。")
    seen=[]
    for i,h in enumerate(holes,1):
        if (not isinstance(h,dict) or set(h)!={"panel","x","y","diameter","travel","alongWidth"}
                or type(h.get("panel"))!=int or not 1<=h["panel"]<=len(lengths)
                or type(h["alongWidth"]) is not bool
                or not valid(h["diameter"],.1,3000) or not valid(h["travel"],0,4000)
                or not valid(h["x"],0,5000) or not valid(h["y"],0,5000)):
            raise ValueError(f"请检查孔 {i} 的直段编号、位置、直径和槽长。")
        x,y,d,t=h["x"],h["y"],h["diameter"]/2,h["travel"]/2
        if 0<t<.005:
            raise ValueError(f"孔 {i} 的两圆心距太小。圆孔请填 0。")
        dx,dy=(0,t) if h["alongWidth"] else (t,0)
        if (min(x-dx,lengths[h["panel"]-1]-x-dx,y-dy,p["width"]-y-dy)-d<.01):
            raise ValueError(f"孔 {i} 超出直段或太靠近边界。请减小尺寸或移动孔位。")
        for j,(panel,a,b,rx,ry,r) in enumerate(seen,1):
            if panel==h["panel"] and math.hypot(max(abs(x-a)-dx-rx,0),max(abs(y-b)-dy-ry,0))<r+d+.01:
                raise ValueError(f"孔 {j} 与孔 {i} 重叠或相切，请调整孔距。")
        seen.append((h["panel"],x,y,dx,dy,d))
    return p


def load(target):
    f=Path(target)
    if f.suffix.casefold()!=".ffsheet" or f.is_symlink() or not f.is_file() or f.stat().st_size>MAX_SIZE:
        raise ValueError("请打开有效的 .ffsheet 钣金工程。")
    try:
        data=json.loads(f.read_text("utf-8"))
        if set(data)!={"format","sheet"} or data["format"]!="ffsheet-1":
            raise ValueError
        return identities(data["sheet"])
    except (KeyError,ValueError,TypeError,RecursionError,OverflowError):
        raise ValueError("钣金工程格式或尺寸无效。") from None


def advance(pos,angle,distance):
    return [pos[0]+math.cos(angle)*distance,pos[1]+math.sin(angle)*distance]


def normal(pos,angle,distance):
    return [pos[0]-math.sin(angle)*distance,pos[1]+math.cos(angle)*distance]


def develop(p):
    identities(p)
    t,w,r,k=p["thickness"],p["width"],p["radius"],p["k"]
    # Build both skin paths around the same centre. Neutral length is for blank only.
    angle=length=travel=area=0.
    origin=[0,0]
    skins=[[],[]]
    panels=[]
    bends=[]
    for i,line in enumerate(p["lengths"]):
        end=advance(origin,angle,line)
        panels.append(dict(start=origin,angle=angle,length=line,offset=length))
        for j,side in enumerate((-.5,.5)):
            skins[j].append([normal(origin,angle,t*side),normal(end,angle,t*side)])
        length+=line
        travel+=line
        if i==len(p["angles"]):
            break
        theta=math.radians(p["angles"][i])
        direction=math.copysign(1.,theta)
        mid_radius=r+t*.5
        center=normal(end,angle,direction*mid_radius)
        for j,side in enumerate((-.5,.5)):
            skins[j].append([normal(center,angle+f*theta,t*side-direction*mid_radius) for f in (0,.5,1)])
        angle+=theta
        origin=normal(center,angle,-direction*mid_radius)
        allowance=abs(theta)*(r+k*t)
        bends.append(dict(index=i+1,angle=p["angles"][i],allowance=allowance,
                          offset=length+allowance*.5,start=length,end=length+allowance))
        length+=allowance
        travel+=abs(theta)*mid_radius
    low,high=skins
    profile=low+[[low[-1][-1],high[-1][-1]]]+[line[::-1] for line in reversed(high)]+[[high[0][0],low[0][0]]]
    holes=[]
    flat=[]
    for h in p["holes"]:
        seg=panels[h["panel"]-1]
        angle=seg["angle"]
        center=advance(seg["start"],angle,h["x"])
        common={key:h[key] for key in ("diameter","y","travel","alongWidth")}
        holes.append(dict(common,at=center,direction=angle))
        flat.append(dict(common,x=seg["offset"]+h["x"]))
        area+=math.pi*(h["diameter"]/2)**2+h["diameter"]*h["travel"]
    if length>50000:
        raise ValueError("展开长度超过 50000 mm，请减小尺寸或半径。")
    volume=(travel*w-area)*t
    section=dict(profile=profile,width=w,thickness=t,volume=volume,holes=holes)
    return dict(length=length,width=w,bends=bends,panels=panels,flat=flat,area=length*w-area,section=section)


def blank_spec(data):
    x,y,t=data["length"],data["width"],data["section"]["thickness"]
    corners=[[0,-t/2],[x,-t/2],[x,t/2],[0,t/2]]
    return dict(profile=[[p,corners[(i+1)%4]] for i,p in enumerate(corners)],
                holes=[dict(at=[h["x"],0],direction=0,**{k:v for k,v in h.items() if k!="x"}) for h in data["flat"]],
                width=y,thickness=t,volume=data["area"]*t)


def slot(h):
    x,y,r,t=h["x"],h["y"],h["diameter"]/2,h["travel"]/2
    if h["alongWidth"]:
        return [(x-r,y-t,1),(x+r,y-t,0),(x+r,y+t,1),(x-r,y+t,0)]
    return [(x-t,y-r,0),(x+t,y-r,1),(x+t,y+r,0),(x-t,y+r,1)]


def dxf(output,data,folds=True):
    sys.path.insert(0,str(Path.home()/".local/share/forma-f3d/python"))
    import ezdxf
    doc=ezdxf.new("R2010",units=4)
    doc.header["$MEASUREMENT"]=1
    doc.layers.add("CUT",color=7)
    space=doc.modelspace()
    x,y=data["length"],data["width"]
    space.add_lwpolyline([(0,0),(x,0),(x,y),(0,y)],close=True,dxfattribs={"layer":"CUT"})
    for h in data["flat"]:
        if h["travel"]:
            space.add_lwpolyline(slot(h),format="xyb",close=True,dxfattribs={"layer":"CUT"})
        else:
            space.add_circle((h["x"],h["y"]),h["diameter"]/2,dxfattribs={"layer":"CUT"})
    if folds:
        for layer,color in (("BEND_UP",3),("BEND_DOWN",1)):
            doc.layers.add(layer,color=color)
        for bend in data["bends"]:
            x=bend["offset"]
            layer="BEND_UP" if bend["angle"]>0 else "BEND_DOWN"
            space.add_line((x,0),(x,y),dxfattribs={"layer":layer})
    doc.saveas(output)


def write_bends(output,p,data):
    with output.open("x",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["序号","从左端到折弯中心 mm","转角 °","方向","展开弧长 mm","内半径 mm","板厚 mm","K 因子"])
        for b in data["bends"]:
            writer.writerow([b["index"],round(b["offset"],6),b["angle"],"向上" if b["angle"]>0 else "向下",
                             round(b["allowance"],6),p["radius"],p["thickness"],p["k"]])


def step(folder,name,spec):
    path=folder/name
    if path.exists() or path.is_symlink():
        raise ValueError("请使用新的预览目录。")
    result=subprocess.run([BIN/"step-tool","sheet",path],input=json.dumps(spec),text=True,capture_output=True,timeout=50)
    if result.returncode:
        raise ValueError(result.stderr.strip()[-220:] or "折弯实体生成失败。")
    readback=subprocess.run([BIN/"step-tool","inspect",path],capture_output=True,text=True,timeout=50)
    if readback.returncode:
        raise ValueError("无法读回 STEP 模型。")
    metrics=json.loads(readback.stdout)["metrics"]
    if (not metrics.get("valid") or metrics["bodies"]!=1 or
            abs(metrics["volume"]-spec["volume"])>max(.0001,spec["volume"]*1e-5)):
        raise ValueError("STEP 回读结果与截面尺寸不一致。")
    return dict(size=metrics["size"],volume=metrics["volume"],bodies=metrics["bodies"])


def generate(folder,p,files=True):
    folder=Path(folder)
    data=develop(p)
    folded=step(folder,"folded.step",data["section"])
    unfolded=step(folder,"flat.step",blank_spec(data))
    (folder/"sheet.ffsheet").write_text(json.dumps({"format":"ffsheet-1","sheet":p},indent=2,allow_nan=False)+"\n")
    write_bends(folder/"bends.csv",p,data)
    if files:
        dxf(folder/"flat.dxf",data)
        dxf(folder/"cut.dxf",data,False)
        from sheet_report import pdf
        pdf(folder/"bends.pdf",p,data)
    return dict(length=data["length"],width=data["width"],area=data["area"],bends=data["bends"],
                folded=folded,unfolded=unfolded)


def copy_result(src,dest):
    from layout_model import output_ok
    from convert_model import publish
    source=Path(src)
    target=output_ok(dest,(source.suffix,))
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".sheet-") as folder:
        staged=Path(folder)/source.name
        shutil.copyfile(source,staged)
        publish(staged,target)
    return target


if __name__=="__main__":
    try:
        if len(sys.argv)!=2:
            raise ValueError("缺少预览目录。")
        folder=Path(sys.argv[1])
        if not folder.is_dir() or folder.is_symlink() or any(folder.iterdir()):
            raise ValueError("钣金输出目录已被占用。")
        data=json.loads(sys.stdin.buffer.read(MAX_SIZE+1))
        print(json.dumps(generate(folder,data),ensure_ascii=False,allow_nan=False))
    except (ImportError,RuntimeError,ValueError,KeyError,TypeError,OSError,OverflowError,subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc)[:250] or "未生成钣金模型。")
