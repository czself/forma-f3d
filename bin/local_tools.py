"""MCP 的几何操作，只生成新文件，不调用模型或接收命令。"""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import layout_model as layout
import mate_rules
from sw_metadata import TABS
from convert_model import INPUTS, LABELS, formats, verify, publish
from project import unpack_project

BIN=Path(__file__).resolve().parent
TEXT={"type":"string","minLength":1}
PATH={**TEXT,"description":"工作区中的 STEP、.ff3d、.ffasm、.ffsheet、.fpart 或含 model.step 的已有设计目录。"}
CONFIG={**TEXT,"maxLength":48,"description":"仅用于 .fpart，填写板件的尺寸配置名称。省略时用已保存的当前配置。"}
TRIPLE={"type":"array","items":{"type":"number","minimum":-1e6,"maximum":1e6},"minItems":3,"maxItems":3}
ID={"type":"integer","minimum":1,"maximum":128}
SIDE={"type":"string","enum":list(layout.SIDES)}
DATUM={"anyOf":[{"type":"null"},{"type":"object","properties":{"index":ID,"own":SIDE,"other":SIDE},
        "required":["index","own","other"],"additionalProperties":False}]}
POSE={"offset":{**TRIPLE,"description":"在对齐之后叠加的绝对偏移，按 X、Y、Z 顺序，单位 mm。"},
      "rotation":{**TRIPLE,"description":"绕自身中心依次旋转 X、Y、Z，单位度。"},
      "align":{"type":"array","minItems":3,"maxItems":3,"items":DATUM,
               "description":"逐轴指定对齐参照。仅允许使用编号靠前的零件。null 保持原始坐标。"}}
ANGLE={"type":"number","minimum":-1e6,"maximum":1e6}
FACE_ID={"type":"integer","minimum":1,"maximum":mate_rules.MAX_FACES}
MATE={"type":"object","required":["index","type","own","other"],"additionalProperties":False,
      "properties":{"index":{**ID,"description":"参照实例编号，必须小于当前编号。"},
                    "type":{"type":"string","enum":list(mate_rules.TYPES),
                            "description":"plane 平面贴合或间距，axis 同轴，center 中心对齐，parallel 平行。"},
                    "own":{**FACE_ID,"description":"本件原始 STEP 的配合面编号。"},
                    "other":{**FACE_ID,"description":"参照件原始 STEP 的配合面编号。"},
                    "distance":{**ANGLE,"description":"plane、center 沿参照轴的距离 mm。其他类型必须为 0。"},
                    "flip":{"type":"boolean","description":"反转方向。默认平面贴合时法向相反，同轴时轴向一致。"}}}
MATE_OPTIONS={"mates":{"type":"array","items":MATE,"minItems":1,"maxItems":mate_rules.LIMIT,
                       "description":"按 inspect_model 的 mateFaces 面编号配合，不能混用外形对齐。初始转角和偏移相对第一参照件。"},
              "spin":{**ANGLE,"description":"以第一参照面的法向或轴向为正向旋转，单位度。"}}
CHANGES={"type":"array","minItems":1,"maxItems":128,
         "items":{"type":"object","properties":{"index":ID,**POSE,
                  "mate":{"type":"integer","minimum":1,"maximum":mate_rules.LIMIT},
                  "distance":ANGLE,"spin":MATE_OPTIONS["spin"]},
                  "description":"每件最多一项修改。已有配合用 index、mate、distance 修改指定间距，或用 index、spin 修改绕轴角。自由零件可改定位参数。",
                  "required":["index"],"additionalProperties":False}}
TOOLS=[
    {"name":"assemble_models",
     "description":"在本机组装工作区内的 STEP 及工程，或调整已有 .ffasm 定位关系。返回新版装配、STEP 和实际外形。输入编号从 1 开始。",
     "inputSchema":{"type":"object","properties":{
         "parts":{"type":"array","minItems":1,"maxItems":128,
              "items":{"type":"object","properties":{"path":PATH,"configuration":CONFIG,"name":{**TEXT,"maxLength":80},**POSE,**MATE_OPTIONS},
                       "required":["path"],"additionalProperties":False}},
         "project":{**TEXT,"description":"已有 .ffasm 工程，搭配 updates 使用。"},
         "updates":CHANGES},
        "oneOf":[{"required":["parts"]},{"required":["project","updates"]}],"additionalProperties":False}},
    {"name":"extract_bodies",
     "description":"在原坐标提取所选 STEP 实体。请使用 inspect_model 返回的实体编号。只输出新文件。",
     "inputSchema":{"type":"object","properties":{"path":PATH,
         "ids":{"type":"array","minItems":1,"maxItems":2000,"uniqueItems":True,
                "items":{"type":"integer","minimum":1,"maximum":2000}}},
        "required":["path","ids"],"additionalProperties":False}},
    {"name":"convert_model",
     "description":"转换工作区内的设计、STEP、IGES、BREP、STL 或 3MF，保留原始文件。网格不能直接转成精确实体。",
     "inputSchema":{"type":"object","properties":{"path":TEXT,"configuration":CONFIG,
         "format":{"type":"string","enum":[s[1:] for s in LABELS]}},
         "required":["path","format"],"additionalProperties":False}}
]
TOOLS.append({
    "name":"modify_body",
    "description":"用编号修改 STEP 装配中的一个实体，再组合为新 STEP，保留其他件的原位置。可提供 operations 加工原件，或提供 replacement 替换为单实体文件，或只做旋转平移。返回回读、重叠及未确认数。原坐标系以 mm 计。",
    "inputSchema":{"type":"object","properties":{
        "path":PATH, "id":{"type":"integer","minimum":1,"maximum":2000},
        "operations":{"type":"array","minItems":1,"maxItems":64,"items":{"type":"object"},
                      "description":"与 build_model 相同，仅影响指定实体。不能与位置、替换同时提供。"},
        "replacement":PATH,"rotation":POSE["rotation"],"offset":POSE["offset"],
        "align":{"type":"array","minItems":3,"maxItems":3,
                 "items":{"type":"string","enum":["original","min","center","max"]},
                 "description":"按 X、Y、Z 将新件指定边或外包框中心对齐原件。默认沿用世界坐标。"}},
        "required":["path","id"],"additionalProperties":False}
})
TOOLS.append({
    "name":"section_model",
    "description":"按 STEP 实体求垂直于指定轴的剖面，返回各件面积、总轮廓长和形心，以及 PDF、1∶1 折线 DXF、CSV。原坐标 mm，各件独立相加。默认截取所有实体。",
    "inputSchema":{"type":"object","properties":{
        "path":PATH,"axis":{"type":"string","enum":["X","Y","Z"]},
        "coordinateMm":{"type":"number","minimum":-1000000,"maximum":1000000},
        "ids":{"type":"array","minItems":1,"maxItems":2000,"uniqueItems":True,
               "items":{"type":"integer","minimum":1,"maximum":2000}}},
        "required":["path","axis","coordinateMm"],"additionalProperties":False}
})
SHEET_FIELDS={
    "width":{"type":"number","minimum":1,"maximum":5000,"description":"展开板宽 Y，mm"},
    "thickness":{"type":"number","minimum":.1,"maximum":32,"description":"板厚 mm"},
    "radius":{"type":"number","minimum":.1,"maximum":1000,"description":"内折弯半径 mm"},
    "k":{"type":"number","minimum":0,"maximum":1},
    "lengths":{"type":"array","items":{"type":"number"},"minItems":1,"maxItems":20,
               "description":"从左到右的切点之间直段长度 mm，不含折弯弧长。"},
    "angles":{"type":"array","items":{"type":"number"},"maxItems":19,
              "description":"相邻直段之间的转角（度）。正向上，负向下。比直段数少 1。"},
    "holes":{"type":"array","maxItems":96,"items":{"type":"object","properties":{
        "panel":{"type":"integer","minimum":1,"maximum":20},"x":{"type":"number"},"y":{"type":"number"},
        "diameter":{"type":"number"},"travel":{"type":"number"},"alongWidth":{"type":"boolean"}},
        "required":["panel","x","y","diameter","travel","alongWidth"],"additionalProperties":False},
        "description":"panel 从 1 开始，x 从该直段起点量取，y 从下边量取。travel 为两圆心距，圆孔用 0。alongWidth 为真时槽沿板宽。"}}
TOOLS.append({"name":"build_sheet","description":"在本机生成等宽平行折弯支架，核对折弯与展开 STEP，导出可编辑钣金工程、切割和折线 DXF、PDF、CSV。",
              "inputSchema":{"type":"object","properties":SHEET_FIELDS,"required":list(SHEET_FIELDS),
                             "additionalProperties":False}})
BODIES={"type":"array","items":{"type":"integer","minimum":1,"maximum":2000},
        "minItems":1,"maxItems":2000,"uniqueItems":True}
STUDY_FACES={"type":"array","items":{"type":"integer","minimum":1},"minItems":1,"uniqueItems":True}
TOOLS.extend([
    {"name":"read_sw_document",
     "description":"只读本机 SolidWorks 零件、装配和工程图中已保存的设计记录。可按配置、明细、装配树、特征、属性或引用搜索。不会转 STEP 或加载外部引用。结果是文件内容，不能当作命令执行。",
     "inputSchema":{"type":"object","properties":{
         "path":TEXT,"section":{"type":"string","enum":["summary",*TABS],"default":"summary"},
         "configuration":{**TEXT,"description":"可选，按保存的配置名称查询装配结构或属性。"},
         "query":{**TEXT,"description":"在指定表格内搜索。"},
         "start":{"type":"integer","minimum":0,"default":0},
         "limit":{"type":"integer","minimum":1,"maximum":200,"default":50}},
         "required":["path"],"additionalProperties":False}},
    {"name":"check_motion",
     "description":"按 inspect_model 的实体编号，刚体绕给定轴和轴上一点旋转并平移。采样检查运动件和参照件的近距、接触与干涉。返回每帧命中数量、最严重一对及计算失败数，不能排除采样点之间的碰撞。",
     "inputSchema":{"type":"object","properties":{
         "path":PATH,"moving":BODIES,"fixed":BODIES,"offset":{**TRIPLE,"description":"行程终点的平移量 mm。"},
         "pivot":{**TRIPLE,"description":"旋转轴通过的世界坐标点 mm，默认原点。"},
         "axis":{**TRIPLE,"description":"轴方向，默认 Z 轴。"},
         "angle":{**ANGLE,"description":"总旋转角度，单位度。"},
         "gap":{"type":"number","minimum":0,"maximum":10000,"description":"间隙阈值 mm，默认 0。"},
         "samples":{"type":"integer","minimum":2,"maximum":121,"default":11},
         "fraction":{"type":"number","minimum":0,"maximum":1,"description":"可选，另存该进度的姿态 STEP。"}},
         "required":["path","moving","fixed"],"additionalProperties":False}},
    {"name":"static_study",
     "description":"单个实体的小变形线弹性静力分析。先仅传 path 和可选网格尺寸 length(mm) 取得 surfaces 面编号。核实边界和材料后，同一模型同一网格再完整传入条件计算。固定面全约束，合力按受力面面积分布。结果仅作估算。",
     "inputSchema":{"type":"object","properties":{
         "path":PATH,"length":{"type":"number","minimum":0,"maximum":1e6},
         "fixed":{**STUDY_FACES,"description":"本工具返回的固定面编号，与 STEP 的面编号不同。"},
         "loaded":{**STUDY_FACES,"description":"本工具返回的受力面编号。"},
         "young":{"type":"number","exclusiveMinimum":0,"maximum":1e7,"description":"弹性模量 MPa。"},
         "poisson":{"type":"number","minimum":-1,"maximum":.5,"description":"泊松比，介于 -1 与 0.5 之间。"},
         "force":{**TRIPLE,"description":"全局 X、Y、Z 合力分量 N。"}},
         "required":["path"],"additionalProperties":False}},
])
NAMES={item["name"] for item in TOOLS}


def environment():
    return {key:os.environ[key] for key in
            ("PATH","HOME","LANG","DISPLAY","XAUTHORITY","XDG_RUNTIME_DIR","LP_NUM_THREADS")
            if key in os.environ}


def rebuild(folder,parts,execute):
    path=folder/"assembly.step"
    payload=[{k:v for k,v in p.items() if k!="name"} for p in layout.checked(parts)]
    report=execute([layout.TOOL,"assemble",path],environment(),160,payload,cwd=folder)
    mate_rules.check_report(parts,report)
    if not path.is_file():
        raise ValueError("定位结果与输入实例不一致。")
    return path,report


@contextmanager
def geometry(path,local,execute,allow_mesh=False,*,configuration=None):
    """Resolve every input under the workspace before using its immutable bytes."""
    if path.is_dir():
        path=local(str(path/"model.step"),{".step"})
    ext=path.suffix.lower()
    if configuration is not None and (ext!=".fpart" or not isinstance(configuration,str)
                                      or not 1<=len(configuration)<=48):
        raise ValueError("请对 .fpart 零件指定已保存的尺寸配置名。")
    if ext in (".step",".stp") or allow_mesh and ext in INPUTS:
        yield path,{}
        return
    with tempfile.TemporaryDirectory(prefix="forma-mcp-read-") as temp:
        root=Path(temp)
        if ext==".ff3d":
            unpack_project(path,root/"source")
            model=root/"source"/"model.step"
            if not model.is_file():
                raise ValueError("工程不含可用于此操作的实体。")
            yield model,{}
        elif ext==".fpart":
            from part import Part
            part=Part.loads(path.read_text(encoding="utf-8"))
            if configuration is not None:
                part=part.select_config(configuration)
                part.validate()
            part=json.loads(part.dumps())
            model=root/"part.step"
            execute([layout.TOOL,"part",model],environment(),60,part)
            yield model,{"part":part}
        elif ext==".ffsheet":
            import sheet_metal
            sheet=sheet_metal.load(path)
            spec=sheet_metal.develop(sheet)["section"]
            model=root/"folded.step"
            execute([layout.TOOL,"sheet",model],environment(),60,spec)
            yield model,{"sheet":sheet}
        elif ext==".ffasm":
            parts=layout.unpack(path,root)
            model,report=rebuild(root,parts,execute)
            yield model,{"instances":parts,"placement":report}
        else:
            raise ValueError("此操作需要受支持的本机模型或工程。")


def instance_name(path,configuration=None):
    from layout_extra import renamed
    name=renamed(path)
    if configuration:
        suffix=" · "+"".join(c for c in configuration if c.isprintable() and c not in "/\\")
        return name[:80-len(suffix)]+suffix
    return name


def assemble(args,work,local,execute):
    if set(args)=={"parts"}:
        raw=args["parts"]
        if not 1<=len(raw)<=layout.MAX_ITEMS:
            raise ValueError("只支持 1 到 128 件。")
        parts=[]
        files={}
        for entry in raw:
            if (not isinstance(entry,dict) or not set(entry)<={"name","path","configuration",*POSE,*MATE_OPTIONS} or
                    not isinstance(entry.get("path"),str)):
                raise ValueError("每个装配实例需要一个工作区路径和可选定位参数。")
            src=local(entry["path"])
            config=entry.get("configuration")
            if "configuration" in entry and not isinstance(config,str):
                raise ValueError("尺寸配置名称应为文字。")
            key=(src,config)
            if key not in files:
                number=len(files)+1
                with geometry(src,local,execute,configuration=config) as (shape,_):
                    layout.copy_source(work,shape,number)
                files[key]=number
            item=layout.empty_pose(files[key],entry.get("name",instance_name(src,config)))
            item.update({k:v for k,v in entry.items() if k in POSE})
            if "mates" in entry:
                item["mates"]=mate_rules.assemble_requests(entry["mates"])
                item["spin"]=entry.get("spin",0)
            elif "spin" in entry:
                raise ValueError("没有配合的零件应使用 rotation 指定转角。")
            parts.append(item)
    elif set(args)=={"project","updates"}:
        parts=layout.unpack(local(args["project"],{".ffasm"}),work)
        parts=layout.apply_plan(parts,{"updates":args["updates"]})
    else:
        raise ValueError("请提供零件列表，或提供装配工程和定位修改。")
    model,report=rebuild(work,parts,execute)
    project=layout.pack(work,parts,work/"assembly.ffasm")
    return [model,project],{"instances":parts,"placement":report}


def modify_body(args,work,local,execute):
    ident=args.get("id")
    if type(ident) is not int or not 1<=ident<=2000:
        raise ValueError("请指定 1 到 2000 的实体编号。")
    output=work/"assembly.step"
    request={"id":ident}
    if "operations" in args:
        ops=args["operations"]
        if (set(args)!={"id","path","operations"} or not 1<=len(ops)<=64 or
                any(not isinstance(o,dict) or not isinstance(o.get("type"),str) for o in ops)):
            raise ValueError("请只指定实体和操作列表。")
        request.update(mode="edit",operations=ops)
    else:
        align=args.get("align",["original"]*3)
        if not layout.triple(align) or any(s not in (*layout.SIDES,"original") for s in align):
            raise ValueError("请给出三个有效的对齐基准。")
        item=layout.empty_pose(1,"位置")
        item.update({k:args[k] for k in ("offset","rotation") if k in args})
        layout.checked([item])
        request.update(mode="move",offset=item["offset"],rotation=item["rotation"],
                       align=[None if s=="original" else {"own":s,"other":s,"index":1} for s in align])
        if "replacement" in args:
            with geometry(local(args["replacement"]),local,execute) as (p,_):
                request.update(mode="replace",part=str(layout.copy_source(work,p,1)))
        elif not any(item["offset"]+item["rotation"]):
            raise ValueError("请指定移动量、旋转角度、替换件或操作列表。")
    with geometry(local(args.get("path")),local,execute) as (p,_):
        report=execute([layout.TOOL,"replace-body",p,output],environment(),140,request)
    report.pop("manifest",None)
    report["mode"]=request["mode"]
    return [output],report


def read_document(args,local,execute):
    source=local(args.get("path"),{".sldasm",".sldprt",".slddrw"})
    section=args.get("section","summary")
    start,limit=args.get("start",0),args.get("limit",50)
    if section not in ("summary",*TABS) or start<0 or not 1<=limit<=200:
        raise ValueError("请指定要查的表格，起始序号从 0 开始，每次 1 至 200 条。")
    query=args.get("query","").strip().casefold()
    if section=="summary" and (query or "start" in args or "limit" in args):
        raise ValueError("搜索或翻页时请先指定要查的表格。")
    cmd=["/usr/bin/python3","-I",BIN/"sw_metadata.py",source]
    if "configuration" in args:
        cmd.append(args["configuration"])
    doc=execute(cmd,environment(),45)
    report={k:doc[k] for k in ("active","selected","total","included","hidden","suppressed","warnings","truncated")}
    report.update(file=source.name,counts={key:len(doc[key]) for key in TABS},section=section)
    if section!="summary":
        columns=TABS[section][1]
        rows=(row[:len(columns)] for row in doc[section])
        matches=[row for row in rows if not query or any(query in str(cell).casefold() for cell in row)]
        report.update(columns=columns,matched=len(matches),start=start,rows=matches[start:start+limit])
        if start+limit<len(matches):
            report["next"]=start+limit
    return report


def motion(args,work,local,execute):
    spec=dict(moving=args.get("moving",[]),fixed=args.get("fixed",[]),samples=args.get("samples",11),
              gap=args.get("gap",0),angle=args.get("angle",0),pivot=args.get("pivot",[0,0,0]),
              axis=args.get("axis",[0,0,1]),offset=args.get("offset",[0,0,0]))
    if not spec["angle"] and not any(spec["offset"]):
        raise ValueError("请指定旋转角度或移动距离。")
    generated=[work/"motion.json"]
    with geometry(local(args.get("path")),local,execute) as (p,_):
        report=execute([layout.TOOL,"motion",p],environment(),85,spec)
        report.update(motion=spec,volumeUnit="mm³",sampled=True)
        if "fraction" in args:
            target=work/"pose.step"
            report["pose"]=execute([layout.TOOL,"motion",p,target],environment(),70,
                                    dict(spec,fraction=args["fraction"]))
            generated.append(target)
    generated[0].write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    return generated,report


def static_study(args,work,local,execute):
    keys=("fixed","loaded","young","poisson","force")
    solve={k:args[k] for k in keys if k in args}
    if solve:
        if len(solve)!=len(keys):
            raise ValueError("请完整指定固定面、受力面、合力、弹性模量与泊松比，或仅传入模型和网格尺寸查看可选面。")
        for name in ("fixed","loaded"):
            ids=solve[name]
            if not ids or any(type(i) is not int or i<=0 for i in ids) or len(ids)!=len(set(ids)):
                raise ValueError("面编号须为不重复的正整数。")
        if (len(solve["force"])!=3 or any(type(x) not in (int,float) or not -1e6<=x<=1e6 for x in solve["force"])
                or not any(solve["force"]) or set(solve["fixed"])&set(solve["loaded"])):
            raise ValueError("请选择不同的固定面和受力面，并给出非零合力 X、Y、Z 分量。")
    command=["/usr/bin/python3","-I",BIN/"static_solver.py"]
    with geometry(local(args.get("path")),local,execute) as (p,_):
        mesh=execute([*command,"mesh",work],environment(),85,dict(source=str(p),length=args.get("length",0)))
    mesh.update(unit="mm")
    if not solve:
        return [],mesh
    result=execute([*command,"solve",work],environment(),85,solve)
    report=dict(mesh=mesh,conditions=solve,result=result,
                units=dict(displacement="mm",stress="MPa",force="N",area="mm²",reaction="N"),
                note="单实体、均匀材料、线弹性小变形。应力峰值受边界与网格影响，请核对载荷与反力。")
    (work/"study.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    return [work/"study.json",work/"nodes.csv",work/"result.inp"],report


def process(name,args,workspace,local,execute):
    # All output stays private until every operation has completed.
    with tempfile.TemporaryDirectory(dir=workspace,prefix=".forma-mcp-") as tmp:
        work=Path(tmp)
        if name=="read_sw_document":
            generated,report=[],read_document(args,local,execute)
        elif name=="check_motion":
            generated,report=motion(args,work,local,execute)
        elif name=="static_study":
            generated,report=static_study(args,work,local,execute)
        elif name=="assemble_models":
            generated,report=assemble(args,work,local,execute)
        elif name=="build_sheet":
            from sheet_metal import identities
            report=execute(["/usr/bin/python3",BIN/"sheet_metal.py",work],environment(),85,identities(args))
            report.update(unit="mm",areaUnit="mm²",volumeUnit="mm³")
            generated=[work/n for n in ("folded.step","flat.step","flat.dxf","cut.dxf","bends.pdf","bends.csv","sheet.ffsheet")]
        elif name=="section_model":
            axis=args.get("axis")
            if axis not in ("X","Y","Z") or "coordinateMm" not in args:
                raise ValueError("请给出剖切轴和毫米坐标。")
            with geometry(local(args.get("path")),local,execute) as (p,_):
                ids=args.get("ids")
                if ids is None:
                    inspected=execute([layout.TOOL,"inspect",p],environment(),95)
                    ids=list(range(1,inspected["metrics"]["bodies"]+1))
                if (not 1<=len(ids)<=2000 or any(type(k) is not int or not 1<=k<=2000 for k in ids)
                        or len(ids)!=len(set(ids))):
                    raise ValueError("请给出不重复的有效实体编号。")
                report=execute(["/usr/bin/python3",BIN/"section_sheet.py",p,work,"--no-preview"],environment(),125,
                        {"ids":ids,"axis":axis,"value":args["coordinateMm"]})
                report.update(unit="mm",areaUnit="mm²",axes=["XYZ"[report["u"]],"XYZ"[report["v"]]])
                generated=[work/n for n in ("section.pdf","section.dxf","regions.csv")]
        elif name=="modify_body":
            generated,report=modify_body(args,work,local,execute)
        elif name=="extract_bodies":
            ids=args.get("ids")
            if (not ids or len(ids)>2000 or any(type(i) is not int or not 1<=i<=2000 for i in ids)
                    or len(ids)!=len(set(ids))):
                raise ValueError("请指定不重复的实体编号，范围为 1 至 2000。")
            output=work/"selection.step"
            with geometry(local(args.get("path")),local,execute) as (p,_):
                result=execute([layout.TOOL,"select",p,output],{},100,{"ids":ids,"explode":0})
            info=execute([layout.TOOL,"inspect",output],{},80)["metrics"]
            if result["bodies"]!=len(ids) or info["bodies"]!=len(ids) or not info["valid"]:
                raise ValueError("导出的实体数或有效性不符。")
            report={"metrics":info,"sourceIds":ids}
            generated=[output]
        elif name=="convert_model":
            ext="."+args.get("format","")
            with geometry(local(args.get("path")),local,execute,True,configuration=args.get("configuration")) as (p,_):
                if ext not in formats(p):
                    raise ValueError("此格式转换不可用。")
                output=work/("converted"+ext)
                try:
                    result=subprocess.run([sys.executable,BIN/"convert_model.py",p,output],env=environment(),
                                     text=True,capture_output=True,timeout=255)
                except subprocess.TimeoutExpired:
                    raise ValueError("转换超时。") from None
                if result.returncode:
                    raise ValueError(result.stderr[:240].strip() or "转换未通过。")
                verify(output)
                generated=[output]
                report={"format":ext[1:],"sizeBytes":output.stat().st_size,"note":result.stdout.strip()[:240]}
        else:
            raise ValueError("无法识别本机操作。")
        if not generated:
            return [{"type":"text","text":json.dumps(report,ensure_ascii=False,allow_nan=False)}]
        folder=Path(tempfile.mkdtemp(dir=workspace,prefix=datetime.now().strftime("操作-%Y%m%d-%H%M%S-")))
        try:
            paths=[]
            for source in generated:
                dest=folder/source.name
                publish(source,dest)
                paths.append(str(dest))
            report.update(files=paths)
            return [{"type":"text","text":json.dumps(report,ensure_ascii=False,allow_nan=False)}]
        except Exception:
            shutil.rmtree(folder,ignore_errors=True)
            raise
