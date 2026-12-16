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
from convert_model import INPUTS, LABELS, formats, verify, publish
from project import unpack_project

BIN=Path(__file__).resolve().parent
TEXT={"type":"string","minLength":1}
PATH={**TEXT,"description":"工作区中的 STEP、.ff3d、.ffasm 或含 model.step 的已有设计目录。"}
TRIPLE={"type":"array","items":{"type":"number","minimum":-1e6,"maximum":1e6},"minItems":3,"maxItems":3}
ID={"type":"integer","minimum":1,"maximum":128}
SIDE={"type":"string","enum":list(layout.SIDES)}
DATUM={"anyOf":[{"type":"null"},{"type":"object","properties":{"index":ID,"own":SIDE,"other":SIDE},
        "required":["index","own","other"],"additionalProperties":False}]}
POSE={"offset":{**TRIPLE,"description":"在对齐之后叠加的绝对偏移，按 X、Y、Z 顺序，单位 mm。"},
      "rotation":{**TRIPLE,"description":"绕自身中心依次旋转 X、Y、Z，单位度。"},
      "align":{"type":"array","minItems":3,"maxItems":3,"items":DATUM,
               "description":"逐轴指定对齐参照。仅允许使用编号靠前的零件。null 保持原始坐标。"}}
CHANGES={"type":"array","minItems":1,"maxItems":128,
         "items":{"type":"object","properties":{"index":ID,**POSE},
                  "required":["index"],"additionalProperties":False}}
TOOLS=[
    {"name":"assemble_models",
     "description":"在本机组装工作区内的 STEP 及工程，或调整已有 .ffasm 定位关系。返回新版装配、STEP 和实际外形。输入编号从 1 开始。",
     "inputSchema":{"type":"object","properties":{
         "parts":{"type":"array","minItems":1,"maxItems":128,
              "items":{"type":"object","properties":{"path":PATH,"name":{**TEXT,"maxLength":80},**POSE},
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
     "inputSchema":{"type":"object","properties":{"path":TEXT,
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
NAMES={item["name"] for item in TOOLS}


def environment():
    return {key:os.environ[key] for key in
            ("PATH","HOME","LANG","DISPLAY","XAUTHORITY","XDG_RUNTIME_DIR","LP_NUM_THREADS")
            if key in os.environ}


def rebuild(folder,parts,execute):
    path=folder/"assembly.step"
    payload=[{k:v for k,v in p.items() if k!="name"} for p in layout.checked(parts)]
    report=execute([layout.TOOL,"assemble",path],environment(),160,payload,cwd=folder)
    if len(report["components"])!=len(parts) or not path.is_file():
        raise ValueError("定位结果与输入实例不一致。")
    return path,report


@contextmanager
def geometry(path,local,execute,allow_mesh=False):
    """Resolve every input under the workspace before using its immutable bytes."""
    if path.is_dir():
        path=local(str(path/"model.step"),{".step"})
    ext=path.suffix.lower()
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
        elif ext==".ffasm":
            parts=layout.unpack(path,root)
            model,report=rebuild(root,parts,execute)
            yield model,{"instances":parts,"placement":report}
        else:
            raise ValueError("此操作需要受支持的本机模型或工程。")


def assemble(args,work,local,execute):
    if set(args)=={"parts"}:
        raw=args["parts"]
        if not 1<=len(raw)<=layout.MAX_ITEMS:
            raise ValueError("只支持 1 到 128 件。")
        parts=[]
        files={}
        for entry in raw:
            if (not isinstance(entry,dict) or not set(entry)<={"name","path",*POSE} or
                    not isinstance(entry.get("path"),str)):
                raise ValueError("每个装配实例需要一个工作区路径和可选定位参数。")
            src=local(entry["path"])
            if src not in files:
                number=len(files)+1
                with geometry(src,local,execute) as (shape,_):
                    layout.copy_source(work,shape,number)
                files[src]=number
            item=layout.empty_pose(files[src],entry.get("name",src.stem[:80]))
            item.update({k:v for k,v in entry.items() if k in POSE})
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


def process(name,args,workspace,local,execute):
    # All output stays private until every operation has completed.
    with tempfile.TemporaryDirectory(dir=workspace,prefix=".forma-mcp-") as tmp:
        work=Path(tmp)
        if name=="assemble_models":
            generated,report=assemble(args,work,local,execute)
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
            with geometry(local(args.get("path")),local,execute,True) as (p,_):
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
