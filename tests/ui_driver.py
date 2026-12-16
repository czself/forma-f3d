"""在隔离 X11 显示中运行真实桌面程序，不读写用户剪贴板。"""

import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from tkinter import filedialog, messagebox
import traceback
from unittest.mock import patch

from PIL import ImageGrab

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"bin"))


class Driver:
    def __init__(self, output, screenshots=None):
        self.output = Path(output)
        self.photos = Path(screenshots) if screenshots else None
        self.errors = []
        self.status = None

    def __enter__(self):
        self.state=patch.dict(os.environ,{"XDG_STATE_HOME":str(self.output/"state")})
        self.state.start()
        self.app = app = runpy.run_path(str(ROOT/"bin/forma-f3d-studio.py"))["Studio"]()
        app.geometry("1260x850+0+0")
        app.output.set(str(self.output))
        app.error = self.errors.append
        app.report_callback_exception = lambda *a: self.errors.append("".join(traceback.format_exception(*a)))
        self.dialogs = patch.object(messagebox, "askyesno", return_value=True)
        self.dialogs.start()
        app.update()
        return self

    def __exit__(self, kind, value, tb):
        try:
            self.app.close()
        finally:
            self.dialogs.stop()
            self.state.stop()

    def wait(self, condition, timeout=40):
        start = time.monotonic()
        while time.monotonic()-start < timeout:
            self.app.update()
            if self.errors:
                raise AssertionError(self.errors)
            if condition():
                return
            time.sleep(.035)
        raise TimeoutError(self.app.status.get())

    def pause(self, seconds):
        start = time.monotonic()
        self.wait(lambda:time.monotonic()-start>seconds,seconds+5)

    def snap(self,name):
        if not self.photos:
            return
        self.pause(1)
        self.photos.mkdir(exist_ok=True,parents=True)
        app=self.app
        rect=(0,0,app.winfo_width(),app.winfo_height())
        ImageGrab.grab(bbox=rect, xdisplay=os.environ["DISPLAY"]).save(self.photos/(name+".png"))

    def button(self,label):
        matches=[b for b in self.app.tool_buttons if b["text"]==label]
        if len(matches)!=1:
            raise AssertionError([label,[b["text"] for b in self.app.tool_buttons]])
        matches[0].invoke()

    def idle(self,timeout=90):
        self.wait(lambda:not self.app.task,timeout)

    def view(self, name=None):
        self.idle()
        self.wait(lambda:self.app.viewport.window or (self.app.assembly and self.app.assembly.picker
                  and self.app.assembly.picker.window))
        self.pause(.15)
        if name:
            self.snap(name)

    def prompt(self, instruction, keyboard=False, timeout=120):
        app=self.app
        app.ai.clear_prompt()
        app.prompt.insert("1.0", instruction)
        if keyboard:
            app.prompt.focus_force()
            app.update()
            app.prompt.event_generate("<Control-Return>")
        else:
            app.ai.send.invoke()
        if not app.task:
            raise AssertionError([self.errors,app.status.get()])
        self.idle(timeout)
        self.view()
        return app.result

    def click(self, window, x,y):
        subprocess.run(["xdotool","mousemove","--window",str(window),str(round(x)),str(round(y)),"click","1"],
                       check=True,timeout=5)
        self.pause(.36)

    def measurement_point(self, x,y, width=120,height=80):
        measure=self.app.measurement
        w,h=measure.winfo_width(),measure.winfo_height()
        scale=min(w/width,h/height)/1.16
        self.click(measure.window,w/2+scale*x,h/2-scale*y)

    @staticmethod
    def export_to(path):
        return patch.object(filedialog,"asksaveasfilename",return_value=str(path))
