#!/usr/bin/env python3
"""Forma + F3D 的本地 MCP 标准输入输出入口。每次构建使用单独的目录。"""

import base64
from datetime import datetime
import json
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from design_record import read_record
from project import unpack_project
import local_tools

BIN = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("FORMA_WORKSPACE", "~/FormaF3D")).expanduser().resolve()
LIMIT = 1024 * 1024
TEXT = {"type": "string", "minLength": 1}
BASE = {**TEXT, "description": "工作区内的 .ff3d 完整工程、.fpart、.forma、STEP 或 SLDPRT 文件，或上次返回的设计目录。"}
PICTURE = {**TEXT, "description": "工作区内的图片或 PDF、DXF、SVG 工程图。图纸仅发送指定页图像。"}
TOOLS = [
    {
        "name": "generate_model",
        "description": "通过已配置的 AI 生成或修改模型。向模型发送描述、所选图片和基础设计（STEP 仅发送几何摘要）。返回三维文件、工程图、检查结果和四视图。",
        "inputSchema": {"type": "object", "properties": {
            "prompt": TEXT, "base": BASE, "image": PICTURE,
            "images":{"type":"array","minItems":1,"maxItems":6,"description":"按顺序发送多角度照片或图纸页。不要与 image、page 同用。",
                "items":{"type":"object","properties":{"path":PICTURE,"page":{"type":"integer","minimum":1}},
                         "required":["path"],"additionalProperties":False}},
            "page":{"type":"integer","minimum":1,"description":"PDF 页码或 DXF 布局序号，从 1 开始。"},
            "targets":{"type":"array","minItems":1,"maxItems":100,
                       "items":{"type":"string","pattern":"^[A-Za-z][A-Za-z0-9_]{0,79}$"},
                       "description":"只允许修改这些 Forma 部件，使用 inspect_model 返回的 partNames 原名。"}},
                        "additionalProperties": False},
    }, {
        "name": "build_model",
        "description": "本机离线生成，不调用远程 AI。三种用法任选其一。提供完整 Forma-Pipe script（mm），"
                       "提供 part 对象（profile 为 rectangle 或 circle，width、height、depth、corner、edge 和 holes，"
                       "孔用 x、y、diameter、depth，0 贯穿），可在 part 上继续用 operations 加工，也可给出 STEP 的 base 和 operations 操作列表。"
                       "另支持端面外缘 fillet、chamfer、向内抽壳 shell。仅提供 type、face 和 radius、distance、thickness 中对应的一项，可加 plane。"
                       "支持 hole、slot、pocket、boss、pad。face 从 +Z、-Z、+X、-X、+Y、-Y 中选。"
                       "用 type、所在平面的两个坐标、depth 及 diameter 或 width、height，槽需 length、angle。"
                       "拉伸 extrude、放样 loft 用相对面内中心的 points 多边形和 depth，放样另加同点数的 top_points。"
                       "旋转 revolve 使用 points 的半径与轴向距离对，angle 为旋转度数。"
                       "扫描 sweep 用开放路径 points、diameter 和转弯半径 corner。以上四种的切除操作加 _cut 后缀。"
                       "锥形沉头孔 countersink 用 diameter、sink_diameter、sink_angle 和 depth，0 贯穿。",
        "inputSchema": {"type": "object", "properties": {
            "script": TEXT, "part": {"type": "object"}, "base": BASE,
            "operations": {"type": "array", "minItems": 1, "maxItems": 64, "items": {"type": "object"}}},
            "additionalProperties": False},
    }, {
        "name": "inspect_model",
        "description": "本机读取工作区中的完整工程、.ffasm、.ffsheet、.fpart、STEP、SLDPRT、SLDASM 或已生成目录，返回尺寸、孔径、体积和部件。也可给 pair 查询两个实体间的最小距离 (mm) 和干涉体积 (mm³)。批量检查可传 scanIds 和可选的间隙上限 clearanceMm。",
        "inputSchema": {"type": "object", "properties": {
            "path": TEXT, "configuration":local_tools.CONFIG, "mateFaces":{"type":"boolean",
                "description":"同时读取配合面。返回平面和圆柱面的编号、中心、方向、面积和孔径，供 assemble_models 的配合使用。"},
            "densityGcm3":{"type":"number","exclusiveMinimum":0,"maximum":1000,
                "description":"按统一密度 (g/cm³) 计算全部 STEP 实体的质量、重心和惯量。各实体独立相加，交叠部分重复计重。"},
            "scanIds":{"type":"array","minItems":2,"maxItems":2000,"items":{"type":"integer","minimum":1}},
            "clearanceMm":{"type":"number","minimum":0,"maximum":10000}, "pair":{"type":"array","minItems":2,"maxItems":2,
                "items":{"type":"integer","minimum":1},"description":"STEP 中两个不同的实体编号，如 [1,2]。编号按 STEP 实体顺序。"}},
            "required": ["path"],
                        "additionalProperties": False},
    },
]

COMPARE_PATH = {**TEXT, "description":"工作区内的 STEP 单件、.ff3d 工程或含有 model.step 的设计目录。"}
TOOLS.append({
    "name":"compare_models",
    "description":"本机比较旧版与新版 STEP 单实体，返回新增、切除、共有区域的外包范围和体积。保留原坐标，不自动对齐。每类最多 100 处明细。",
    "inputSchema":{"type":"object","properties":{"before":COMPARE_PATH,"after":COMPARE_PATH},
                   "required":["before","after"],"additionalProperties":False},
})

READ_BASE = {
    **TEXT,
    "description": ".ff3d 完整工程、STEP、SLDPRT、SLDASM、GLB、STL、PLY、3MF 文件或设计目录。三维实体只发送几何摘要，网格发送四视图。",
}
TOOLS.append({
    "name": "ask_drawing",
    "description": "只读问答。通过配置的 AI 用中文分析图片、图纸或模型，不生成或修改设计。请指定 base、image 或 images。",
    "inputSchema": {"type":"object", "properties":{
        **{key:TOOLS[0]["inputSchema"]["properties"][key] for key in ("prompt","image","images","page")},
        "base":READ_BASE}, "additionalProperties":False,
        "anyOf":[{"required":[k]} for k in ("base","image","images")]},
})


TOOLS.extend(local_tools.TOOLS)


def local(value, extensions=None):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请指定有效的文件路径。")
    path = (ROOT / value).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("只能读取 Forma 工作区内的文件。")
    if extensions is None and path.is_dir():
        return path
    if not path.is_file() or (extensions and path.suffix.lower() not in extensions):
        raise ValueError("找不到支持的输入文件。")
    if path.stat().st_size > (257 if path.suffix.lower() in (".ff3d",".ffasm") else 100)*1024*1024:
        raise ValueError("输入文件超过 100 MB。")
    return path


def record(folder):
    local(str(folder/"design.json"), {".json"})
    return read_record(folder)


def source(value, force_step=False):
    path = local(value)
    if path.is_dir():
        data = record(path)
        target = ("model.step" if force_step or data["mode"] == "step"
                  else "model.fpart" if "model.fpart" in data["outputs"] else "model.forma")
        path = path/target
    types = {".stp", ".step", ".sldprt"}
    return local(str(path), types if force_step else types | {".forma", ".fpart"})


def execute(command, env, timeout, payload=None, *, cwd=None):
    proc = subprocess.Popen(command, cwd=cwd or BIN.parent, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = proc.communicate(json.dumps(payload) if payload is not None else None, timeout=timeout)
    except BaseException as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise ValueError("建模超时，请简化要求。") from None
        raise
    if proc.returncode:
        raise ValueError(err.strip()[:500] or "建模失败。")
    return json.loads(out)


def question_source(value):
    path = local(value)
    if path.is_dir():
        data = record(path)
        path = path / ("model.step" if "model.step" in data["outputs"] else "model.glb")
    return local(str(path), {".step", ".stp", ".sldprt", ".sldasm", ".glb", ".stl", ".ply", ".3mf"})


def build(name, args):
    question = name == "ask_drawing"
    provider = question or name == "generate_model"
    action = "ask" if question else "generate"
    env = os.environ.copy()
    env.setdefault("FORMA_CC_PROVIDER", "0.15")
    command = ["node", BIN/"forma-f3d.mjs", action]
    if provider and env.get("FORMA_AI_SOURCE") != "openai":
        command = [sys.executable, BIN/"forma-f3d-cc-switch.py", action]
    if not question:
        ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="forma-mcp-") as temp:
        work = Path(temp)
        if provider:
            if question and not (args.get("base") or args.get("image") or args.get("images")):
                raise ValueError("请指定要分析的图片、图纸或三维文件。")
            if not question and not (args.get("prompt") or args.get("image") or args.get("images")):
                raise ValueError("请提供建模描述或图片。")
            if "prompt" in args:
                (work/"prompt.txt").write_text(args["prompt"])
                command.extend(["--prompt-file", work/"prompt.txt"])
            if "images" in args:
                refs = args["images"]
                if not 1<=len(refs)<=6 or "image" in args or "page" in args:
                    raise ValueError("请选择 1 到 6 张图片，使用 images 时不要同时使用 image 或 page。")
            elif "image" in args:
                refs = [{"path":args["image"],**({"page":args["page"]} if "page" in args else {})}]
            elif "page" in args:
                raise ValueError("请指定参考图纸。")
            else:
                refs = []
            for ref in refs:
                if not isinstance(ref,dict) or "path" not in ref or set(ref)-{"path","page"}:
                    raise ValueError("每张参考图须包含 path 和可选的 page。")
                sheets={".pdf",".svg",".dxf"}
                pic = local(ref["path"], {".jpg",".jpeg",".png",".webp",".gif",".bmp"}|sheets)
                command.extend(["--image",pic])
                if pic.suffix.lower() in sheets:
                    page=ref.get("page",1)
                    if type(page) is not int or not 1<=page<=999999:
                        raise ValueError("请指定从 1 开始的页码。")
                    command.extend(["--page",str(page)])
                elif "page" in ref:
                    raise ValueError("仅工程图可指定页码。")
            if "targets" in args:
                targets = args["targets"]
                if ("base" not in args or not 1 <= len(targets) <= 100
                        or not all(isinstance(v,str) and re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,79}",v) for v in targets)):
                    raise ValueError("请指定原设计和有效的部件名称。")
                command.extend(["--targets", ",".join(targets)])
            if "base" in args:
                base = local(args["base"])
                design = question_source(args["base"]) if question else source(args["base"])
                command.extend(["--base",design])
                if base.is_dir() and not question:
                    data=record(base)
                    if data.get("created"):
                        command.extend(["--parent",data["created"]])
                    if data["mode"]=="step" and "source.step" in data["outputs"]:
                        local(str(base/"source.step"),{".step"})
                        command.extend(["--history",local(str(base/"operations.json"), {".json"})])
        elif set(args) in ({"part"},{"part","operations"}):
            (work/"input.fpart").write_text(json.dumps(args["part"], allow_nan=False))
            command.extend(["--part", work/"input.fpart"])
            if "operations" in args:
                (work/"steps.json").write_text(json.dumps({"operations": args["operations"]}, allow_nan=False))
                command.extend(["--operations", work/"steps.json"])
        elif set(args) == {"script"}:
            (work/"input.forma").write_text(args["script"])
            command.extend(["--script", work/"input.forma"])
        elif set(args) == {"base", "operations"}:
            (work/"steps.json").write_text(json.dumps({"operations": args["operations"]}, allow_nan=False))
            command.extend(["--base", source(args["base"], True), "--operations", work/"steps.json"])
        else:
            raise ValueError("请提供 part、script 或一对 base 和 operations。")
        if question:
            answer = execute(command, env, 740)["answer"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("读图未返回有效回答。")
            return answer
        dest = ROOT / datetime.now().strftime("助手-%Y%m%d-%H%M%S-%f")
        command.extend(["--out-dir", dest])
        execute(command, env, 740)
        return dest


def inspect_project(args):
    from convert_model import publish
    project=local(args["path"],{".ffasm",".fpart",".ffsheet"})
    config=args.get("configuration")
    with local_tools.geometry(project,local,execute,configuration=config) as (step,extra):
        with tempfile.TemporaryDirectory(dir=ROOT,prefix=".forma-mcp-") as folder:
            path=Path(folder)/"project.step"
            publish(step,path)
            request=dict(args,path=str(path))
            request.pop("configuration",None)
            content=call("inspect_model",request)
            info=json.loads(content[0]["text"])
            if not ("pair" in args or "scanIds" in args):
                info.update(extra)
            info["project"]=str(project)
            content[0]["text"]=json.dumps(info,ensure_ascii=False)
            return content


def call(name, args):
    tool = next((t for t in TOOLS if name == t["name"]), None)
    if not tool or not isinstance(args, dict):
        raise ValueError("未知工具或输入无效。")
    props = tool["inputSchema"]["properties"]
    for k, v in args.items():
        if k in props and props[k]["type"]=="number":
            schema=props[k]
            if (type(v) not in (int,float) or not schema.get("minimum",0)<=v<=schema["maximum"]
                    or ("exclusiveMinimum" in schema and v<=schema["exclusiveMinimum"])):
                raise ValueError("数值参数超出允许范围。")
            continue
        if k not in props or type(v) is not {"array":list, "object":dict, "string":str, "integer":int, "boolean":bool}[props[k]["type"]]:
            raise ValueError("参数类型错误或字段不受支持。")
    if name in local_tools.NAMES:
        ROOT.mkdir(parents=True,exist_ok=True)
        return local_tools.process(name,args,ROOT,local,execute)
    if name=="inspect_model" and str(args.get("path","")).lower().endswith((".ffsheet",".fpart",".ffasm")):
        return inspect_project(args)
    if name=="inspect_model" and "configuration" in args:
        raise ValueError("只有 .fpart 零件可按尺寸配置生成实体。查看 SW 配置请用 read_sw_document。")
    # Allow a portable project anywhere a design folder is accepted. Its
    # extracted files live only for this call, never return a temporary path.
    for key in ("base","path","before","after"):
        if key not in args or Path(args[key]).suffix.lower()!=".ff3d":
            continue
        archive=local(args[key],{".ff3d"})
        with tempfile.TemporaryDirectory(prefix=".forma-mcp-",dir=ROOT) as tmp:
            design=Path(tmp)/"project"
            unpack_project(archive,design)
            content=call(name,{**args,key:str(design)})
            if name=="inspect_model" and "pair" not in args and "scanIds" not in args:
                info=json.loads(content[0]["text"])
                info.pop("folder",None)
                info["project"]=str(archive)
                content[0]["text"]=json.dumps(info,ensure_ascii=False)
            return content
    if name == "compare_models":
        paths=[source(args.get(key),True) for key in ("before","after")]
        if any(p.suffix.lower() not in {".step",".stp"} for p in paths):
            raise ValueError("比较时请指定 STEP 文件。")
        result=execute([BIN/"step-tool","compare",*paths],{},90)
        return [{"type":"text", "text":json.dumps(result,ensure_ascii=False)}]
    if name == "ask_drawing":
        return [{"type":"text", "text":build(name, args)}]
    if name == "inspect_model":
        path = local(args.get("path"))
        if path.name == "design.json" and path.is_file():
            path = path.parent
        if "clearanceMm" in args and "scanIds" not in args:
            raise ValueError("请用 scanIds 指定要批量检查的实体。")
        if "scanIds" in args and "pair" in args:
            raise ValueError("不能同时指定单对和批量检查。")
        if "densityGcm3" in args and ("scanIds" in args or "pair" in args):
            raise ValueError("请分开查询实体质量和间隙。")
        if path.is_file() or args.get("mateFaces") or "pair" in args or "scanIds" in args or "densityGcm3" in args:
            if path.is_dir():
                path = source(str(path),True)
            path = local(str(path), {".step", ".stp", ".sldprt", ".sldasm"})
            with tempfile.TemporaryDirectory(prefix="forma-mcp-read-") as temp:
                note = None
                if path.suffix.lower() in (".sldprt",".sldasm"):
                    note = execute(["/usr/bin/python3",BIN/"sw_import.py",path,temp,"solid"],
                                   {"PATH":os.environ["PATH"],"HOME":str(Path.home())},210)
                    path = Path(temp)/"model.step"
                if "scanIds" in args:
                    ids=args["scanIds"]
                    if not 2<=len(ids)<=2000 or any(type(i) is not int or not 1<=i<=2000 for i in ids) or len(set(ids))!=len(ids):
                        raise ValueError("请指定至少两个不重复的实体编号。")
                    info=execute([BIN/"step-tool","collisions",path],{},70,
                                 {"ids":ids,"limit":args.get("clearanceMm",0)})
                elif "pair" in args:
                    ids = args["pair"]
                    if len(ids)!=2 or any(type(i) is not int or not 1<=i<=2000 for i in ids) or ids[0]==ids[1]:
                        raise ValueError("请选择两个不同的实体编号。")
                    info = execute([BIN/"step-tool","distance",path], {}, 65, ids)
                    info.update(pair=ids,unit="mm",volumeUnit="mm³")
                else:
                    info = execute([BIN/"step-tool","inspect",path], {}, 65)
                    info["partNames"]=[f"实体 {i+1}" for i in range(info["metrics"]["bodies"])]
                if "densityGcm3" in args:
                    from physical import mass_properties
                    density=args["densityGcm3"]
                    info["physical"]=mass_properties(info["parts"],dict.fromkeys(info["parts"],density))
                    info["physical"].update(densityGcm3=density,assumption="所有实体同一密度，相交区域重复计重")
                if args.get("mateFaces"):
                    faces = execute([BIN/"step-tool","mate-faces",path],local_tools.environment(),65)
                    info["mateFaces"] = faces["faces"]
                if note:
                    info["conversion"]=note
                return [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]
    else:
        path = build(name, args)
    data = record(path)
    outputs = [n for n in ("model.step","model.glb","model.fpart","model.forma","blueprint.svg",
                           "forma.png","f3d.png","operations.json","model.stl","source.step","dimensions.pdf",
                           "outline.dxf") if n in data["outputs"] and (path/n).is_file() and (path/n).resolve().is_relative_to(ROOT)]
    info = {"folder": str(path), "files": outputs, "mode": data["mode"], "metrics": data["metrics"],
            "partNames":list(data["parts"]), "targets":data.get("targets",[])}
    if "operations.json" in outputs:
        history = local(str(path/"operations.json"),{".json"})
        if history.stat().st_size<=256*1024:
            data = json.loads(history.read_text())
            info["operations"] = data["operations"]
            if "stock" in data:
                info["stock"] = data["stock"]
    content = [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]
    preview = local(str(path/"forma.png"), {".png"})
    if preview.stat().st_size <= 3*LIMIT:
        encoded = preview.read_bytes()
        if encoded.startswith(b"\x89PNG\r\n\x1a\n"):
            content.append({"type": "image", "mimeType": "image/png", "data": base64.b64encode(encoded).decode()})
    return content


def handle(request):
    if not isinstance(request, dict) or "id" not in request:
        return None
    response = {"jsonrpc": "2.0", "id": request["id"]}
    method = request.get("method")
    params = request.get("params") or {}
    if not isinstance(params, dict):
        response["error"] = {"code": -32602, "message": "参数格式有误"}
    elif method == "initialize":
        versions = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        protocol = params.get("protocolVersion")
        response["result"] = {"protocolVersion": protocol if protocol in versions else versions[0],
                              "capabilities": {"tools": {}}, "serverInfo": {"name":"forma-f3d","version":"0.6.0"}}
    elif method == "ping":
        response["result"] = {}
    elif method == "tools/list":
        response["result"] = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            response["result"] = {"content": call(params.get("name"), params.get("arguments", {})), "isError": False}
        except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError) as exc:
            response["result"] = {"content": [{"type":"text","text":str(exc)[:500]}], "isError": True}
    else:
        response["error"] = {"code": -32601, "message": "未知方法"}
    return response


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            if len(line)>LIMIT:
                raise ValueError
            response = handle(json.loads(line))
        except (ValueError, RecursionError):
            response = {"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":"无法解析请求"}}
        if response:
            print(json.dumps(response, ensure_ascii=False), flush=True)
