"""用户主动固定的本机文件。临时目录和普通浏览记录不会写入。"""
import fcntl
import json
import os
from pathlib import Path
import tempfile

from file_browser import VIEWABLE,PROJECTS

LIMIT=12


def location():
    base=Path(os.getenv("XDG_STATE_HOME") or Path.home()/".local/state")
    return base/"forma-f3d"/"pinned.json"


def supported(path):
    return (type(path) is not str and path.is_absolute() and len(str(path))<=2048
            and not path.name.startswith("~$") and path.suffix.lower() in VIEWABLE|PROJECTS
            and all(c.isprintable() for c in str(path)))


def load(strict=False):
    target=location()
    try:
        if target.is_symlink() or target.stat().st_size>160*1024:
            raise ValueError
        data=json.loads(target.read_text(encoding="utf-8"))
        if (not isinstance(data,list) or len(data)>LIMIT
                or not all(isinstance(v,str) and supported(Path(v)) for v in data)):
            raise ValueError
        return list(dict.fromkeys(map(Path,data)))
    except FileNotFoundError:
        return []
    except (OSError,ValueError,RecursionError):
        if strict:
            raise ValueError("常用文件清单不可用，已保留原记录。") from None
        return []


def update(path,add):
    path=Path(path)
    if not supported(path) or add and (path.is_symlink() or not path.is_file()):
        raise ValueError("请选择原始文件。")
    target=location()
    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    lock=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX)
        records=load(strict=True)
        if path in records:
            records.remove(path)
        if add:
            if len(records)>=LIMIT:
                raise ValueError(f"最多固定 {LIMIT} 个常用文件，请先取消一个。")
            records.insert(0,path)
        with tempfile.TemporaryDirectory(dir=target.parent,prefix=".pin-") as work:
            temp=Path(work)/"files.json"
            temp.write_text(json.dumps([str(p) for p in records],ensure_ascii=False),encoding="utf-8")
            temp.chmod(0o600)
            temp.replace(target)
        return records
    finally:
        os.close(lock)
