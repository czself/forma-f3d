"""用户明确留存的本机装配显示副本。源文件或引用改变后不再自动套用。"""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from mesh_scene import Index
from sw_sources import signature,sources


def location(src):
    import hashlib
    base=Path(os.getenv("XDG_STATE_HOME") or Path.home()/".local/state")
    token=hashlib.blake2b(os.fsencode(src),digest_size=16).hexdigest()
    return base/"forma-f3d"/"saved-assemblies"/(token+".zst")


def get_view(src,files,target,include_hidden,restore,*,explicit=False,automatic=False):
    f=location(src)
    if not f.is_file() or f.is_symlink():
        return
    current=key=signature(src,files)
    if explicit:
        from compression import zstd
        with zstd.open(f,"rb") as stream:
            key=json.loads(stream.readline(8192))["key"]
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        full=Path(temp)/"all.glb"
        info=restore(f,full,key)
        if not info or not info.get("retained"):
            if explicit:
                raise ValueError("留存三维数据不能读取。")
            return
        if current!=key:
            info["stale"]=True
            info["notices"].insert(0,"原件或引用已变，当前仅为历史视图")
        if signature(src,sources(src))!=current:
            raise ValueError("原装配已变化，请重新读取。")
        if automatic and info.get("startSaved"):
            include_hidden=False
        if include_hidden or not info["hiddenCount"]:
            full.replace(target)
        else:
            index=Index(full)
            if not index.stored:
                full.replace(target)
                return info
            index.subset(index.stored,target,keep_tree=True)
            missing=info["missing"]-info["hiddenMissing"]
            tri=sum(index.doc["accessors"][index.primitives[index.nodes[k].mesh][2]]["count"]//3
                    for k in index.stored)
            info.update(expected=len(index.stored)+missing,count=len(index.stored),triangles=tri,
                        hiddenMissing=0,missing=missing,hiddenShown=False)
            info["notices"]=[n for n in info["notices"] if "个隐藏实例无可读网格" not in n]
        return info


def save_view(src,model,meta,when=None):
    from sw_mesh import remember
    if src.suffix.lower()!=".sldasm" or meta.get("type")!="mesh" or meta.get("alternate"):
        raise ValueError("只可留存装配原配置的三维视图。")
    if not meta.get("hiddenShown") and meta.get("hiddenCount"):
        raise ValueError("请先点「显示隐藏件」，再留存装配。")
    key=signature(src,sources(src))
    if meta.get("sourceStamp")!=key:
        raise ValueError("原文件或引用已变化，请重新读取。")
    index=Index(model)
    if len(index.drawable)!=meta["count"] or len(index.unavailable)!=meta["missing"]:
        raise ValueError("三维副本的部件数不一致。")
    dest=location(src)
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if dest.parent.is_symlink() or dest.is_symlink():
        raise ValueError("本机留存目录无效。")
    info=dict(meta,retained=when or datetime.now().date().isoformat())
    info.pop("cached",None)
    remember(dest,model,key,info,retain=True)
    return dest


if __name__=="__main__":
    try:
        os.umask(0o077)
        src,model,meta=map(Path,sys.argv[1:])
        path=save_view(src,model,json.loads(meta.read_text("utf-8")))
        print(json.dumps({"size":path.stat().st_size}))
    except (OSError,ValueError,KeyError,AttributeError,IndexError,TypeError) as exc:
        sys.exit(str(exc)[:180] or "留存失败。")
