"""看图页对本地原件的操作。副本只包含所选文件，不改装配引用。"""

import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


def copy_name(source):
    """给出未占用的建议文件名。真正写入时仍须独占创建。"""
    for i in range(1, 1000):
        suffix = "" if i == 1 else str(i)
        name = f"{source.stem}-副本{suffix}{source.suffix}"
        if not os.path.lexists(source.with_name(name)):
            return name
    return f"{source.stem}-副本{source.suffix}"


def copy_original(source, target):
    """只读打开普通文件，并且绝不覆盖目标，包括硬链接和失效的符号链接。"""
    source, target = Path(source), Path(target)
    if source.name.startswith("~$") or target.name.startswith("~$"):
        raise ValueError("不能使用以 ~$ 开头的临时锁文件名。")
    if not source.suffix or source.suffix.lower() != target.suffix.lower():
        raise ValueError(f"请保留原文件扩展名 {source.suffix}。")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(source, flags), "rb") as reader:
        before = os.fstat(reader.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("只能复制普通文件。")
        created = None
        try:
            # 先以私有权限独占创建，避免副本比原设计更容易被其他帐号读取。
            create = os.O_CREAT | os.O_WRONLY | os.O_EXCL
            with os.fdopen(os.open(target, create, 0o600), "wb") as writer:
                created = os.fstat(writer.fileno())
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
                writer.flush()
                after = os.fstat(reader.fileno())
                if (writer.tell() != before.st_size or after.st_size != before.st_size
                        or after.st_mtime_ns != before.st_mtime_ns
                        or not os.path.samestat(before, source.lstat())):
                    raise ValueError("复制期间原件发生变化，请稍后重试。")
                if not os.path.samestat(created, target.lstat()):
                    raise ValueError("复制期间目标位置发生变化，请重新选择位置。")
        except (OSError, ValueError):
            # 失败时只清理本次新建的残缺副本，保留原有路径及已被换掉的文件。
            if created is not None:
                try:
                    if os.path.samestat(created, target.lstat()):
                        target.unlink()
                except OSError:
                    pass
            raise
    return target


def launch_window(path):
    """把原件路径作为单独的参数交给看图程序，同一目录的其他文件不会被载入。"""
    script = Path(__file__).resolve().with_name("forma-f3d-studio.py")
    return subprocess.Popen([sys.executable, str(script), str(Path(path).absolute())],
                            stdin=subprocess.DEVNULL, start_new_session=True)


def launch_folder(path):
    return subprocess.Popen(["xdg-open", str(Path(path).absolute().parent)],
                            stdin=subprocess.DEVNULL, start_new_session=True)


def save_data(path,allowed,*,data=None,source=None):
    """另存到用户明确指定的路径。现有同类文档可保存，永远不跟随目标链接。"""
    import tempfile
    target=Path(path)
    if target.suffix.lower() not in allowed or target.name.startswith("~$"):
        raise ValueError("请保留文件扩展名 "+" 或 ".join(allowed)+"。")
    if target.is_symlink():
        raise ValueError("不能保存到符号链接，请选择其他文件名。")
    if target.exists() and (not target.is_file() or target.stat().st_nlink>1):
        raise ValueError("目标不是可独立保存的普通文件，请换一个名称。")
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".forma-write-") as folder:
        staged=Path(folder)/("data"+target.suffix)
        if source is not None:
            if target.exists() and target.samefile(source):
                raise ValueError("请选择与原件不同的路径。")
            shutil.copyfile(source,staged)
        else:
            staged.write_text(data,encoding="utf-8")
        staged.chmod(0o600)
        staged.replace(target)
    return target
