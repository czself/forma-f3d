"""按当前视区重绘 PDF。不将放大的整页驻留内存。"""

from pathlib import Path
import math
import os
import subprocess
import tempfile
import time
from PIL import Image,ImageTk


def crop_parameters(iw,ih,box,size,limit=4300,maximum=48000):
    """Poppler interprets crop coordinates after scaling. Match the original page aspect."""
    width,height=size
    x,y,x1,y1=box
    scale=max(width/(x1-x),height/(y1-y))
    if scale<=1.04:
        return None
    scale=min(scale*1.15,limit/max(x1-x,y1-y),maximum/max(iw,ih))
    if scale<=1:
        return None
    left,top=math.floor(x*scale),math.floor(y*scale)
    right,bottom=math.ceil(x1*scale),math.ceil(y1*scale)
    return round(iw*scale),round(ih*scale),left,top,right-left,bottom-top


def command(path,page,params):
    sw,sh,x,y,w,h=params
    # PDF 可有 /Rotate。视口坐标按旋转后的预览定义，保持分轴尺寸一致。
    return ["pdftoppm","-scale-dimension-before-rotation","-scale-to-x",str(sw),"-scale-to-y",str(sh),
            "-x",str(x),"-y",str(y),"-W",str(w),"-H",str(h),"-singlefile",
            "-f",str(page),"-l",str(page),str(path)]


def stamp(path):
    s=path.stat()
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def env():
    return {k:v for k,v in os.environ.items() if k not in ("OPENAI_API_KEY","FORMA_AI_COMMAND")}


class Paper:
    def __init__(self,picture):
        self.pic=picture
        self.page=self.path=self.stamp=None
        self.timer=self.child=self.handle=None
        self.ready=False
        self.processed=None
        self.matches=[]
        self.index=0
        self.region_child=self.region_id=self.region_stream=None

    def open(self,path,page):
        self.clear()
        try:
            self.stamp=stamp(path)
        except OSError:
            return
        self.page,self.path=page,Path(path)
        self.pic.schedule()

    def stop(self):
        if self.timer:
            self.pic.after_cancel(self.timer)
            self.timer=None
        if self.child:
            if self.child.poll() is None:
                self.child.kill()
            self.child.wait()
            self.child=None
        if self.handle:
            self.handle.close()
            self.handle=None

    def cancel_region(self):
        if self.region_id:
            self.pic.after_cancel(self.region_id)
            self.region_id=None
        if self.region_child:
            if self.region_child.poll() is None:
                self.region_child.kill()
            self.region_child.wait()
            self.region_child=None
        if self.region_stream:
            self.region_stream.close()
            self.region_stream=None

    def region(self,box,ready):
        """Render only the user-selected rectangle. Inward rounding avoids including adjacent text."""
        self.cancel_region()
        if not self.path:
            return False
        iw,ih=self.pic.source.size
        x,y,r,b=box
        w,h=r-x,b-y
        if min(w,h)<1 or x<0 or y<0 or r>iw or b>ih:
            return False
        factor=min(2048/max(w,h),48000/max(iw,ih))
        if factor<=1.1:
            return False
        sw,sh=round(iw*factor),round(ih*factor)
        left,top=math.ceil(x*sw/iw),math.ceil(y*sh/ih)
        params=(sw,sh,left,top,math.floor(r*sw/iw)-left,math.floor(b*sh/ih)-top)
        try:
            if stamp(self.path)!=self.stamp:
                return False
            self.region_stream=tempfile.TemporaryFile()
            self.region_child=subprocess.Popen(command(self.path,self.page,params),stdin=subprocess.DEVNULL,
                              stdout=self.region_stream,stderr=subprocess.DEVNULL,env=env())
        except OSError:
            self.cancel_region()
            return False
        began=time.monotonic()
        def poll():
            self.region_id=None
            if self.region_child.poll() is None and time.monotonic()-began<18 and self.region_stream.tell()<20*1024*1024:
                self.region_id=self.pic.after(45,poll)
                return
            crop=None
            try:
                if (self.region_child.returncode==0 and self.region_stream.tell()<20*1024*1024
                        and stamp(self.path)==self.stamp):
                    self.region_stream.seek(0)
                    with Image.open(self.region_stream) as image:
                        if image.size==params[-2:]:
                            crop=image.convert("RGB")
            except (OSError,ValueError,Image.DecompressionBombError):
                pass
            finally:
                self.cancel_region()
            ready(crop)
        self.region_id=self.pic.after(30,poll)
        return True

    def clear(self):
        self.cancel_region()
        self.stop()
        self.path=self.stamp=None
        self.matches=[]
        self.processed=None
        self.ready=False

    def redraw(self):
        self.stop()
        self.ready=False
        pic=self.pic
        if not self.path or not pic.transform or not pic.winfo_ismapped():
            return
        self.draw_marks()
        box,screen=pic.transform
        size=(screen[2]-screen[0],screen[3]-screen[1])
        params=crop_parameters(*pic.source.size,box,size)
        if params:
            self.timer=pic.after(140,lambda:self.start(params,size))

    def start(self,params,size):
        self.timer=None
        try:
            if not self.path or not self.pic.winfo_ismapped() or stamp(self.path)!=self.stamp:
                return
            self.handle=tempfile.TemporaryFile()
            self.child=subprocess.Popen(command(self.path,self.page,params),stdin=subprocess.DEVNULL,
                                      stdout=self.handle,stderr=subprocess.DEVNULL,env=env())
            self.params=params
            self.size=size
            self.began=time.monotonic()
            self.timer=self.pic.after(38,self.poll)
        except OSError:
            self.stop()

    def poll(self):
        self.timer=None
        if self.child.poll() is None:
            if time.monotonic()-self.began>19 or self.handle.tell()>65*1024*1024:
                self.stop()
                return
            self.timer=self.pic.after(45,self.poll)
            return
        try:
            if (self.child.returncode or not self.pic.winfo_ismapped() or self.handle.tell()>65*1024*1024
                    or stamp(self.path)!=self.stamp or self.pic.pending):
                return
            self.handle.seek(0)
            with Image.open(self.handle) as image:
                if any(abs(a-b)>2 for a,b in zip(image.size,self.params[-2:])):
                    return
                photo=ImageTk.PhotoImage(image.resize(self.size,Image.Resampling.LANCZOS))
            self.pic.itemconfigure("page",image=photo)
            self.pic.photo=photo
            self.processed=self.params
            self.ready=True
        except (OSError,ValueError,Image.DecompressionBombError):
            pass
        finally:
            self.stop()

    def draw_marks(self):
        pic=self.pic
        pic.delete("match")
        if not self.matches or not pic.transform:
            return
        box,screen=pic.transform
        sx=(screen[2]-screen[0])/(box[2]-box[0])
        sy=(screen[3]-screen[1])/(box[3]-box[1])
        for i,(_,rect) in enumerate(self.matches):
            x,y,x1,y1=rect
            if not (box[0]<x1 and box[1]<y1 and box[2]>x and box[3]>y):
                continue
            pic.create_rectangle(screen[0]+sx*(x-box[0])-3,screen[1]+sy*(y-box[1])-3,
               screen[0]+sx*(x1-box[0])+3,screen[1]+sy*(y1-box[1])+3,outline="#ed630d" if i==self.index else "#d89a08",
               width=3 if i==self.index else 1,tags="match")

    def locate(self,index,available=None):
        self.index=index
        pic=self.pic
        _,(x,y,x1,y1)=self.matches[index]
        iw,ih=pic.source.size
        w,h=pic.winfo_width(),pic.winfo_height()
        base=min(w/iw,h/ih)
        content=max(w*.42,min(available or w,w))
        # 竖排文字和旋转过的纸张会把一整行排在高度方向。
        fit_w,fit_h=(.15,.70) if y1-y>1.4*(x1-x) else (.74,.15)
        pic.factor=min(12,max(1,min(fit_w*content/max(1,x1-x),fit_h*h/max(1,y1-y))/base))
        pic.x=(iw-x-x1)*base*pic.factor/2 + (content-w)/2
        pic.y=(ih-y-y1)*base*pic.factor/2
        pic.schedule()
