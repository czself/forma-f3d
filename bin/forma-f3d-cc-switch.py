#!/usr/bin/env python3
"""从 cc-switch 只读加载指定或当前 Codex 供应商。"""

import json
import os
import sqlite3
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit


def provider():
    path = Path(os.getenv("CC_SWITCH_DB", "~/.cc-switch/cc-switch.db")).expanduser()
    name = os.getenv("FORMA_CC_PROVIDER")
    try:
        with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True) as db:
            query = "SELECT settings_config FROM providers WHERE app_type='codex' AND "
            if name:
                rows = db.execute(query + "name=?", (name,)).fetchall()
            else:
                rows = db.execute(query + "is_current=1").fetchall()
        if len(rows) != 1:
            raise SystemExit("请在 cc-switch 中检查指定的 Codex 供应商是否存在且名称唯一。")
        settings = json.loads(rows[0][0])
        config = tomllib.loads(settings["config"])
        endpoint = config["model_providers"][config["model_provider"]]["base_url"]
        key = settings["auth"]["OPENAI_API_KEY"]
        if not key or urlsplit(endpoint).scheme not in ("http", "https"):
            raise ValueError
    except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError):
        raise SystemExit("无法读取 cc-switch 供应商，请检查其接口地址和密钥。") from None
    return endpoint, key


if __name__ == "__main__":
    env = os.environ.copy()
    layout = sys.argv[1:] == ["ask-layout"]
    sheet = sys.argv[1:] == ["ask-sheet"]
    ai_request = layout or sheet or sys.argv[1:2]==["ask"] or any(arg.split("=", 1)[0] in ("--image", "--prompt", "--prompt-file")
                     for arg in sys.argv[1:])
    if ai_request and not env.get("FORMA_AI_COMMAND"):
        endpoint, key = provider()
        env.update(OPENAI_API_KEY=key, OPENAI_BASE_URL=endpoint,
                   FORMA_AI_MODEL=env.get("FORMA_AI_MODEL") or "gpt-6.3-astra",
                   FORMA_AI_PROTOCOL=env.get("FORMA_AI_PROTOCOL") or "responses",
                   FORMA_AI_REASONING=env.get("FORMA_AI_REASONING") or "high")
    script = Path(__file__).with_name("layout-ai.mjs" if layout else "sheet-ai.mjs" if sheet else "forma-f3d.mjs")
    os.execvpe("node", ["node", str(script), *([] if layout or sheet else sys.argv[1:])], env)
