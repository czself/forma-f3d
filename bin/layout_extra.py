"""装配副本的位置计算、原件替换和明细。计算不改动已核验的装配或历史版本。"""
from __future__ import annotations

import copy
import math
from pathlib import Path

import layout_model as model
import mate_rules


def _scalar(value):
    if type(value) not in (int,float) or not -1e6<=value<=1e6:
        raise ValueError("请输入有限数值，范围为 ±1000000。")
    return value


def _vector(values):
    if not isinstance(values,(tuple,list)) or len(values)!=3:
        raise ValueError("需要 X、Y、Z 三个坐标。")
    return [_scalar(x) for x in values]


def _part(parts,selected):
    model.checked(parts)
    if type(selected) is not int or not 0<=selected<len(parts):
        raise ValueError("请先选中一个实例。")
    return parts[selected]


def next_asset(folder):
    for i in range(1,model.MAX_ITEMS+1):
        if not model.asset_path(folder,i).exists():
            return i
    raise ValueError("原件和撤销历史已占满 128 个原件位置，请先保存工程后重新打开。")


def renamed(path):
    name="".join(c for c in Path(path).stem if c.isprintable() and c not in "/\\").strip()
    return (name or "零件")[:80] if name not in (".","..") else "零件"


def replace_asset(parts,selected,asset,all_same=False,label=None):
    old=_part(parts,selected)["asset"]
    model.asset_path(".",asset)
    changed={i+1 for i,p in enumerate(parts) if i==selected or (all_same and p["asset"]==old)}
    mate_rules.protect_replacement(parts,changed)
    proposed=copy.deepcopy(parts)
    for index,p in enumerate(proposed):
        if index==selected or (all_same and p["asset"]==old):
            p["asset"]=asset
            if label is not None:
                p["name"]=label
    return model.checked(proposed)


def _matrix(axis,degrees):
    """Right-handed rotation about a world axis."""
    t=math.radians(math.remainder(degrees,360.))
    c,s=math.cos(t),math.sin(t)
    a,b=(axis+1)%3,(axis+2)%3
    result=[[0.]*3 for _ in range(3)]
    result[axis][axis]=1.
    result[a][a]=result[b][b]=c
    result[b][a]=s
    result[a][b]=-s
    return result


def _product(a,b):
    return [[sum(x*y for x,y in zip(row,col)) for col in zip(*b)] for row in a]


def rotation_matrix(angles):
    x,y,z=_vector(angles)
    return _product(_matrix(2,z),_product(_matrix(1,y),_matrix(0,x)))


def _spin(rotation,q):
    # OCCT applies intrinsic source-centre rotations in world X, then Y, then Z.
    # Factor Q * Rz * Ry * Rx back into the same order, even at Y = ±90°.
    m=_product(q,rotation)
    planar=math.hypot(m[0][0],m[1][0])
    y=math.atan2(-m[2][0],planar)
    if planar<1.e-12:
        x=0.
        z=math.atan2(-m[0][1],m[1][1])
    else:
        x=math.atan2(m[2][1],m[2][2])
        z=math.atan2(m[1][0],m[0][0])
    return [round(math.degrees(t),10) for t in (x,y,z)]


def center(component):
    return [(lo+hi)/2 for lo,hi in zip(component["min"],component["max"])]


def effective_angles(source, placed):
    if "mates" not in source:
        return list(source["rotation"])
    return _spin(placed["matrix"], _matrix(2, 0))


def detached(parts, report, selected):
    """解除后保留本次求解得到的世界坐标位置。"""
    source = _part(parts, selected)
    item = model.empty_pose(source["asset"], source["name"])
    info = report["components"][selected]
    item["rotation"] = effective_angles(source, info)
    item["offset"] = list(info["shift"])
    proposed = copy.deepcopy(parts)
    proposed[selected] = item
    return model.checked(proposed)


def with_mates(parts, report, selected, rules, spin=0):
    """Seed free coordinates in the first reference's frame, preserving the current pose."""
    source = _part(parts, selected)
    if not rules:
        return detached(parts, report, selected)
    proposed = copy.deepcopy(parts)
    target = proposed[selected]
    target.update(mates=copy.deepcopy(rules), spin=spin, align=[None, None, None])
    model.checked(proposed)
    first = rules[0]["index"]
    def datums(entries):
        return [(m["index"], m["type"], m["own"], m["other"], m["flip"]) for m in entries]
    if "mates" in source and datums(source["mates"]) == datums(rules):
        return proposed
    reference = report["components"][first-1]
    placed = report["components"][selected]
    if "origin" not in reference or "matrix" not in placed:
        raise ValueError("几何工具未返回原件坐标，请先更新应用。")
    pivot = placed["origin"]
    inv = list(zip(*reference["matrix"]))
    if source.get("spin") and "unspun" not in placed:
        raise ValueError("几何工具未返回原始角度，请先更新应用。")
    target["rotation"] = _spin(placed.get("unspun", placed["matrix"]), inv)
    delta = [a+b-c-d for a,b,c,d in zip(pivot,placed["shift"],reference["origin"],reference["shift"])]
    target["offset"] = [round(c + sum(u*v for u,v in zip(row,delta)) - p,9)
                        for c,row,p in zip(reference["origin"],inv,pivot)]
    return model.checked(proposed)


def pattern(parts,report,selected,count,*,step=None,axis=2,origin=(0,0,0),arc=360.,
            follow=False,source_center=None):
    """Create independent positions, sharing exactly the same original STEP asset.

    The native tool rotates around the source's unplaced box centre P. If a
    circular instance rotates with its orbit Q about O, its translation becomes
    O + Q * (P + shift - O) - P, including prior mates folded into shift.
    """
    source=_part(parts,selected)
    if type(count) is not int or count<2 or count-1+len(parts)>model.MAX_ITEMS:
        raise ValueError(f"总数含原实例，需为 2 至 {model.MAX_ITEMS+1-len(parts)} 的整数。")
    placed=report["components"][selected]
    if report["bodies"]+placed["bodies"]*(count-1)>2000:
        raise ValueError("阵列后的实体总数不能超过 2000。")
    shift=placed["shift"]
    angles0=effective_angles(source,placed)
    if step is None:
        if type(axis) is not int or axis not in (0,1,2) or not 0<abs(_scalar(arc))<=360.:
            raise ValueError("请选择旋转轴，覆盖角应在 ±360° 内且不为零。")
        origin=_vector(origin)
        matrix=rotation_matrix(angles0)
        pivot=([p+t for p,t in zip(_vector(source_center),shift)] if follow else center(placed))
        radial=[p-o for p,o in zip(pivot,origin)]
        radial[axis]=0.
        sweep=arc/(count if abs(arc)==360. else count-1)
        if math.hypot(*radial)<1.e-6:
            raise ValueError("选件中心位于旋转轴上，请调整圆心或换轴。")
        angles=[i*sweep for i in range(count)]
        if 2*math.hypot(*radial)*math.sin(math.radians(min(abs(sweep),360.-abs(angles[-1])))/2)<1.e-6:
            raise ValueError("副本中心太近，请调整圆心、覆盖角或数量。")
    else:
        step=_vector(step)
        if math.hypot(*step)<1.e-6:
            raise ValueError("请至少给一个方向设置非零步距。")
    proposed=copy.deepcopy(parts)
    for i in range(1,count):
        postfix=f" · {i+1}"
        item=model.empty_pose(source["asset"],source["name"][:80-len(postfix)]+postfix)
        item["rotation"]=list(angles0)
        if step is not None:
            delta=[i*d for d in step]
        else:
            q=_matrix(axis,angles[i])
            delta=[sum(c*v for c,v in zip(row,radial))-d for row,d in zip(q,radial)]
            if follow:
                item["rotation"]=_spin(matrix,q)
        item["offset"]=[round(t+d,9) for t,d in zip(shift,delta)]
        proposed.append(item)
    return model.checked(proposed)


def inventory(parts,report):
    """One line per embedded source number, preserving the order of first use."""
    model.checked(parts)
    if len(parts)!=len(report["components"]):
        raise ValueError("实例数量不符，请重新检查装配。")
    groups={}
    for index,(part,item) in enumerate(zip(parts,report["components"])):
        asset=part["asset"]
        row=groups.setdefault(asset,{"asset":asset,"name":part["name"],"ids":[],
                                     "per":item["bodies"],"names":[]})
        if row["per"]!=item["bodies"]:
            raise ValueError("同一原件的实体数量不一致，请重新打开装配。")
        row["ids"].append(index+1)
        row["names"].append(part["name"])
    return list(groups.values())


def bill_rows(groups):
    yield ["原件编号","代表名称","数量","每件实体数","实体总数","实例编号","实例名称"]
    for group in groups:
        n=len(group["ids"])
        yield [group["asset"],group["name"],n,group["per"],group["per"]*n,
               "、".join(map(str,group["ids"])),"、".join(group["names"])]
