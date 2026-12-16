"""一个 .ff3d 对应一个已生成版本，只封装设计清单列出的文件。"""

import json
import os
from pathlib import Path
import shutil
import stat
import struct
import sys
import tempfile
import zipfile
import zlib

from design_record import FILES,read_record

MB=1024*1024
TOTAL=256*MB
ALLOWED=FILES|{"design.json"}
LIMITS={"model.forma":MB,"model.fpart":MB,"operations.json":256*1024,"design.json":8*MB}


def check_sizes(files):
    if (sum(files.values())>TOTAL or any(n<=0 or n>LIMITS.get(name,100*MB) for name,n in files.items())):
        raise ValueError("工程过大或包含空文件，请检查模型与设计记录。")


def check_glb(path):
    # The viewer must never follow an external texture/buffer URI from a project.
    with path.open("rb") as f:
        head=f.read(20)
        if len(head)!=20:
            raise ValueError("模型预览损坏。")
        magic,version,total,length,kind=struct.unpack("<4sIII4s",head)
        if (magic!=b"glTF" or version!=2 or kind!=b"JSON" or total!=path.stat().st_size or
                length>min(12*MB,total-20)):
            raise ValueError("模型预览格式有误。")
        def check_object(obj):
            if "uri" in obj:
                raise ValueError("工程中的模型须内嵌全部资源。")
            return obj
        json.loads(f.read(length),object_hook=check_object)


def project_files(folder):
    data=read_record(folder)
    files=set(data["outputs"])|{"design.json"}
    if not all((folder/name).is_file() for name in files):
        raise ValueError("设计目录中的文件不完整。请重新生成后再保存工程。")
    check_sizes({n:(folder/n).stat().st_size for n in files})
    check_glb(folder/"model.glb")
    return data,files


def pack_project(folder,target):
    folder,target=Path(folder),Path(target)
    if target.suffix.lower()!=".ff3d":
        raise ValueError("保存完整工程请使用 .ff3d 扩展名。")
    _,names=project_files(folder)
    with tempfile.TemporaryDirectory(prefix=".forma-save-",dir=target.parent) as temp:
        path=Path(temp)/"project.ff3d"
        with zipfile.ZipFile(path,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
            for name in sorted(names):
                archive.write(folder/name,name)
        os.replace(path,target)


def unpack_project(source,folder):
    source,folder=Path(source),Path(folder)
    if source.stat().st_size>TOTAL+MB:
        raise ValueError("请选择 256 MB 以内的工程。")
    if folder.exists() or folder.is_symlink():
        raise ValueError("请选择新的工程目录。")
    try:
        with tempfile.TemporaryDirectory(prefix=".forma-open-",dir=folder.parent) as temp:
            work=Path(temp)
            with zipfile.ZipFile(source,"r") as archive:
                entries=archive.infolist()
                names={z.filename for z in entries}
                if "design.json" not in names or not names<=ALLOWED or len(entries)!=len(names):
                    raise ValueError("工程包含重复、缺失或不支持的文件。")
                if any(z.orig_filename!=z.filename or z.flag_bits&1 or
                       stat.S_IFMT(z.external_attr>>16) not in (0,stat.S_IFREG) or
                       z.compress_type not in (zipfile.ZIP_DEFLATED,zipfile.ZIP_STORED) for z in entries):
                    raise ValueError("工程内只允许普通文件。")
                check_sizes({z.filename:z.file_size for z in entries})
                for z in entries:
                    path=work/z.filename
                    with archive.open(z) as src,path.open("xb") as dst:
                        shutil.copyfileobj(src,dst,length=128*1024)
                    if path.stat().st_size!=z.file_size:
                        raise ValueError("工程文件大小不匹配。")
            record,expected=project_files(work)
            if names!=expected:
                raise ValueError("工程文件与清单不一致。")
            if "model.fpart" in names:
                from part import Part
                Part.loads((work/"model.fpart").read_text())
            if "operations.json" in names:
                history=json.loads((work/"operations.json").read_text())
                if not isinstance(history,dict) or not isinstance(history.get("operations"),list):
                    raise ValueError("无法读取特征历史。")
            (work/"model.forma").read_text(encoding="utf-8")
            work.rename(folder)
            return record
    except (zipfile.BadZipFile,zlib.error,RuntimeError,EOFError,RecursionError,NotImplementedError) as exc:
        raise ValueError("工程损坏或压缩格式不支持。") from exc


if __name__=="__main__":
    try:
        command,src,dst=sys.argv[1:]
        if command=="pack":
            pack_project(src,dst)
        elif command=="open":
            data=unpack_project(src,dst)
            print(json.dumps({k:data.get(k) for k in ("mode","created","outputs")}))
        else:
            raise ValueError("需要 pack 或 open。")
    except (ValueError,OSError,TypeError,KeyError) as exc:
        sys.exit(str(exc)[:200])
