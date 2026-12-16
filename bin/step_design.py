"""从本机的 STEP 实体尝试恢复基础零件，进行双向布尔差验证。"""

import json
import math
from pathlib import Path
import subprocess
import sys

from part import Hole, Part


TOOL = Path(__file__).with_name("step-tool")
TOL = 1e-4


def near(a, b):
    return abs(a-b) <= TOL


def infer_part(metrics):
    if metrics["bodies"] != 1 or not metrics["valid"]:
        raise ValueError("提取草图需要单个有效实体。")
    w, h, depth = metrics["size"]
    x0, y0, z0 = metrics["min"]
    cx, cy = x0+w/2, y0+h/2
    outside, bores, slots = [], {}, []
    for surface in metrics["cylinders"]:
        if surface["axis"] != "Z":
            raise ValueError("暂时只支持沿 Z 轴拉伸和开孔的板件。")
        if surface["kind"] == "boss":
            outside.append(surface)
            continue
        x, y, z = surface["center"]
        diameter, length, arc = surface["diameter"], surface["height"], surface["arc"]
        bottom, top = z-length/2-z0, z+length/2-z0
        pt = round(x-cx, 6), round(y-cy, 6)
        if near(arc, 360):
            bores.setdefault(pt, []).append((top, bottom, diameter))
        elif near(arc, 180):
            slots.append((pt, top, bottom, diameter))
        else:
            raise ValueError("存在暂不支持的曲面或孔槽。")
    profile = "rectangle"
    radius, edge = 0., 0.
    if outside:
        if len(outside) == 1 and near(outside[0]["arc"], 360) and near(outside[0]["diameter"], w):
            profile = "circle"
            h = w
        elif len(outside) == 4 and all(near(c["arc"], 90) for c in outside):
            radius = outside[0]["diameter"]/2
        else:
            raise ValueError("外轮廓包含多台阶或曲面，无法恢复为板件参数。")
        edge = round(depth-outside[0]["height"], 6)
        if near(edge, 0):
            edge = 0.
    elif "outerWall" in metrics:
        edge = round(depth-metrics["outerWall"], 6)
        if near(edge, 0):
            edge = 0.

    def cut_depth(top, bottom):
        if not near(top, depth):
            raise ValueError("仅支持从顶面向下的孔槽。")
        return 0. if near(bottom, 0) else round(depth-bottom, 6)

    holes = []
    for (x, y), group in sorted(bores.items()):
        group.sort(reverse=True)
        if len(group) == 1:
            top, bottom, diameter = group[0]
            holes.append(Hole(x,y,diameter,cut_depth(top,bottom)))
        elif len(group) == 2 and near(group[0][1], group[1][0]):
            top, shoulder, outer = group[0]
            _, bottom, diameter = group[1]
            holes.append(Hole(x,y,diameter,cut_depth(top,bottom),outer,round(top-shoulder, 6)))
        else:
            raise ValueError("存在不支持的多级孔。")
    while slots:
        a, top, bottom, diameter = slots.pop()
        candidates = [(math.dist(a, b), i) for i, (b,t,l,d) in enumerate(slots)
                      if near(d, diameter) and near(l, bottom) and near(t, top)]
        if not candidates:
            raise ValueError("无法确定长圆槽的另一端。")
        b = slots.pop(min(candidates)[1])[0]
        x, y = ((p+q)/2 for p, q in zip(a, b))
        angle = math.degrees(math.atan2(a[1]-b[1], a[0]-b[0])) % 180
        holes.append(Hole(x,y,diameter,cut_depth(top,bottom),length=round(math.dist(a,b)+diameter,6),
                          angle=round(angle,6)))
    candidate = Part(profile,w,h,depth,radius,edge,holes)
    candidate.validate()
    return candidate


def native(command, path, data=None):
    result = subprocess.run([TOOL, command, path], input=data, text=True, capture_output=True, timeout=45)
    if result.returncode:
        raise ValueError(result.stderr.strip()[:220] or "STEP 检查中断。")
    return json.loads(result.stdout)


def recover(path):
    metrics = native("inspect", path)["metrics"]
    part = infer_part(metrics)
    if not native("match", path, part.dumps()).get("match"):
        raise ValueError("提取的参数不能完整还原原件，已保留原 STEP。仍可点“AI 修改”添加特征。")
    return part


if __name__ == "__main__":
    try:
        print(recover(sys.argv[1]).dumps())
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
