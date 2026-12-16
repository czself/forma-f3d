"""本机格式转换。子进程只生成临时文件，主进程确认结果后独占发布。"""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

BIN=Path(__file__).resolve().parent
SOLIDS={".stp",".step",".igs",".iges",".brep"}
MESHES={".stl",".3mf"}
INPUTS=SOLIDS|MESHES
ALIASES={".stp":".step",".igs":".iges"}
LABELS={".step":"STEP 实体", ".iges":"IGES 实体", ".brep":"BREP 几何",
        ".stl":"STL 网格", ".3mf":"3MF 打印网格", ".glb":"GLB 三维预览",
        ".obj":"OBJ 网格", ".png":"PNG 四视图", ".svg":"SVG 线稿"}
MAX_BYTES=180*1024*1024


def suffix(path):
    ext=Path(path).suffix.lower()
    return ALIASES.get(ext,ext)


def formats(source):
    kind=suffix(source)
    if kind not in INPUTS:
        return []
    return [k for k in LABELS if k!=kind and (kind in SOLIDS or k not in SOLIDS)]


def publish(staged,target):
    if Path(target).name.startswith("~$"):
        raise ValueError("请使用正常文件名。")
    if staged.is_symlink() or not staged.is_file() or staged.stat().st_size<20:
        raise ValueError("没有生成有效的转换文件。")
    staged.chmod(0o600)
    try:
        os.link(staged,target,follow_symlinks=False)
    except FileExistsError:
        raise ValueError("文件已存在，请换个名字。") from None
    except OSError:
        # Some removable media do not support hardlinks. Use the same exclusive copy path.
        from file_actions import copy_original
        copy_original(staged,target)


def run(command):
    result=subprocess.run(command,stdin=subprocess.DEVNULL,capture_output=True,timeout=105)
    if result.returncode:
        note=result.stderr.decode(errors="replace").strip().splitlines()
        if command[0] in (BIN/"step-tool","/usr/bin/python3") and note and len(note[-1])<240 and not note[-1].isascii():
            raise ValueError(note[-1])
        raise ValueError("无法转换，请核对文件格式、网格或实体是否有效。")
    return result.stdout


def verify(path):
    fmt=suffix(path)
    size=path.stat().st_size
    if size<20 or size>512*1024*1024:
        raise ValueError("转换文件为空或超出大小上限。")
    with path.open("rb") as handle:
        header=handle.read(2048)
    if fmt==".stl":
        if not header.strip() and size==len(header):
            raise ValueError("未生成 STL 网格。")
        if len(header)<84 or 84+50*struct.unpack_from("<I",header,80)[0]!=size or size==84:
            raise ValueError("STL 三角面数量与文件长度不一致。")
    if fmt==".3mf" and not zipfile.is_zipfile(path):
        raise ValueError("3MF 数据不完整。")
    if fmt==".glb" and header[:12]!=struct.pack("<4sII",b"glTF",2,size):
        raise ValueError("GLB 数据不完整。")
    if (fmt==".png" and not header.startswith(b"\x89PNG\r\n\x1a\n") or
            fmt==".svg" and b"<svg" not in header or fmt==".obj" and b"\nv " not in b"\n"+header):
        raise ValueError("导出数据与所选格式不符。")


def convert(source,out):
    if suffix(out) not in formats(source):
        raise ValueError("所选的输入和输出格式不匹配。")
    if out.exists() or out.is_symlink():
        raise ValueError("目标已存在。")
    if not source.is_file() or source.is_symlink() or source.name.startswith("~$"):
        raise ValueError("请选择有效的本地模型文件。")
    before=source.stat()
    if before.st_size>MAX_BYTES:
        raise ValueError("单个转换文件上限为 180 MB。")
    mesh=out if suffix(out)==".stl" else out.parent/"mesh.stl"
    if suffix(out) not in SOLIDS and suffix(source)!=".stl" and (mesh.exists() or mesh.is_symlink()):
        raise ValueError("临时网格路径已存在。")
    kind=suffix(source)
    result="仅转换几何，网格按毫米解释"
    if kind in SOLIDS:
        dest=out if suffix(out) in SOLIDS else mesh
        report=json.loads(run([BIN/"step-tool","exchange",source,dest]))
        if suffix(out) in SOLIDS:
            result=f"回读通过，{report['bodies']} 个实体，已核对体积及边界"
        else:
            result="实体已三角化，未保留特征树和材质"
        verify(dest)
    elif kind==".3mf":
        run(["/usr/bin/python3",BIN/"three_mf.py",source,mesh])
        verify(mesh)
    else:
        mesh=source
    if suffix(out) not in SOLIDS and mesh!=out:
        if mesh.stat().st_size>MAX_BYTES:
            raise ValueError("网格过大，请先简化或直接导出 STL。")
        run(["node",BIN/"export-mesh.mjs",mesh,out])
    verify(out)
    after=source.stat()
    if (not os.path.samestat(before,after) or before.st_mtime_ns!=after.st_mtime_ns
            or before.st_ctime_ns!=after.st_ctime_ns or before.st_size!=after.st_size):
        raise ValueError("读取期间原件发生变化，请重新转换。")
    return result


def start_job(app,source,target,callback):
    """使用看图程序统一的任务取消机制。中断前不会在目标处留下半个文件。"""
    if app.task:
        raise ValueError("请等待当前任务完成。")
    if suffix(target) not in formats(source):
        raise ValueError("请选择可用的转换格式。")
    if os.path.lexists(target):
        raise ValueError("文件已存在，请换个名字。")
    scratch=tempfile.TemporaryDirectory(prefix=".forma-export-",dir=target.parent)
    staged=Path(scratch.name)/("converted"+target.suffix)
    log=tempfile.TemporaryFile()
    try:
        env=os.environ.copy()
        for key in ("OPENAI_API_KEY","FORMA_AI_COMMAND"):
            env.pop(key,None)
        proc=subprocess.Popen([sys.executable,BIN/"convert_model.py",source,staged],env=env,
                              stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    except OSError:
        scratch.cleanup()
        log.close()
        raise
    app.task=proc,log,scratch
    app.cancel.pack(side="right",padx=10)
    start=time.monotonic()

    def poll():
        if proc.poll() is None:
            elapsed=int(time.monotonic()-start)
            if elapsed>235:
                app.cancel_job()
                return
            app.status.set(f"本机转换    {source.name}  →  {target.name}    ·    {elapsed} 秒")
            app.timer=app.after(120,poll)
            return
        log.seek(0)
        message=log.read(2048).decode(errors="replace").strip()[-350:]
        success=False
        try:
            if proc.returncode==0:
                publish(staged,target)
                success=True
        except (OSError,ValueError) as e:
            message=str(e)
        finally:
            app.finish_job()
        callback(success,message or "转换工具已退出，未写入文件。")
    app.timer=app.after(120,poll)
    return proc


def export_one(app,source,suggested,ext=None):
    from tkinter import filedialog
    available=formats(source)
    if not available:
        return
    default=ext or (".stl" if ".stl" in available else ".3mf")
    default=ALIASES.get(default,default)
    if default not in available:
        raise ValueError("不支持这个目标格式。")
    ordered=[default]+[k for k in available if k!=default]
    name=filedialog.asksaveasfilename(parent=app,title="转换格式 · 仅几何 · 请另存为新文件",
        initialfile=suggested+default,defaultextension=default,confirmoverwrite=False,
        filetypes=[(LABELS[k],"*"+k) for k in ordered])
    if name:
        target=Path(name)
        def done(ok,info):
            if ok:
                app.status.set(f"已转换    {target}    {info}")
            else:
                app.error(info)
        start_job(app,source,target,done)


if __name__=="__main__":
    import resource
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    try:
        print(convert(Path(sys.argv[1]),Path(sys.argv[2])))
    except subprocess.TimeoutExpired:
        sys.exit("模型处理超时，请先简化模型。")
    except (ValueError,OSError,KeyError,TypeError) as exc:
        sys.exit(str(exc)[:260] or "无法读取模型。")

