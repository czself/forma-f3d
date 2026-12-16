"""仅在当前窗口内选择模型。密钥只传给运行中的生成进程。"""

from dataclasses import dataclass, field
import os
import tkinter as tk
from tkinter import ttk
from urllib.parse import urlsplit


SOURCES = {"cc-switch 供应商": "cc", "OpenAI 兼容接口": "openai", "本机 Ollama": "ollama"}
PROTOCOLS = {"Responses": "responses", "Chat Completions": "chat-completions"}
EFFORT = {"跟随模型": "auto", "低": "low", "中": "medium", "高": "high", "很高": "xhigh"}


def label_of(items, value):
    return next((key for key, item in items.items() if item == value), next(iter(items)))


@dataclass
class ModelSettings:
    source: str = "cc"
    provider: str = "0.15"
    model: str = "gpt-6.3-astra"
    protocol: str = "responses"
    effort: str = "high"
    endpoint: str = ""
    secret: str = field(default="", repr=False)

    @classmethod
    def initial(cls, provider):
        if os.getenv("FORMA_AI_SOURCE") == "openai":
            # OPENAI_API_KEY intentionally stays in the environment. Never prefill a password field.
            return cls("openai", provider, os.getenv("FORMA_AI_MODEL", ""),
                       os.getenv("FORMA_AI_PROTOCOL", "chat-completions"),
                       os.getenv("FORMA_AI_REASONING", "auto"),
                       os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"))
        return cls(provider=provider)

    def label(self):
        if os.getenv("FORMA_AI_COMMAND"):
            return "本地命令"
        model = "Astra 6.3" if self.model == "gpt-6.3-astra" else self.model
        if len(model)>20:
            model = model[:18]+"…"
        suffix = " " + label_of(EFFORT, self.effort) if self.effort != "auto" else ""
        return (self.provider+" · " if self.source == "cc" else "") + (model or "选择模型") + suffix

    def environment(self):
        env = dict(os.environ)
        if env.get("FORMA_AI_COMMAND"):
            env.pop("OPENAI_API_KEY", None)
            return env
        if not self.model.strip():
            raise ValueError("请先在“模型设置”填写模型名称。")
        env.update(FORMA_AI_MODEL=self.model, FORMA_AI_PROTOCOL=self.protocol, FORMA_AI_REASONING=self.effort)
        if self.source == "cc":
            if not self.provider:
                raise ValueError("请填写 cc-switch 中的供应商名称。")
            env.update(FORMA_CC_PROVIDER=self.provider, FORMA_AI_SOURCE="cc")
            env.pop("OPENAI_API_KEY", None)
            env.pop("OPENAI_BASE_URL", None)
        else:
            url = urlsplit(self.endpoint)
            if (url.scheme not in ("http", "https") or not url.hostname or url.username or url.password
                    or url.query or url.fragment or any(c.isspace() for c in self.endpoint)):
                raise ValueError("请填写有效的 HTTP 或 HTTPS 接口地址，密钥单独填写。")
            local = url.hostname in ("localhost", "127.0.0.1", "::1")
            if self.source == "ollama" and not local:
                raise ValueError("本机 Ollama 请使用 localhost 或 127.0.0.1 地址。")
            key = self.secret
            if local and not key:
                key = "local"
            if not key and os.getenv("FORMA_AI_SOURCE") == "openai" and (
                    self.endpoint == os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")):
                key = os.getenv("OPENAI_API_KEY")
            if not key:
                raise ValueError("请填写此接口的密钥。本窗口关闭后会清除。")
            env.update(FORMA_AI_SOURCE="openai", OPENAI_API_KEY=key, OPENAI_BASE_URL=self.endpoint)
        return env


def settings_dialog(app):
    if app.task:
        app.status.set("请等待当前任务完成后切换模型。")
        return None
    if os.getenv("FORMA_AI_COMMAND"):
        app.status.set("正在使用启动时设置的本地命令。请清除 FORMA_AI_COMMAND 后重启，切换网络模型。")
        return None
    current = app.model_settings
    window = tk.Toplevel(app)
    window.transient(app)
    window.title("模型设置")
    window.grab_set()
    form = ttk.Frame(window, padding=18)
    form.pack(fill="both", expand=True)
    form.columnconfigure(1,weight=1)
    ttk.Label(form, text="本窗口的 AI 模型", style="Heading.TLabel").grid(row=0,columnspan=2,sticky="w",pady=(0,8))
    source = tk.StringVar(value=label_of(SOURCES,current.source))
    provider = tk.StringVar(value=current.provider)
    model = tk.StringVar(value=current.model)
    protocol = tk.StringVar(value=label_of(PROTOCOLS,current.protocol))
    effort = tk.StringVar(value=label_of(EFFORT,current.effort))
    endpoint = tk.StringVar(value=current.endpoint)
    key = tk.StringVar()
    widgets = {}
    for i,(title,var,choices) in enumerate([
        ("来源",source,SOURCES),("供应商名称",provider,None),("接口地址",endpoint,None),
        ("接口密钥",key,None),("模型名称",model,None),("接口协议",protocol,PROTOCOLS),
        ("推理强度",effort,EFFORT),
    ],1):
        label = ttk.Label(form,text=title)
        label.grid(row=i,column=0,sticky="w",pady=5,padx=(0,16))
        if choices:
            entry = ttk.Combobox(form, textvariable=var, values=tuple(choices), state="readonly", width=30)
        else:
            entry = ttk.Entry(form, textvariable=var, show="●" if var is key else "", width=32)
        entry.grid(row=i,column=1,sticky="ew",pady=5)
        widgets[i] = (label,entry)
    tip = tk.StringVar()
    ttk.Label(form,textvariable=tip,foreground="#526783",wraplength=round(370*app.scale_ui)).grid(
        row=8,columnspan=2,sticky="w",pady=(8,12))
    bar=ttk.Frame(form)
    bar.grid(row=9,columnspan=2,sticky="ew")

    def show_fields(*_, reset=False):
        kind=SOURCES[source.get()]
        if reset:
            key.set("")
            if kind=="cc":
                provider.set("0.15")
                model.set("gpt-6.3-astra")
                protocol.set("Responses")
                effort.set("高")
                endpoint.set("")
            else:
                endpoint.set("http://127.0.0.1:11434/v1" if kind=="ollama" else "")
                model.set("")
                protocol.set("Chat Completions")
                effort.set("跟随模型")
        for row, visible in [(2,kind=="cc"),(3,kind!="cc"),(4,kind=="openai"),(6,kind!="ollama"),(7,kind!="ollama")]:
            for widget in widgets[row]:
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()
        if kind=="cc":
            tip.set("从 cc-switch 读取地址和密钥。只在此窗口生效，不更改原配置。")
        elif kind=="ollama":
            tip.set("填写本机已安装的模型名。文字建模可用文本模型，图片建模需要视觉模型。")
        else:
            tip.set("请输入含版本路径的地址。密钥只在当前窗口使用，切换地址需重新填写。")

    def save():
        secret=key.get().strip()
        if not secret and current.source==SOURCES[source.get()] and endpoint.get().strip()==current.endpoint:
            secret=current.secret
        settings=ModelSettings(SOURCES[source.get()],provider.get().strip(),model.get().strip(),
                               PROTOCOLS[protocol.get()],EFFORT[effort.get()],endpoint.get().strip(),secret)
        try:
            settings.environment()
        except ValueError as exc:
            tip.set(str(exc))
            return
        app.model_settings=settings
        app.ai.refresh()
        window.destroy()
        app.status.set("将使用 " + settings.label() + " 生成。")

    def reset():
        source.set("cc-switch 供应商")
        show_fields(reset=True)
    widgets[1][1].bind("<<ComboboxSelected>>",lambda e:show_fields(reset=True))
    endpoint.trace_add("write",lambda *_:key.set(""))
    ttk.Button(bar,text="恢复 Astra 6.3 高",command=reset,width=-7).pack(side="left")
    ttk.Button(bar,text="应用",command=save,style="Primary.TButton",width=-5).pack(side="right",padx=(5,0))
    ttk.Button(bar,text="取消",command=window.destroy,width=-5).pack(side="right")
    window.bind("<Escape>",lambda e:window.destroy())
    show_fields()
    return window
