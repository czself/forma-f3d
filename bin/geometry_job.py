"""Cancellable CAD jobs for a Tk dialog. No command strings or nested event loop."""
import json
import os
import signal
import subprocess
import tempfile
import time


class Job:
    """Run a child in its own process group. A closed dialog owns no child processes."""
    def __init__(self,owner,complete,failed):
        self.owner=owner
        self.complete=complete
        self.failed=failed
        self.proc=self.timer=self.out=self.err=None

    def run(self,args,data,*,timeout=110,env=None,cwd=None,online=False):
        if self.proc:
            raise ValueError("请等待当前操作完成。")
        if env is None:
            env=os.environ.copy()
            for key in ("OPENAI_API_KEY","FORMA_AI_COMMAND"):
                env.pop(key,None)
        self.deadline=time.monotonic()+timeout
        self.online=online
        try:
            self.out=tempfile.TemporaryFile()
            self.err=tempfile.TemporaryFile()
            with tempfile.TemporaryFile() as request:
                if data is not None:
                    request.write(json.dumps(data,ensure_ascii=False,allow_nan=False).encode())
                    request.seek(0)
                self.proc=subprocess.Popen(args,stdin=request,stdout=self.out,stderr=self.err,
                                           start_new_session=True,env=env,cwd=cwd)
            self.timer=self.owner.after(60,self.poll)
        except Exception:
            self.stop()
            raise

    def poll(self):
        self.timer=None
        code=self.proc.poll()
        if code is None:
            if time.monotonic()>self.deadline:
                self.stop()
                return self.failed("操作超时，已停止。请简化模型或稍后重试。")
            self.timer=self.owner.after(75,self.poll)
            return
        try:
            output=self.err if code else self.out
            output.seek(0)
            text=output.read(8*1024*1024).decode("utf-8",errors="replace").strip()
        finally:
            self.stop()
        if code and self.online:
            return self.failed("AI 未能给出有效方案，请检查模型配置，或明确指定方向和尺寸。")
        if code:
            return self.failed(text.splitlines()[-1][:140] if code>0 and text else "几何检查失败。")
        try:
            self.complete(text)
        except (KeyError,OSError,ValueError,TypeError,IndexError,RecursionError) as exc:
            self.failed("无法使用该方案。"+str(exc)[:120])

    def stop(self):
        if self.timer:
            self.owner.after_cancel(self.timer)
            self.timer=None
        if self.proc:
            if self.proc.poll() is None:
                try:
                    os.killpg(self.proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.proc.wait()
            self.proc=None
        for stream in (self.out,self.err):
            if stream:
                stream.close()
        self.out=self.err=None

