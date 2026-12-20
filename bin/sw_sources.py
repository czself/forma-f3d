"""本机预览的文件依赖及变更检查。"""

import hashlib
import os
from pathlib import Path

MAX_SOURCE = 150 * 1024 * 1024
VERSION = "sw-view-5"


def sources(src):
    """Never resolve absolute or relative file names from the XML on disk."""
    paths = {}
    if src.suffix.lower() != ".sldasm" or src.parent in (Path.home(), Path("/")):
        return paths
    visited = 0
    for folder, dirs, files in os.walk(src.parent):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(folder)/d).is_symlink())
        visited += 1 + len(files)
        if visited > 50000:
            return {}
        for name in files:
            path = Path(folder)/name
            if name.startswith((".", "~$")) or path.suffix.lower() not in (".sldasm",".sldprt"):
                continue
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SOURCE:
                continue
            key = name.casefold()
            paths[key] = path if key not in paths else None
            if len(paths) > 3000:
                return {}
    return paths


def signature(src, files, include_hidden=True, configuration=None):
    digest = hashlib.sha256((VERSION + ("-all" if include_hidden else "-saved")).encode())
    if configuration is not None:
        digest.update(b"config\0"+configuration.encode()+b"\0")
    for name, p in [("",src),*sorted(files.items())]:
        if p is None:
            digest.update(os.fsencode(name))
            continue
        stat = p.stat()
        digest.update(os.fsencode(str(p)) + b"\0")
        digest.update(f"{stat.st_dev}/{stat.st_ino}/{stat.st_size}/{stat.st_mtime_ns}/{stat.st_ctime_ns}\n".encode())
    return digest.hexdigest()


def stamp(source):
    try:
        return signature(source, sources(source))
    except OSError:
        return None
