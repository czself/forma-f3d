"""实体属性。密度以 g/cm³ 输入，长度以 mm 计，结果采用 kg 和 kg·mm²。"""

import math


def density_value(value):
    try:
        number=float(value)
    except (ValueError,TypeError,OverflowError):
        number=0
    if isinstance(value,bool) or not math.isfinite(number) or not 0<number<=1000:
        raise ValueError("请输入大于 0 且不超过 1000 的密度，单位 g/cm³。")
    return number


def mass_properties(parts,density):
    """合成以各自重心为原点、与世界坐标同向的惯量矩阵。"""
    if not parts or len(parts)>2000 or set(parts)!=set(density):
        raise ValueError("请为每个参与计算的实体填写密度。")
    masses={}
    for key,body in parts.items():
        if not body["valid"] or body["volume"]<=0:
            raise ValueError("有实体未通过几何检查，无法计算质量。")
        masses[key]=body["volume"]*density_value(density[key])/1e6
    mass=math.fsum(masses.values())
    center=[math.fsum(masses[k]*p["center"][i] for k,p in parts.items())/mass for i in range(3)]
    inertia=[[0.]*3 for _ in range(3)]
    for k,p in parts.items():
        d=[a-b for a,b in zip(p["center"],center)]
        q=math.fsum(x*x for x in d)
        for i in range(3):
            for j in range(3):
                raw=p["inertiaMm5"][i][j]
                parallel=masses[k]*((q if i==j else 0.)-d[i]*d[j])
                inertia[i][j]+=raw*density_value(density[k])/1e6+parallel
    numbers=[mass,*center,*[v for row in inertia for v in row]]
    if not all(math.isfinite(x) for x in numbers):
        raise ValueError("几何超出计算范围。")
    return dict(massKg=mass,centerMm=center,inertiaKgMm2=inertia,bodyMassKg=masses,
                volumeMm3=math.fsum(p["volume"] for p in parts.values()),
                areaMm2=math.fsum(p["surface_area"] for p in parts.values()))


def full_bores(metrics):
    return [c for c in metrics.get("cylinders",[]) if c["kind"]=="bore" and 359.9<=c.get("arc",360)<=360.1]


def fmt(x):
    return f"{x:.8g}" if x else "0"


def coordinates(values):
    return "    ".join(fmt(x) for x in values)


def summary(report):
    matrix=report["inertiaKgMm2"]
    return "\n".join((
        f"合计 {len(report['bodyMassKg'])} 个实体    质量 {fmt(report['massKg'])} kg",
        "重心 X Y Z    "+coordinates(report["centerMm"])+" mm",
        f"体积合计 {fmt(report['volumeMm3'])} mm³    表面积合计 {fmt(report['areaMm2'])} mm²",
        "重心惯量矩阵，坐标轴与原模型同向，单位 kg·mm²",*(coordinates(row) for row in matrix),
        "密度由用户输入，各实体独立计重，重叠区域重复计入。"))

