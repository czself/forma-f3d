"""从 SolidWorks 文件提取本机只读设计记录，不运行宏，不解析文件中的外部路径。"""

from collections import Counter
import json
import os
from pathlib import Path, PureWindowsPath
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from sw_sources import MAX_SOURCE, signature, sources

TABS={
    "features":("特征",("特征或草图", "类型", "编号", "保存的尺寸", "上级特征"),(230,130,65,260,175)),
    "properties":("属性",("名称","原文件中的值","范围"),(250,490,140)),
    "configs":("配置",("名称","状态","父配置","材料","直接部件","外形尺寸  mm"),(140,125,125,145,85,245)),
    "components":("装配树",("实例","原文件","配置","显示","引用","原点 XYZ  mm","代号"),(246,215,108,110,90,215,100)),
    "bom":("明细表",("零件文件","配置","用量","其中隐藏","引用"),(365,178,85,100,130)),
    "references":("引用文件",("文件名","配置","保存的名称","引用状态"),(290,165,275,143)),
}

FEATURE_NAMES = {
    "Sketch": "草图", "3DProfileFeature": "三维草图", "Extrusion": "拉伸",
    "Boss-Extrude": "拉伸凸台", "Cut-Extrude": "拉伸切除", "Mirror": "镜像",
    "Fillet": "圆角", "Chamfer": "倒角", "Draft": "拔模", "Revolve": "旋转",
    "HoleWzd": "孔向导", "Hole Wizard": "孔向导", "Shell": "抽壳",
    "Plane": "基准面", "Origin": "原点", "Axis": "基准轴", "Loft": "放样",
    "Sweep": "扫描", "Feature": "特征", "Component": "部件", "Mate": "配合",
    "MateGroup": "配合组", "Solid Bodies": "实体", "Surface Bodies": "曲面",
    "SOLIDWORKS Materials": "材料", "Equations": "方程式", "Annotations": "注解",
    "Notes": "注释", "Exploded Views": "爆炸视图", "Markups": "批注",
    "Imported": "导入体", "RefPlane": "基准面", "Reference": "引用",
    "Linear Pattern": "线性阵列", "Circular Pattern": "圆周阵列",
}
UNITS = {"inch":"英寸", "millimeter":"毫米", "meter":"米", "centimeter":"厘米",
         "degrees":"度", "radians":"弧度", "kilogram":"千克", "gram":"克"}
SKIP = {"SW-Author", "SW-Last Saved By", "lastModifiedBy", "creator", "SW-Folder Name",
        "SW-File Path", "SW-Last Saved By Name"}


def value(obj, limit=400):
    v = getattr(obj, "value", obj)
    if v is None:
        return ""
    clean = " ".join(str(v).replace("\0", "").splitlines())
    return clean if len(clean) <= limit else clean[:limit-1]+"…"


def attr(obj, name, limit=400):
    return value(getattr(obj, name, None), limit)


def field_name(r):
    return attr(r, "name") or attr(r, "source_type") or attr(r, "source_tag")


def feature_rows(records):
    """Group only explicit unambiguous child links. IDs do not imply a rebuild order."""
    records = list(records)
    counts = Counter(attr(r, "source_id") for r in records)
    names = {attr(r, "source_id"):field_name(r) for r in records if counts[attr(r,"source_id")] == 1}
    parents = {}
    for r in records:
        parent = attr(r, "source_id")
        if parent not in names:
            continue
        for child in r.dissectable_children:
            child = value(child)
            if child in names and child != parent:
                parents[child] = parent if child not in parents else None

    def order(r):
        key = attr(r, "source_id")
        return int(key) if key.isdecimal() and len(key)<16 else 10**17

    for r in sorted(records, key=order):
        code = attr(r, "source_id")
        name = field_name(r)
        kind = attr(r, "source_type") or attr(r, "source_tag")
        if kind == "Extrusion" and name.startswith(("Cut-Extrude", "切除-拉伸")):
            kind = "Cut-Extrude"
        dims = [f"{attr(d,'name',80)} = {attr(d,'raw_value',120)}" for d in r.dimensions[:30]]
        if len(r.dimensions) > 30:
            dims.append("…")
        yield [name, FEATURE_NAMES.get(kind,kind), code, "   ".join(dims)[:950],
               names.get(parents.get(code),""), parents.get(code) or ""]


def properties(doc, selected):
    yield ["文件类型", {"assembly":"装配体","part":"零件","drawing":"工程图"}.get(
        attr(doc,"document_kind"),attr(doc,"document_kind")),"文件"]
    if attr(doc,"internal_version"):
        yield ["内部版本号", attr(doc,"internal_version"),"文件"]
    for field, name in (("length","长度单位"),("angle","角度单位"),("mass","质量单位"),("volume","体积单位")):
        unit = attr(getattr(doc.units,field,None),"name")
        if unit:
            yield [name, UNITS.get(unit,unit),"文件"]
    records = sorted(doc.properties,key=lambda p:attr(p,"kind")!="custom")
    for p in records:
        k, v = attr(p,"name"), attr(p,"raw_value",900)
        cfg = attr(p, "configuration")
        if not k or not v or k in SKIP or (cfg and selected and cfg != selected):
            continue
        if ":\\" in v or v.startswith(("\\\\","/","file:")):
            v = PureWindowsPath(v).name or "路径已隐藏"
        kind = {"custom":"自定义","system":"系统","core":"文档"}.get(attr(p,"kind"),"属性")
        yield [k, v, cfg or kind]
    for c in doc.configurations:
        name = attr(c,"name")
        if selected and name != selected:
            continue
        mass = c.mass_properties
        if mass:
            for field, title in (("mass","质量"),("volume","体积"),("surface_area","表面积")):
                data = attr(mass, field)
                if data:
                    yield [title+"（保存原值）", data, name]
            center = getattr(mass,"center_of_gravity",None)
            if center:
                yield ["重心（保存原值）", "  ".join(map(value, center)), name]


def bounds_label(c):
    b = c.bounding_box
    if not b or attr(b, "length_unit") != "meter":
        return ""
    try:
        lengths = [(float(hi)-float(lo))*1000 for hi,lo in zip(b.max,b.min)]
        if len(lengths)==3 and all(0 <= x < 1e8 for x in lengths):
            return " × ".join(f"{x:.4f}".rstrip("0").rstrip(".") for x in lengths)
    except (TypeError,ValueError):
        pass
    return ""


def locate(files, name, virtual=False):
    if virtual:
        return "虚拟件"
    if not name:
        return "无文件名"
    key=name.casefold()
    if key not in files:
        return "未找到"
    return "同名冲突" if files[key] is None else "已找到"


def assembly_data(root, files, choice, report):
    from sw_mesh import placements, repeated_positions
    labels, details = {}, {}
    items,hidden,skipped = placements(root,labels=labels,configuration=choice,details=details)
    report.update(suppressed=skipped,hidden=len(hidden),total=len(items))
    groups = {}
    repeats = repeated_positions(items)
    overlapping = {path:i for i,group in enumerate(repeats,1) for path in group}
    if repeats:
        report["warnings"].append(f"原记录有 {len(repeats)} 组同件同位姿，可查找「同位」，均已保留。")
    for path,(matrix,filename,parents,config) in items.items():
        branch = " / ".join(labels[path[:i]] for i in range(1,len(path)+1))
        d = details[path]
        name = files[filename].name if files.get(filename) else filename
        state = locate(files,name,d["virtual"])
        flag = "隐藏" if path in hidden else "可见"
        if path in overlapping:
            flag += " · 同位 "+str(overlapping[path])
        if d["excluded"]:
            flag += " · 不计入明细"
        position = "   ".join(f"{x*1000:.4f}".rstrip("0").rstrip(".") or "0" for x in matrix[3,:3])
        report.add("components",[branch[:1200], name, config, flag, state, position,
                                 d["reference"][:160], [labels[path[:i]] for i in range(1,len(path)+1)]])
        if not d["excluded"]:
            group = groups.setdefault((name,config,state), [0,0])
            group[0] += 1
            group[1] += int(path in hidden)
    for (name,config,state),(total,hidden) in groups.items():
        report.add("bom",[name,config,total,hidden,state])
    report["included"] = sum(g[0] for g in groups.values())


class Report(dict):
    """Bound worker output and indicate omitted records rather than silently truncating a BOM."""
    def __init__(self):
        super().__init__(warnings=[],truncated=[],options=[],active="",selected="",total=0,
                         included=0,hidden=0,suppressed=0,assembly=False)
        self.remaining = 5*1024*1024
        for key in ("properties","features","configs","components","bom","references"):
            self[key] = []

    def add(self, key, row):
        if key in self["truncated"]:
            return False
        n = len(json.dumps(row,ensure_ascii=False).encode())+4
        if len(self[key]) >= 18000 or n > self.remaining:
            self["truncated"].append(key)
            return False
        self.remaining -= n
        self[key].append(row)
        return True


def inspect_doc(src, choice=None):
    from sw_mesh import library, read_tree, configuration_node, NS
    src = Path(src)
    suffix = src.suffix.lower()
    if (suffix not in (".sldasm",".sldprt",".slddrw") or src.is_symlink()
            or not src.is_file() or src.stat().st_size > MAX_SOURCE):
        raise ValueError("请打开本机的 SolidWorks 原文件。")
    files = sources(src)
    before = signature(src, files)
    report = Report()
    report.update(stamp=before,assembly=suffix==".sldasm")
    kit=library()
    try:
        doc = kit.parse_file(src).document
    except (ValueError,RuntimeError,TypeError,AttributeError,IndexError,KeyError):
        doc = None
    configs = {attr(c,"name"):c for c in doc.configurations} if doc else {}
    options = {}
    if report["assembly"]:
        try:
            root = read_tree(kit,src)
            active = configuration_node(root)
            report["active"] = active.get("swName","")
            for c in root.iter(NS+"swConfiguration"):
                name = c.get("swName","")
                if not name or len(name)>256 or len(options)>=512:
                    continue
                options[name] = (c.get("swConfigurationNeedsUpdate")!="YES" and name not in options)
            if choice is not None and not options.get(choice):
                raise ValueError("配置需要更新、重名或不存在，无法单独查看。")
            report["selected"] = choice or report["active"]
            assembly_data(root,files,choice,report)
        except (ValueError,RuntimeError,KeyError,TypeError,IndexError):
            if choice is not None:
                raise ValueError("所选配置缺少可核对的位置记录。") from None
            report["warnings"].append("未取得完整装配树。")
    if not report["selected"] and len(configs)==1:
        report["selected"]=next(iter(configs))
    if choice is not None and not report["assembly"]:
        if choice not in configs:
            raise ValueError("未找到该配置。")
        report["selected"]=choice
    report["options"] = list(options) if options else list(configs)[:512]
    for name in dict.fromkeys((*options,*configs)):
        c = configs.get(name)
        status = "保存时使用" if name and name==report["active"] else ""
        if name in options and not options[name]:
            status = "待更新或重名"
        if not report.add("configs",[name, status, attr(c,"parent_name"), attr(c,"material"),
                        len(c.components) if c else "",bounds_label(c) if c else ""]):
            break
    report["canView"] = bool(options.get(report["selected"]))
    if doc:
        for row in properties(doc, report["selected"]):
            if not report.add("properties",row):
                break
        for row in feature_rows(doc.feature_records):
            if not report.add("features",row):
                break
        seen = set()
        for r in doc.references:
            name=PureWindowsPath(attr(r,"stored_path",4000)).name
            key = (name.casefold(),attr(r,"configuration"))
            if not name or key in seen:
                continue
            seen.add(key)
            state=locate(files,name) if report["assembly"] else "保存的引用"
            if not report.add("references",[name, key[1], attr(r,"source_name"), state]):
                break
    if not doc and not report["components"]:
        raise ValueError("文件里没有可解析的设计记录，请使用几何检查或图纸预览。")
    if signature(src, sources(src))!=before:
        raise ValueError("读取期间文件已更新，请关闭后重新打开。")
    return report


if __name__=="__main__":
    import resource
    try:
        os.umask(0o077)
        hard=resource.getrlimit(resource.RLIMIT_AS)[1]
        cap=1800*1024*1024
        resource.setrlimit(resource.RLIMIT_AS,(min(cap,hard) if hard>=0 else cap, hard))
        print(json.dumps(inspect_doc(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else None),
                         ensure_ascii=False,allow_nan=False))
    except ImportError:
        sys.exit("缺少本机 SolidWorks 读取组件，请检查快速三维的安装。")
    except (ValueError, OSError, RuntimeError, MemoryError, AttributeError, TypeError, KeyError, IndexError):
        sys.exit("未能完整读取该文件的设计记录。仍可使用几何检查或图纸预览。")
