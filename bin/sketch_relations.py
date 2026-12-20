"""板件孔槽的线性几何关系。只联动明确约束的自由度。"""
from collections import defaultdict
from dataclasses import replace
import math


LABELS={
    "horizontal":"水平对齐","vertical":"竖直对齐","diameter":"等径 / 等宽","parallel":"槽轴平行",
    "distribute_x":"横向均布","distribute_y":"纵向均布","mirror_x":"左右对称","mirror_y":"上下对称",
    "center_x":"中心 X 为 0","center_y":"中心 Y 为 0","fixed":"固定中心",
    "dx":"横向孔距","dy":"纵向孔距","left":"距左边","right":"距右边","top":"距上边","bottom":"距下边",
    "size":"锁定孔径 / 槽宽",
}
SAME={"horizontal":"y","vertical":"x","diameter":"diameter","parallel":"angle"}
EDGES={"left":("x",-1),"right":("x",1),"bottom":("y",-1),"top":("y",1)}
VALUES=set(EDGES)|{"dx","dy","size"}
PAIR={"dx","dy","mirror_x","mirror_y"}
ONE=set(EDGES)|{"center_x","center_y","fixed","size"}
EPS=1e-8


def describe(c):
    kind=c["kind"]
    label=LABELS[kind]
    if kind in VALUES:
        label+=f"  {c['value']:g} mm"
    elif kind=="fixed":
        label+=f"  ({c['x']:g}, {c['y']:g})"
    return label


def suggested(part,kind,ids):
    if not ids:
        return 0
    first=part.holes[ids[0]]
    if kind=="size":
        return first.diameter
    if kind in EDGES:
        axis,sign=EDGES[kind]
        return (part.width if axis=="x" else part.height)/2-sign*getattr(first,axis)
    if kind in ("dx","dy") and len(ids)>=2:
        return getattr(part.holes[ids[1]],kind[1])-getattr(first,kind[1])
    return 0


def rule(part,kind,ids,value=None):
    ids=list(part._indices(ids))
    if kind not in LABELS:
        raise ValueError("不支持这条草图关系。")
    if kind in PAIR and len(ids)!=2:
        raise ValueError("请选择两个孔槽。首选作为基准，第二个为目标。")
    if kind in ONE and len(ids)!=1:
        raise ValueError("请选择一个孔或槽。")
    if kind in SAME and len(ids)<2:
        raise ValueError("请按住 Ctrl 选择至少两个孔或槽。")
    if kind.startswith("distribute"):
        if len(ids)<3:
            raise ValueError("均布需要至少三个孔或槽。")
        ids.sort(key=lambda i:getattr(part.holes[i],kind[-1]))
    c={"kind":kind,"ids":ids}
    if kind in VALUES:
        c["value"]=suggested(part,kind,ids) if value is None else value
    if kind=="fixed":
        h=part.holes[ids[0]]
        c.update(x=h.x,y=h.y)
    return c


def equations(part):
    """Yield field, coefficients, right side. Indices are internal, zero based."""
    if not isinstance(part.constraints,list) or len(part.constraints)>1024:
        raise ValueError("草图关系列表无效或超过 1024 条。")
    for c in part.constraints:
        if not isinstance(c,dict) or not isinstance(c.get("kind"),str) or type(c.get("ids")) is not list:
            raise ValueError("请检查草图约束的格式。")
        k=c["kind"]
        ids=part._indices(c["ids"])
        if k not in LABELS:
            raise ValueError("不支持这条草图关系。")
        shape=rule(part,k,ids,0)
        if set(shape)!=set(c):
            raise ValueError("草图约束的参数不完整。")
        for key in ("value","x","y"):
            if key in c and (type(c[key]) not in (float,int) or not -1.e8<=c[key]<=1.e8):
                raise ValueError("约束尺寸必须为有限数字。")
        a=ids[0]
        if k in SAME:
            if k=="parallel" and any(not part.holes[i].length for i in ids):
                raise ValueError("平行约束只适用于长圆槽。若要改为圆孔，请先删除平行关系。")
            for b in ids[1:]:
                yield SAME[k],{b:1,a:-1},0
        elif k.startswith("distribute"):
            for i,b in enumerate(ids[1:-1],1):
                t=i/(len(ids)-1)
                yield k[-1],{b:1,a:t-1,ids[-1]:-t},0
        elif k in ("center_x","center_y"):
            yield k[-1],{a:1},0
        elif k=="fixed":
            for field in "xy":
                yield field,{a:1},c[field]
        elif k in EDGES:
            if part.profile!="rectangle" or c["value"]<=0:
                raise ValueError("边距用于矩形板，填写孔槽中心到板边的正距离。")
            axis,sign=EDGES[k]
            span=part.width if axis=="x" else part.height
            yield axis,{a:1},sign*(span/2-c["value"])
        elif k=="size":
            yield "diameter",{a:1},c["value"]
        elif k.startswith("mirror"):
            for axis in "xy":
                yield axis,{ids[1]:1,a:1 if axis==k[-1] else -1},0
        else:
            yield k[1],{ids[1]:1,a:-1},c["value"]


def validate(part):
    for field,terms,target in equations(part):
        val=sum(getattr(part.holes[i],field)*weight for i,weight in terms.items())
        if not math.isclose(val,target,rel_tol=1.e-10,abs_tol=EPS):
            raise ValueError("孔槽数据与草图关系不一致，请检查约束尺寸。")


def solve_field(rows,values,edited,preferred):
    """Eliminate dependent variables. Changed dimensions drive, untouched dimensions stay if free."""
    basis={}
    def add(row,rhs,required):
        while row:
            p=next((i for i in row if i in basis),None)
            if p is None:
                p=max(row,key=lambda k:abs(row[k]))
            coeff=row.pop(p)
            if abs(coeff)<1.e-11:
                continue
            if p not in basis:
                basis[p]=({i:v/coeff for i,v in row.items()},rhs/coeff)
                return
            more,constant=basis[p]
            rhs-=coeff*constant
            for i,value in more.items():
                row[i]=row.get(i,0)-coeff*value
        if required and abs(rhs)>EPS:
            raise ValueError("尺寸与已有约束冲突。请在「草图约束」中修改或删除相关关系。")

    for terms,rhs in rows:
        add(dict(terms),rhs,True)
    for i in edited:
        add({i:1},values[i],True)
    for i in dict.fromkeys([*preferred,*values]):
        if i in values and len(basis)<len(values):
            add({i:1},values[i],False)
    out={}
    for i,(terms,rhs) in reversed(basis.items()):
        out[i]=round(rhs-sum(out[j]*a for j,a in terms.items()),10)
    return out


def solve(part,prior=None,prefer=()):
    if not part.constraints:
        return part
    groups=defaultdict(list)
    for field,terms,target in equations(part):
        groups[field].append((terms,target))
    holes=list(part.holes)
    for field,rows in groups.items():
        ends=[i for c in part.constraints if c["kind"]=="distribute_"+field
              for i in (c["ids"][0],c["ids"][-1])]
        indices=sorted({i for row,_ in rows for i in row})
        values={i:getattr(holes[i],field) for i in indices}
        if not all(type(v) in (int,float) and -1.e100<v<1.e100 for v in values.values()):
            raise ValueError("约束尺寸应为有限数字。")
        edited=[i for i in indices if prior and i<len(prior.holes) and
                abs(getattr(prior.holes[i],field)-values[i])>EPS]
        for i,v in solve_field(rows,values,edited,[*prefer,*ends]).items():
            if v!=values[i]:
                holes[i]=replace(holes[i],**{field:v})
    return replace(part,holes=holes)


def bind(part,kind,indices,value=None,update=None):
    c=rule(part,kind,indices,value)
    items=list(part.constraints)
    if update is not None:
        items[update]=c
    elif c in items:
        return part
    else:
        items.append(c)
    ids=c["ids"]
    result=solve(replace(part,constraints=items),prefer=(ids[0],ids[-1]))
    result.validate()
    return result


def delete_holes(part,indices):
    removed=set(part._indices(indices))
    renumber={i:j for j,i in enumerate(i for i in range(len(part.holes)) if i not in removed)}
    rules=[]
    for c in part.constraints:
        ids=[renumber[i] for i in c["ids"] if i not in removed]
        if len(ids)==len(c["ids"]) or (c["kind"] in SAME and len(ids)>1):
            rules.append(dict(c,ids=ids))
    return replace(part,holes=[part.holes[i] for i in renumber],constraints=rules)
