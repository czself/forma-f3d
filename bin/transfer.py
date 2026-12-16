"""用户主动粘贴或拖入文件时才读取数据。"""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import time
import tkinter as tk
from urllib.parse import unquote, urlsplit

from PIL import Image


def install_drop(app):
    try:
        app.tk.call("lappend","auto_path",str(Path.home()/".local/share/forma-f3d/tcl"))
        app.tk.call("package","require","tkdnd")
        handle = app.register(lambda data: drop_files(app,data))
        for widget in (app,app.stage,app.empty,app.ai_empty,app.picture,app.ai.prompt,app.toolbar):
            app.tk.call("tkdnd::drop_target","register", str(widget),("DND_Files",))
            app.tk.call("bind",str(widget),"<<Drop:DND_Files>>",handle+" %D")
        return True
    except tk.TclError:
        return False


def dialog_drop(window, handler, *widgets):
    """Only register document targets in windows that opted into dropping."""
    if not getattr(window.app,"drop_enabled",False):
        return False
    try:
        handle=window.register(handler)
        for widget in widgets:
            window.tk.call("tkdnd::drop_target","register",str(widget),("DND_Files",))
            window.tk.call("bind",str(widget),"<<Drop:DND_Files>>",handle+" %D")
        return True
    except tk.TclError:
        return False


def dropped_paths(window, value, *, limit):
    try:
        paths=[]
        for raw in window.tk.splitlist(value):
            if raw.startswith("file://"):
                uri=urlsplit(raw)
                if uri.netloc not in ("","localhost") or uri.query or uri.fragment:
                    raise ValueError
                raw=unquote(uri.path)
            p=Path(raw)
            if (not p.is_absolute() or not p.is_file() or p.is_symlink() or not raw.isprintable()
                    or len(paths)>=limit or ".." in p.parts or p.name.startswith("~$")):
                raise ValueError
            paths.append(p)
        if paths:
            return paths
    except (OSError,ValueError,tk.TclError):
        pass
    raise ValueError("请拖入本机的普通文件。")


def drop_files(app, data):
    try:
        paths=[]
        for raw in app.tk.splitlist(data):
            if raw.startswith("file://"):
                uri=urlsplit(raw)
                if uri.netloc not in ("","localhost"):
                    continue
                raw=unquote(uri.path)
            path=Path(raw)
            if path.is_absolute() and (path.is_file() or path.is_dir()):
                paths.append(path.resolve())
        if len(paths)==1 and paths[0].is_dir():
            app.after_idle(app.browser.show_folder,paths[0])
            return "copy"
        paths=[p for p in paths if p.is_file()]
        if paths:
            app.after_idle(app.receive_files,paths)
            return "copy"
    except (tk.TclError,ValueError,OSError):
        pass
    app.status.set("请拖入本机图片、图纸、模型或 CSV / TSV 日志。")
    return "refuse_drop"


def paste_image(directory):
    commands=[]
    if os.getenv("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        commands.append(["wl-paste","--no-newline","--type"])
    if os.getenv("DISPLAY") and shutil.which("xclip"):
        commands.append(["xclip","-selection","clipboard","-o","-target"])
    if not commands:
        raise ValueError("未安装剪贴板工具，可使用“打开”或“添加参考图”。")
    for command in commands:
        for fmt,ext in [("image/png",".png"),("image/jpeg",".jpg")]:
            try:
                with tempfile.TemporaryFile() as out:
                    proc=subprocess.run([*command,fmt],stdout=out,stderr=subprocess.DEVNULL,timeout=2)
                    if proc.returncode or out.tell()==0:
                        continue
                    if out.tell()>32*1024*1024:
                        raise ValueError("截图超过 32 MB，请保存为文件后打开。")
                    out.seek(0)
                    with Image.open(out) as img:
                        if img.format not in ("PNG","JPEG") or img.width*img.height>45000000:
                            raise ValueError("图片过大或格式不受支持。")
                        img.verify()
                    out.seek(0)
                    target=directory/f"剪贴板-{time.monotonic_ns()}{ext}"
                    with target.open("wb") as file:
                        shutil.copyfileobj(out,file)
                    return target
            except (OSError,subprocess.TimeoutExpired,Image.DecompressionBombError):
                continue
    raise ValueError("剪贴板中没有可用的 PNG 或 JPEG 图像。")
