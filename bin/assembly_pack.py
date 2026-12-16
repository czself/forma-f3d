"""本机装配归档。只使用保存的文件表中的名称，绝不访问表中记录的外部路径。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from sw_sources import MAX_SOURCE

KINDS={".sldprt",".sldasm"}
MB=1024*1024
MAX_ITEMS=3000
MAX_TOTAL=2048*MB
MANIFEST="装配清单.json"
BIN=Path(__file__).resolve()
BAD="装配索引不完整"


def references(root):
    """取所有保存配置中的文件名，排除顶层装配自己（磁盘名称可能已变更）。"""
    files={e.get("id"):e for e in root.iter() if e.tag.endswith("}swFile")}
    models={e.get("id"):e for e in root.iter() if e.tag.endswith("}swModel")}
    own=set()
    for c in root.iter():
        if c.tag.endswith("}swConfiguration"):
            top=models.get(c.get("swModelRef"))
            if top is not None and top.get("swFileRef") in files:
                own.add(top.get("swFileRef"))
    if not own or len(files)>MAX_ITEMS:
        raise ValueError(BAD)
    names={}
    omitted=0
    for key,node in files.items():
        if key in own:
            continue
        name=PureWindowsPath(node.get("swPath","")).name
        if not valid_name(name) or not key:
            omitted+=1
            continue
        names.setdefault(name.casefold(),name)
    for node in root.iter():
        if node.tag.endswith("}swReference"):
            model=models.get(node.get("swModelRef"))
            if model is None or model.get("swFileRef") not in files:
                omitted+=1
    if not names and not omitted:
        raise ValueError("文件表中没有可打包的外部引用。")
    return list(names.values()),omitted


def valid_name(name):
    return (0<len(name)<=255 and name.isprintable() and not name.startswith((".","~$"))
            and "/" not in name and "\\" not in name and ":" not in name
            and Path(name).suffix.lower() in KINDS)


def read_names(source):
    # Parsing native CAD containers runs out of process with a cap and no network request.
    env={k:os.environ[k] for k in ("HOME","PATH","LANG") if k in os.environ}
    result=subprocess.run(["/usr/bin/python3","-I",BIN,source],capture_output=True,
                          stdin=subprocess.DEVNULL,env=env,timeout=32)
    if result.returncode:
        if result.returncode==3:
            raise ValueError("请先安装快速看图组件，再读取装配引用。")
        raise ValueError("无法读取保存的文件表，请使用含外部引用的 SLDASM。")
    return json.loads(result.stdout)


def fingerprint(st):
    if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_SOURCE or st.st_size<1:
        raise ValueError("文件为空、过大或不是普通文件。")
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


def verify_path(base,p):
    rel=p.relative_to(base)
    if not rel.parts or any(not part.isprintable() or part.startswith(".") or
            "\\" in part or ":" in part for part in rel.parts) or not valid_name(p.name):
        raise ValueError("请使用普通的装配或零件文件名。")
    if p.resolve(strict=True)!=p or not p.is_relative_to(base):
        raise ValueError("不能使用指向其他位置的链接。")
    return fingerprint(p.lstat())


def plan(source,cancel=None):
    source=Path(source).absolute()
    base=source.parent.resolve(strict=True)
    source=base/source.name
    if base in (Path.home().resolve(),Path("/")) or source.suffix.lower()!=".sldasm":
        raise ValueError("请将 SLDASM 主文件与零件放在一个独立的项目目录下。")
    head=verify_path(base,source)
    names,skipped=read_names(source)
    if head!=verify_path(base,source):
        raise ValueError("读取时装配发生变化，请刷新。")
    matches={n.casefold():[] for n in names}
    names={n.casefold():n for n in names}
    if not all(map(valid_name,names.values())) or len(names)>MAX_ITEMS:
        raise ValueError(BAD)
    visited=0
    def denied(exc):
        raise ValueError("部分子目录不可访问，请检查目录权限。") from exc
    for folder,dirs,files in os.walk(base,onerror=denied):
        if cancel and cancel.is_set():
            raise InterruptedError("已取消。")
        visited+=1+len(files)
        if visited>50000:
            raise ValueError("目录过大。请将本项目放到独立的文件夹。")
        dirs[:]=sorted(d for d in dirs if not d.startswith(".") and not (Path(folder)/d).is_symlink())
        for name in files:
            key=name.casefold()
            path=Path(folder)/name
            if key not in matches or path==source or path.is_symlink():
                continue
            matches[key].append(path)
    rows=[dict(name=source.name,path=source,stamp=head,state="主文件")]
    for key,name in sorted(names.items()):
        choices=matches[key]
        p,stamp=None,None
        if not choices:
            state="未找到"
        elif len(choices)>1:
            state=f"同名 {len(choices)} 份"
        else:
            try:
                stamp=verify_path(base,choices[0])
                p=choices[0]
                state="已找到"
            except (ValueError,OSError):
                state="不可用"
        rows.append(dict(name=name,path=p,stamp=stamp,state=state,choices=choices))
    return dict(base=base,rows=rows,skipped=skipped)


def choose(data,index,path):
    item=data["rows"][index]
    if path not in item.get("choices",[]) or path.name.casefold()!=item["name"].casefold():
        raise ValueError("请选择列表内的同名文件。")
    stamp=verify_path(data["base"],path)
    item.update(path=path,stamp=stamp,state="手动指定")


def totals(data):
    files=[r for r in data["rows"] if r["path"]]
    return (len(files),len(data["rows"])-len(files)+data["skipped"],sum(r["stamp"][2] for r in files))


def archive(data,dest,*,partial=False,cancel=None,progress=None):
    from convert_model import publish
    dest=Path(dest)
    base=data["base"]
    count,missing,size=totals(data)
    if missing and not partial:
        raise ValueError("部分引用仍未找到，请检查清单。")
    if dest.suffix.lower()!=".zip" or os.path.lexists(dest):
        raise ValueError("请使用未占用的 .zip 文件名。")
    if size>MAX_TOTAL or size+12*MB>shutil.disk_usage(dest.parent).free:
        raise ValueError("文件总量超过 2 GiB 或剩余空间不足。")
    report={"主文件":data["rows"][0]["name"],"已收录":count,"未收录":missing,
            "范围":"保留主文件与已匹配引用的目录结构。未改写文件内部引用。解压整个目录后打开主文件。",
            "无可用文件名":data["skipped"],"文件":[]}
    def check():
        if cancel and cancel.is_set():
            raise InterruptedError("已取消。")
    def valid(row):
        if row["stamp"]!=verify_path(base,row["path"]):
            raise ValueError("文件已发生变化，请刷新清单后再试。")
    with tempfile.TemporaryDirectory(prefix=".forma-pack-",dir=dest.parent) as temp:
        out=Path(temp)/"bundle.zip"
        done=0
        with ZipFile(out,"x",compression=ZIP_DEFLATED,compresslevel=1) as z:
            for row in data["rows"]:
                check()
                p=row["path"]
                entry={"文件":row["name"],"状态":row["state"]}
                report["文件"].append(entry)
                if p is None:
                    continue
                valid(row)
                rel=p.relative_to(base).as_posix()
                digest=hashlib.sha256()
                flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
                with os.fdopen(os.open(p,flags),"rb") as src, z.open(rel,"w") as dst:
                    if fingerprint(os.fstat(src.fileno()))!=row["stamp"]:
                        raise ValueError("原件已经变化，请刷新清单。")
                    remaining=row["stamp"][2]
                    while remaining:
                        check()
                        block=src.read(min(MB,remaining))
                        if not block:
                            raise ValueError("读取不完整，请刷新清单。")
                        dst.write(block)
                        digest.update(block)
                        remaining-=len(block)
                        done+=len(block)
                        if progress:
                            progress(done,size)
                    if src.read(1) or fingerprint(os.fstat(src.fileno()))!=row["stamp"]:
                        raise ValueError("复制时原件发生变化，请刷新。")
                entry.update({"相对路径":rel,"字节数":row["stamp"][2],"SHA256":digest.hexdigest()})
            z.writestr(MANIFEST,json.dumps(report,ensure_ascii=False,indent=2))
        for row in data["rows"]:
            if row["path"]:
                valid(row)
        check()
        publish(out,dest)
    return report


if __name__=="__main__":
    import resource
    hard=resource.getrlimit(resource.RLIMIT_AS)[1]
    cap=1400*MB
    resource.setrlimit(resource.RLIMIT_AS,(cap if hard<0 else min(hard,cap),hard))
    try:
        from sw_mesh import library,read_tree
        print(json.dumps(references(read_tree(library(),Path(sys.argv[1])))))
    except ImportError:
        sys.exit(3)
    except Exception:
        sys.exit(1)
