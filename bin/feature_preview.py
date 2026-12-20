"""No published files. Compute the feature sequence with the native kernel, render an isolated PNG."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from part import Part

TOOL=Path(__file__).resolve().with_name("step-tool")


def execute(cmd,payload=None):
    result=subprocess.run(cmd,input=payload or "",capture_output=True,text=True,timeout=50)
    if result.returncode:
        raise ValueError(result.stderr.strip()[:180] or "生成预览失败。")
    return result.stdout


def prepare(source,folder,data):
    ops=data["operations"]
    if not isinstance(ops,list) or len(ops)>64:
        raise ValueError("特征数量超过上限。")
    # Work on a private copy, and use exactly the same stock and edit commands as the design path.
    base=folder/"blank.step"
    if data["stock"]:
        stock=Part.loads(json.dumps(data["stock"]))
        execute([TOOL,"part",base],stock.dumps())
    else:
        if source.stat().st_size>160*1024*1024 or not source.is_file():
            raise ValueError("无法读取用于预览的实体。")
        shutil.copyfile(source,base)
    features=[{k:v for k,v in op.items() if k!="suppressed"} for op in ops if not op.get("suppressed")]
    return base,features


def preview(source,folder):
    data=json.load(sys.stdin)
    base,features=prepare(source,folder,data)
    step=folder/"preview.step"
    if features:
        info=json.loads(execute([TOOL,"edit",base,step,folder/"preview.stl"],json.dumps(features)))["metrics"]
    else:
        step=base
        info=json.loads(execute([TOOL,"inspect",step]))["metrics"]
    if not info["valid"] or info["bodies"]!=1:
        raise ValueError("预览没有得到有效的单一实体。")
    direction,up={
        "iso":("-0.65,1,-.82","0,0,1"), "+Z":("0,0,-1","0,1,0"),"-Z":("0,0,1","0,1,0"),
        "+X":("-1,0,0","0,0,1"),"-X":("1,0,0","0,0,1"),"+Y":("0,-1,0","0,0,1"),"-Y":("0,1,0","0,0,1")
    }[data.get("direction","iso")]
    os.environ.update(LP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="1")
    execute(["f3d-clip","--rendering-backend=egl","--verbose=error","--grid=false","--axis=false",
        "--filename=false","--resolution=1100,700","--ambient-occlusion","--anti-aliasing=fxaa",
        "--light-intensity=1.6","--camera-view-up="+up,"--camera-direction="+direction,
        "--camera-zoom-factor=0.97","--background-color=#ebf2fa","--color=#5890d3",
        "--camera-orthographic=true","--output="+str(folder/"preview.png"),step])
    return dict(size=info["size"],volume=info["volume"],enabled=len(features))


if __name__=="__main__":
    try:
        print(json.dumps(preview(Path(sys.argv[1]),Path(sys.argv[2])),allow_nan=False))
    except ValueError as exc:
        sys.exit(str(exc))
    except (TypeError,KeyError,IndexError,subprocess.TimeoutExpired,OSError):
        sys.exit("无法完成预览。检查尺寸或简化操作后重试。")

