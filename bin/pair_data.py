"""文件对照的本地输入和只读转换。工作进程通过管道接收主窗口发来的两个文件。"""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
from references import DRAWINGS, PICTURES

BIN=Path(__file__).resolve().parent
SOLID={".step",".stp",".igs",".iges",".brep"}
MODEL=SOLID|{".sldasm",".sldprt",".stl",".obj",".ply",".3mf",".glb",".ffsheet",".ffasm",".ff3d",".fpart"}
FLAT=DRAWINGS|PICTURES|{".ffmark",".slddrw"}
SUPPORTED=MODEL|FLAT
MB=1024*1024
MAX_TRI=6_000_000


def valid_file(path):
    p=Path(path)
    if (p.suffix.lower() not in SUPPORTED or not p.is_file() or p.is_symlink()
            or p.name.startswith("~$")):
        raise ValueError("请选择本机支持的普通模型、图纸、图片或工程文件。")
    if not 0<p.stat().st_size<=260*MB:
        raise ValueError("不能对照空文件或超过 260 MiB 的文件。")
    return p.absolute()


def source_record(p,page=1):
    path=valid_file(p)
    stat=path.stat()
    if not isinstance(page,int) or isinstance(page,bool) or not 0<page<1000000:
        raise ValueError("页码必须是正整数。")
    return {"path":str(path),"page":page,"stamp":[stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]}


def checked(source):
    if not isinstance(source,dict) or source_record(source["path"],source["page"])!=source:
        raise ValueError("文件已经发生变化，请重新打开后对照。")
    return Path(source["path"])


def step_call(command,*args,folder=None,data=None):
    result=subprocess.run([BIN/"step-tool",command,*args],input=json.dumps(data).encode() if data is not None else b"",
                          capture_output=True,cwd=folder,timeout=100)
    if result.returncode:
        raise ValueError("实体读取失败，请核对文件或另存有效 STEP。")
    return json.loads(result.stdout)


def prepare_model(path,work):
    """Return a display file plus measured facts. Never execute project scripts."""
    kind=path.suffix.lower()
    info={"type":kind[1:].upper(),"approx":True}
    if kind==".ff3d":
        from project import unpack_project
        project=work/"project"
        record=unpack_project(path,project)
        path=project/("model.step" if "model.step" in record["outputs"] else "model.glb")
    elif kind==".ffsheet":
        from sheet_metal import develop,load
        spec=develop(load(path))["section"]
        path=work/"folded.step"
        step_call("sheet",path,data=spec)
    elif kind==".ffasm":
        from layout_model import unpack
        parts=unpack(path,work)
        path=work/"layout.step"
        step_call("assemble",path,folder=work,data=[{k:v for k,v in item.items() if k!="name"} for item in parts])
    elif kind==".fpart":
        from part import Part
        if path.stat().st_size>MB:
            raise ValueError("零件参数文件过大。")
        data=Part.loads(path.read_text(encoding="utf-8"))
        path=work/"part.step"
        step_call("part",path,data=json.loads(data.dumps()))
    elif kind==".3mf":
        import three_mf
        three_mf.convert(path,work/"model.stl")
        path=work/"model.stl"
    elif kind in (".sldasm",".sldprt"):
        import sw_mesh
        try:
            data=sw_mesh.load(path,work,include_hidden=False,retained=False)
        except (OSError,ValueError,ImportError,RuntimeError):
            raise ValueError("未读到可用于对照的保存网格，请先转换为 STEP。") from None
        path=work/"view.glb"
        # SolidWorks saved meshes use document coordinates. Do not substitute hidden items.
        info.update(internal=True,count=data["count"],expected=data["expected"],
                    gaps=data.get("gaps",0),type="保存网格")
    if path.suffix.lower() in SOLID:
        out=work/"form.stl"
        metrics=step_call("exchange",path,out)
        if not metrics.get("valid") or not out.is_file():
            raise ValueError("未能验证实体。")
        info.update(approx=False,size=metrics["size"],volume=metrics["volume"],
                    bodies=metrics["bodies"],type=info["type"]+" 实体")
        path=out
    if path.suffix.lower()==".glb" and not info.get("internal"):
        from project import check_glb
        check_glb(path)
    if path.stat().st_size>360*MB:
        raise ValueError("对照视图文件过大，请先单独导出所需区域。")
    return path,info


def prepare_sheet(path,page,target):
    from PIL import Image,ImageOps
    kind=path.suffix.lower()
    if kind==".slddrw":
        from sw_drawing_data import prepare_pair_sheet
        return prepare_pair_sheet(path,page,target)
    if kind in DRAWINGS:
        from drawing import preview
        info=preview(path,target,page)
        return {"type":info["type"],"page":page,"pages":info["pages"],"flat":True}
    if kind==".ffmark":
        import mark_data
        original,items=mark_data.load(path)
        mark_data.save(target,original,items)
    else:
        with Image.open(path) as source:
            if source.width*source.height>45_000_000:
                raise ValueError("图像过大，请缩小到 4500 万像素内。")
            im=ImageOps.exif_transpose(source).convert("RGBA")
            im.thumbnail((6400,6400),Image.Resampling.LANCZOS)
            white=Image.new("RGB",im.size,"white")
            white.paste(im,(0,0),im.getchannel("A"))
            white.save(target)
    return {"type":kind[1:].upper(),"page":1,"pages":1,"flat":True}


def brief(info):
    if info.get("flat"):
        return info["type"]+("    第 %s / %s 页"%(info["page"],info["pages"]) if info["pages"]>1 else "")
    text=info["type"]
    if info.get("internal"):
        text+=f"    {info['count']} / {info['expected']} 个实例"
        if info.get("gaps"):
            text+="  存在缺口"
    if "size" in info:
        text+=("    约 " if info["approx"] else "    ")+" × ".join(f"{v:.6g}" for v in info["size"])+" mm"
    if "bodies" in info:
        text+=f"    {info['bodies']} 个实体"
    return text


def delta(info):
    """B minus A, exact geometry only, no inferences from screenshots."""
    a,b=info
    if a.get("approx",True) or b.get("approx",True):
        return ""
    ds=[y-x for x,y in zip(a["size"],b["size"])]
    volume=b["volume"]-a["volume"]
    if not all(map(math.isfinite,ds+[volume])):
        raise ValueError("外形尺寸无效。")
    def sign(x):
        return f"{x:+.3f}".rstrip("0").rstrip(".") if abs(x)>=.0005 else "0"
    return "B − A    外形差 X / Y / Z  "+" / ".join(map(sign,ds))+" mm    体积差 "+sign(volume)+" mm³"


def pair_dimensions(items):
    """Only send exact, explicitly opted-in numbers and no file metadata."""
    if not delta(items):
        return None
    def values(info):
        return dict(外包尺寸毫米=info["size"],体积立方毫米=info["volume"],实体数=info["bodies"])
    return json.dumps(dict(A=values(items[0]),B=values(items[1])),ensure_ascii=False,
                      allow_nan=False,separators=(",",":"))


def explain_prompt(info,overlay,aligned,link,swapped=False):
    scope=("橙色为 A，蓝色为 B，这是视觉叠加，颜色不代表精确布尔差。" if overlay else "左图为 A，右图为 B。")
    if swapped and not overlay:
        scope="左图为 B，右图为 A。"
    if overlay and info[0].get("flat"):
        scope="两张图按长边对齐，B 在 A 上透明叠加，不能据此判断实际比例。"
    scope+=("两边按外形中心对齐。" if aligned else "两边使用原始坐标。") if not any(f.get("flat") for f in info) else ""
    if not link:
        scope+="两图可能处于不同视角或缩放。"
    return ("请比较两份设计的当前画面。"+scope+"只列出能够看到的变化，说明依据和待核对项。"
            "不要从像素推算精确尺寸。")
