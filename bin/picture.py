"""图片和图纸查看器。框选坐标与渲染使用相同的裁切窗口，支持放大后选取局部。"""

from math import ceil, floor
import tkinter as tk

from PIL import Image, ImageOps, ImageTk
from paper import Paper


def project_box(rect, source, target):
    """将矩形从一个坐标系投影到另一个坐标系，裁掉画布中的留白。"""
    result = []
    for i, n in enumerate(rect):
        k = i % 2
        ratio = (n - source[k]) / (source[k+2] - source[k])
        result.append(target[k] + max(0, min(1, ratio)) * (target[k+2] - target[k]))
    x, y, xx, yy = result
    return min(x, xx), min(y, yy), max(x, xx), max(y, yy)


class Picture(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, highlightthickness=0, bg="#202b3b")
        self.source = self.photo = None
        self.paper=Paper(self)
        self.bind("<Unmap>",lambda _:self.paper.stop())
        self.bind("<Destroy>",lambda _:self.paper.stop())
        self.ruler = self.pressed = None
        self.pending = self.origin = None
        self.select_callback = self.selection = self.transform = None
        self.bind("<Configure>", lambda _: self.schedule())
        self.bind("<ButtonPress-1>", self.start)
        self.bind("<B1-Motion>", self.pan)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<Double-1>", lambda e: self.start(e) if self.select_callback or self.ruler else self.fit())
        self.bind("<Button-4>", lambda e: self.zoom(1.25, e))
        self.bind("<Button-5>", lambda e: self.zoom(0.8, e))
        self.bind("<MouseWheel>", lambda e: self.zoom(1.25 if e.delta > 0 else 0.8, e))

    def open(self, path):
        with Image.open(path) as image:
            self.source = ImageOps.exif_transpose(image).convert("RGBA")
        self.paper.clear()
        self.select()
        self.transform = self.pressed = None
        self.fit()

    def fit(self):
        self.factor = 1.0
        self.x = self.y = 0
        self.schedule()

    def schedule(self):
        if self.pending:
            self.after_cancel(self.pending)
        self.pending = self.after(18, self.draw)

    def select(self, callback=None):
        self.select_callback = callback
        self.selection = self.origin = None
        self.configure(cursor="crosshair" if callback else "")
        self.delete("selected")

    def start(self, event):
        if self.select_callback:
            self.origin = event.x, event.y
            self.delete("selected")
            return
        self.pressed = event.x, event.y
        self.origin = event.x-self.x, event.y-self.y

    def mark(self, box):
        self.delete("selected")
        x, y, xx, yy = box
        if xx-x < 1 or yy-y < 1:
            return
        self.create_rectangle(*box, outline="white", width=5, tags="selected")
        self.create_rectangle(*box, outline="#1463ce", width=3, tags="selected")

    def pan(self, event):
        if self.origin and self.select_callback and self.transform:
            image, screen = self.transform
            self.selection = project_box((*self.origin, event.x, event.y), screen, image)
            self.mark(project_box(self.selection, image, screen))
        elif self.origin:
            if self.ruler and self.pressed and max(abs(event.x-self.pressed[0]),abs(event.y-self.pressed[1]))<4:
                return
            self.pressed = None
            self.x, self.y = event.x-self.origin[0], event.y-self.origin[1]
            self.schedule()

    def release(self, event):
        if self.select_callback and self.origin and self.transform:
            self.pan(event)
            callback, box = self.select_callback, self.selection
            self.select()
            x, y, xx, yy = box
            if min(xx-x, yy-y) < 8:
                self.select(callback)
                return
            self.selection = floor(x), floor(y), ceil(xx), ceil(yy)
            self.mark(project_box(self.selection, *self.transform))
            callback(self.selection)
        elif self.ruler and self.pressed and self.transform:
            self.ruler.pick(*self.pressed)
        self.pressed = self.origin = None

    def zoom(self, factor, event=None):
        if self.origin and self.select_callback:
            return
        target = max(0.1, min(32, self.factor * factor))
        ratio = target / self.factor
        self.factor = target
        dx = event.x - self.winfo_width()/2 if event else 0
        dy = event.y - self.winfo_height()/2 if event else 0
        self.x = (self.x-dx)*ratio + dx
        self.y = (self.y-dy)*ratio + dy
        self.schedule()

    def draw(self):
        self.pending = None
        w, h = self.winfo_width(), self.winfo_height()
        if self.source is None or min(w, h) < 4:
            return
        iw, ih = self.source.size
        scale = min(w/iw, h/ih)*self.factor
        self.x = min(max(0, (iw*scale-w)/2), max(self.x, min(0, (w-iw*scale)/2)))
        self.y = min(max(0, (ih*scale-h)/2), max(self.y, min(0, (h-ih*scale)/2)))
        # 只重采样视口内的区域，避免在高倍缩放时分配整幅放大图。
        cx, cy = iw/2-self.x/scale, ih/2-self.y/scale
        box = (max(0, cx-w/scale/2), max(0, cy-h/scale/2),
               min(iw, cx+w/scale/2), min(ih, cy+h/scale/2))
        size = max(1, round((box[2]-box[0])*scale)), max(1, round((box[3]-box[1])*scale))
        image = self.source.resize(size, Image.Resampling.BICUBIC, box=box)
        self.photo = ImageTk.PhotoImage(image)
        self.delete("all")
        left, top = (w-size[0])//2, (h-size[1])//2
        self.create_image(left, top, image=self.photo, anchor="nw",tags="page")
        self.transform = box, (left, top, left+size[0], top+size[1])
        self.paper.redraw()
        if self.selection:
            self.mark(project_box(self.selection, *self.transform))
        if self.ruler:
            self.ruler.draw()
