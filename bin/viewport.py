"""将本次启动的 F3D 原生交互窗口嵌入 Tk 的 X11 视口。"""

import ctypes as ct
import os
import signal
import struct
import subprocess
import tempfile
import time
import tkinter as tk
from pathlib import Path

from PIL import Image


class _ClientSpec(ct.Structure):
    _fields_ = [("client", ct.c_ulong), ("mask", ct.c_uint)]


class _ClientValue(ct.Structure):
    _fields_ = [("spec", _ClientSpec), ("length", ct.c_long), ("value", ct.c_void_p)]


def _owned_window(pid):
    # VTK 未设置 _NET_WM_PID。直接查 X 服务器的资源所有者，允许同时打开同名模型。
    search = subprocess.run(
        ["xdotool", "search", "--onlyvisible", "--class", "^Vtk$"],
        capture_output=True, text=True, timeout=2,
    )
    if not search.stdout:
        return None

    x11 = ct.CDLL("libX11.so.6")
    xres = ct.CDLL("libXRes.so.1")
    x11.XOpenDisplay.restype = ct.c_void_p
    display = ct.c_void_p(x11.XOpenDisplay(None))
    if not display:
        raise OSError("X11 显示连接失败")
    try:
        for window in search.stdout.split():
            spec = _ClientSpec(int(window), 2)  # XRES_CLIENT_ID_PID_MASK
            count = ct.c_long()
            values = ct.POINTER(_ClientValue)()
            xres.XResQueryClientIds(display, ct.c_long(1), ct.byref(spec),
                                    ct.byref(count), ct.byref(values))
            try:
                for index in range(count.value):
                    if xres.XResGetClientPid(ct.byref(values[index])) == pid:
                        screen = x11.XDefaultScreen(display)
                        selection = x11.XInternAtom(display, f"WM_S{screen}".encode(), 1)
                        managed = bool(selection and x11.XGetSelectionOwner(display, selection))
                        return window, managed
            finally:
                if values:
                    xres.XResClientIdsDestroy(count, values)
    finally:
        x11.XCloseDisplay(display)
    return None


class Viewport(tk.Frame):
    def __init__(self, parent, on_error, capture_dir, save_manual=None):
        super().__init__(parent, bg="#e7edf5")
        self.on_error = on_error
        self.capture_dir=Path(capture_dir)
        self.save_manual=save_manual
        self._private=set()
        self._scanned=None
        self.capture_id=None
        self.capture_prefix=""
        self.process = None
        self._errors = None
        self._paused = False
        self.window = None
        self._poll_id = self._resize_id = None
        self.bind("<Configure>", self._schedule_resize)
        self.bind("<Destroy>", lambda event: self.stop())

    def open(self, path: Path, *, assembly=False):
        self._launch(path, assembly, retry=True)

    def _launch(self, path, assembly, retry):
        self.stop()
        self._retry=(path,assembly) if retry else None
        path = Path(path).expanduser().resolve()
        if not path.is_file():
            self.on_error("找不到模型文件，请重新选择。")
            return
        self.update_idletasks()
        width = max(100, self.winfo_width())
        height = max(100, self.winfo_height())
        try:
            env = os.environ.copy()
            env.setdefault("LP_NUM_THREADS", "4")
            env.pop("OPENAI_API_KEY", None)
            env.pop("FORMA_AI_COMMAND", None)
            self.capture_prefix=f"视图-{time.monotonic_ns()}-"
            filename=self.capture_dir/(self.capture_prefix+"{n}.png")
            self._errors = tempfile.TemporaryFile()
            self.process = subprocess.Popen([
                "f3d-clip", "--position=0,0", f"--resolution={width},{height}",
                "--axis=true", "--grid=false", "--filename=false", "--anti-aliasing=fxaa",
                "--background-color=#e7edf5", "--light-intensity=1.3", "--ambient-occlusion",
                "--camera-direction="+("-0.65,-0.53,-1" if assembly else "-0.55,-0.82,-1"),
                *(["--camera-zoom-factor=1.05"] if assembly else []),
                "--verbose=error", "--screenshot-filename="+str(filename),str(path),
            ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self._errors, env=env)
        except OSError:
            self._fail("无法启动 f3d-clip，请检查安装。")
            return
        self._deadline = time.monotonic() + 60
        self._poll_id = self.after(100, self._poll)

    def _fail(self, message):
        # Retry only a failed X11 focus transfer, never a normal user close.
        if (self._retry and self._errors and self.process is not None
                and self.process.poll() not in (None,0)):
            self._errors.seek(0)
            trace=self._errors.read(8192)
            if b"BadMatch" in trace and b"X_SetInputFocus" in trace:
                path,assembly=self._retry
                self._launch(path,assembly,retry=False)
                return
        self.stop()
        self.on_error(message)

    def _resume(self):
        if self._paused and self.process is not None:
            self._paused=False
            try:
                self.process.send_signal(signal.SIGCONT)
            except ProcessLookupError:
                pass

    def _poll(self):
        self._poll_id = None
        self._save_screenshots()
        if self.process.poll() is not None:
            self._fail("F3D 视窗已关闭。" if self.window else "F3D 未能载入模型。")
            return
        if not self.window:
            if time.monotonic() >= self._deadline:
                self._fail("等待内嵌视窗超时，请使用独立 F3D 窗口打开。")
                return
            try:
                found = _owned_window(self.process.pid)
                if found:
                    window, managed = found
                    title = subprocess.check_output(
                        ["xdotool", "getwindowname", window], timeout=2
                    )
                    if not title.strip().endswith(b" - F3D"):
                        self._poll_id = self.after(100, self._poll)
                        return
                    if b"[EMPTY]" in title:
                        self._fail("F3D 未读取到模型，请检查文件格式和内容。")
                        return
                    # 没有窗口管理器的 X11 可直接 reparent，避免未映射期间 VTK 请求焦点。
                    if not managed:
                        self._attach(window)
                        return
                    # XWayland 需要让窗口管理器先释放窗口。等 VTK 初始化完成再隐藏。
                    self._poll_id = self.after(650 if self._retry else 1450, self._withdraw, window)
                    return
            except (OSError, subprocess.SubprocessError):
                self._fail("无法连接 X11 内嵌视窗，请使用独立 F3D 窗口打开。")
                return
        self._poll_id = self.after(500 if self.window else 100, self._poll)

    def _withdraw(self, window):
        self._poll_id = None
        if self.process.poll() is not None:
            self._fail("F3D 未能载入模型。")
            return
        # Only pause the viewer we launched. VTK must not request input focus
        # while XWayland's window manager is releasing its unmapped window.
        if not self.winfo_viewable():
            self._poll_id=self.after(200,self._withdraw,window)
            return
        try:
            self.process.send_signal(signal.SIGSTOP)
            self._paused=True
            self._command("windowunmap", window)
            if self.process and self._paused:
                self._poll_id = self.after(120, self._attach, window)
        except OSError:
            self._resume()
            self._fail("无法切换三维视窗。")

    def _attach(self, window):
        self._poll_id = None
        if self.process.poll() is not None:
            self._fail("F3D 未能载入模型。")
            return
        self.window = window
        try:
            self._command("windowreparent", self.window, str(self.winfo_id()),
                          "windowmove", self.window, "0", "0", "windowmap", "--sync", self.window)
        finally:
            self._resume()
        if self.window:
            self._schedule_resize()
            self._poll_id = self.after(500, self._poll)

    def _command(self, *args):
        if self.process is None or self.process.poll() is not None:
            return
        try:
            subprocess.run(["xdotool", *args], check=True, timeout=2, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            self._fail("F3D 视窗连接已中断，请重新打开模型。")

    def _schedule_resize(self, event=None):
        if self.window:
            if self._resize_id:
                self.after_cancel(self._resize_id)
            self._resize_id = self.after(50, self._resize)

    def _resize(self):
        self._resize_id = None
        self._command("windowmove", self.window, "0", "0", "windowsize", self.window,
                      str(self.winfo_width()), str(self.winfo_height()))

    def key(self, keysym: str):
        if self.window:
            self._command("key", "--window", self.window, keysym)

    def _save_screenshots(self):
        # F3D also handles F12 directly while its embedded child owns focus.
        # A preview requested by the reader must stay in the temporary folder.
        if not self.save_manual or not self.capture_prefix or self.capture_id:
            return
        try:
            stamp=self.capture_dir.stat().st_mtime_ns
            if stamp == self._scanned:
                return
            self._scanned=stamp
            for path in self.capture_dir.glob(self.capture_prefix+"*.png"):
                if path in self._private or path.is_symlink():
                    continue
                try:
                    with Image.open(path) as picture:
                        if picture.format!="PNG":
                            continue
                        picture.verify()
                except (OSError,SyntaxError,struct.error):
                    self._scanned=None   # The renderer may still be writing.
                    continue
                self._private.add(path)
                self.save_manual(path)
        except OSError:
            self._scanned=None

    def capture(self,ready,failed):
        """Only accept a new PNG written by this renderer, never capture the desktop."""
        if not self.window or self.capture_id:
            failed("正在加载模型或生成图片，请稍后再试。")
            return
        pattern=self.capture_prefix+"*.png"
        previous=set(self.capture_dir.glob(pattern))
        started=time.monotonic()
        self.key("F12")
        def poll():
            self.capture_id=None
            if not self.window:
                return
            for path in self.capture_dir.glob(pattern):
                if path in previous or path.is_symlink():
                    continue
                try:
                    with Image.open(path) as picture:
                        if picture.format!="PNG" or picture.width*picture.height>45_000_000:
                            raise ValueError("画面过大，请缩小窗口后重试。")
                        picture.verify()
                except (OSError,SyntaxError,struct.error):
                    continue
                except (ValueError,Image.DecompressionBombError) as exc:
                    failed(str(exc))
                    return
                self._private.add(path)
                ready(path)
                return
            if time.monotonic()-started>15:
                failed("没有收到 F3D 视图。等模型显示后再试，或用“AI 读图”。")
                return
            self.capture_id=self.after(100,poll)
        self.capture_id=self.after(110,poll)

    def stop(self):
        self._resume()
        pending_preview = bool(self.capture_id)
        for timer in (self._poll_id, self._resize_id,self.capture_id):
            if timer:
                self.after_cancel(timer)
        self._poll_id = self._resize_id = self.window = self.capture_id = None
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.process = None
        if self._errors is not None:
            self._errors.close()
            self._errors=None
        if not pending_preview:
            self._save_screenshots()
        self._private.clear()
        self._scanned=self.capture_prefix=None
