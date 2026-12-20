"""非阻塞发送显示命令，接收装配点选与截图。"""
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

BIN=Path(__file__).resolve().parent


class MeshChannel:
    def init_channel(self):
        self.proc=self.timer=self.resize_id=self.window=None
        self.sender=None
        self.pending=bytearray()
        self.waiting={}
        self.buffer=b""
        self.closed=False
        self.version=0
        self.views=None
        self.numbering=None
        self.box_mode=False

    def launch(self,worker="mesh_view.py"):
        env=os.environ.copy()
        for key in ("OPENAI_API_KEY","FORMA_AI_COMMAND"):
            env.pop(key,None)
        self.log=tempfile.TemporaryFile()
        try:
            self.proc=subprocess.Popen(["/usr/bin/python3","-u",BIN/worker,str(self.canvas.winfo_id()),
                    str(max(60,self.canvas.winfo_width())),str(max(60,self.canvas.winfo_height())),
                    str(self.app.scale_ui),self.path,self.root],
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,start_new_session=True,env=env)
            os.set_blocking(self.proc.stdout.fileno(),False)
            os.set_blocking(self.proc.stdin.fileno(),False)
        except OSError:
            self.fail("无法连接装配窗口。请检查 Python 和 VTK。")
            return
        self.deadline=time.monotonic()+90
        self.timer=self.after(40,self.poll)

    def init_views(self,source,mode):
        from view_state_panel import NamedViews
        self.views=NamedViews(self,source,mode)

    def box_select(self):
        if not self.window or self.app.reader:
            self.app.status.set("请等待部件就绪或先退出问答。")
            return
        if getattr(self,"measuring",False):
            self.set_measure(False)
        self.send("box",not self.box_mode)

    def selection_event(self,data):
        """Translate VTK IDs to the list's indices, leaving persistent selections intact on right click."""
        if "warning" in data:
            self.app.status.set(data["warning"])
            return True
        if "boxMode" in data:
            self.box_mode=bool(data["boxMode"])
            self.app.status.set("左键拖框选择可见表面    Ctrl 追加    Esc 退出" if self.box_mode else
                                "已退出框选    Shift 拖框可再次选择")
            return True
        if "boxIds" not in data and "context" not in data:
            return False
        if self.app.reader or self.app.task or self.app.grab_current():
            return True
        step=hasattr(self,"panel")
        parent=self.panel if step else self
        prior=parent.selection() if step else self.selected
        def choose(ids):
            if step:
                rows=list(map(str,sorted(ids)))
                parent.tree.selection_set(rows)
                if rows:
                    parent.tree.see(rows[0])
                    parent.tree.focus(rows[0])
                parent.selected()
            else:
                self.set_selection(ids)
        if "boxIds" in data:
            hit={k+int(step) for k in data["boxIds"] if type(k) is int}&parent.visible
            result=hit|prior if data.get("add") else hit
            choose(result)
            self.app.status.set(f"框内可见 {len(hit)} 件    已选 {len(result)} 件    右键打开操作菜单")
            return True
        key=data["context"]
        if type(key) is int:
            ident=key+int(step)
            if ident in parent.visible and ident not in prior:
                choose({ident})
        x=self.canvas.winfo_rootx()+data["x"]
        y=self.canvas.winfo_rooty()+data["y"]
        self.app.status.set("已选 "+str(len(parent.selection() if step else self.selected))+" 件    选择右键操作或按 Esc 返回")
        self.after_idle(lambda:parent.menu(at=(x,y)) if not self.closed and self.window else None)
        return True

    def resize(self,event=None):
        if self.closed:
            return
        if self.resize_id:
            self.after_cancel(self.resize_id)
        self.resize_id=self.after(70,self.sync_size)

    def sync_size(self):
        self.resize_id=None
        if self.window and not self.closed:
            self.send("size",max(50,self.canvas.winfo_width()),max(50,self.canvas.winfo_height()))

    def send(self,*command):
        if not self.proc or self.closed or not self.window:
            return
        data=json.dumps(command,separators=(",",":"),allow_nan=False).encode()+b"\n"
        if len(data)+len(self.pending)>2*1024*1024:
            self.fail("三维窗口长时间没有响应，请返回后重试。")
            return
        self.pending.extend(data)
        if not self.sender:
            self.write()

    def write(self):
        self.sender=None
        if self.closed or not self.proc:
            return
        try:
            while self.pending:
                n=os.write(self.proc.stdin.fileno(),self.pending)
                if not n:
                    raise OSError("窗口已退出")
                del self.pending[:n]
        except BlockingIOError:
            self.sender=self.after(20,self.write)
        except OSError:
            self.fail("三维窗口已退出。可返回普通看图模式。")

    def poll(self):
        self.timer=None
        if self.closed or not self.proc:
            return
        try:
            for _ in range(8):
                try:
                    chunk=os.read(self.proc.stdout.fileno(),65536)
                except BlockingIOError:
                    break
                if not chunk:
                    self.fail("装配窗口没有响应。可返回普通看图模式。")
                    return
                self.buffer+=chunk
                if len(self.buffer)>1024*1024:
                    raise ValueError("装配窗口数据过长")
                while b"\n" in self.buffer:
                    line,self.buffer=self.buffer.split(b"\n",1)
                    # Some OpenGL drivers write a diagnostic on standard output.
                    if line.startswith(b"{"):
                        event=json.loads(line)
                        if "numbered" in event:
                            if self.numbering:
                                self.numbering.received(event)
                            continue
                        if self.views and self.selection_event(event):
                            continue
                        if not self.views or not self.views.received(event):
                            self.received(event)
                    if self.closed or not self.proc:
                        return
            if not self.window and time.monotonic()>self.deadline:
                self.fail("装配视图准备超时。请返回普通看图模式。")
                return
        except (OSError,ValueError,TypeError,KeyError):
            self.fail("无法读取装配视图，请返回看图后重试。")
            return
        if not self.closed and self.proc:
            self.timer=self.after(38,self.poll)

    def numbered(self):
        if self.closed or not self.window or self.waiting or self.app.task or self.app.reader:
            self.app.status.set("请先完成当前操作，等待部件视图就绪。")
            return
        if getattr(self,"measuring",False):
            self.app.status.set("请先结束测量，再生成装配编号图。")
            return
        if self.numbering:
            self.numbering.lift()
        else:
            from callout_panel import Numbered
            self.numbering=Numbered(self)
        return self.numbering

    def capture(self,action):
        if self.closed or not self.window or self.waiting or self.app.task:
            self.app.status.set("请等当前操作完成后再取图。")
            return
        if self.app.reader and action!="save":
            self.app.reader.close()
        name=str(time.monotonic_ns())
        timeout=self.after(30000,lambda:self.captured(name,False))
        self.waiting[name]=(action,timeout)
        self.app.status.set("正在获取当前模型画面…")
        self.send("capture",name)

    def captured(self,name,ok):
        if name not in self.waiting:
            return
        action,timer=self.waiting.pop(name)
        self.after_cancel(timer)
        path=self.root/(name+".png")
        if not ok or not path.is_file():
            self.app.status.set("本次取图未完成，请重试。")
            return
        if action=="save":
            self.app.save_screenshot(path)
            return
        if self.app.task or self.app.reader or self.closed:
            return
        try:
            target=Path(self.app.reference_dir.name)/("部件视图-"+name+".png")
            path.rename(target)
        except OSError:
            self.app.status.set("临时图片保存失败，请检查磁盘空间。")
            return
        if action=="mark":
            return self.app.markup_view(image=target)
        self.app.ask_drawing(images=[target],snapshot=self.path)
        self.app.status.set(("已截取所选零件。" if action=="selected" else "已截取当前画面。")+
                            "点“提问”才会发送图片，原装配文件保留在本机。")

    def stop(self):
        if self.numbering:
            self.numbering.close()
        if self.views:
            self.views.shutdown()
        for name in ("timer","sender","resize_id","filter_id","_drag_timer","idle_id"):
            task=getattr(self,name,None)
            if task:
                self.after_cancel(task)
                setattr(self,name,None)
        for _,timer in self.waiting.values():
            self.after_cancel(timer)
        self.waiting.clear()
        self.window=None
        proc,self.proc=self.proc,None
        if proc:
            if proc.poll() is None:
                try:
                    os.write(proc.stdin.fileno(),b'["quit"]\n')
                except OSError:
                    pass
                proc.stdin.close()
                try:
                    proc.wait(timeout=.45)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
            proc.stdout.close()
            proc.stdin.close()
        if getattr(self,"log",None):
            self.log.close()
            self.log=None

