"""独立 AI 夹具。验证核对、局部修改草稿、预览和用户确认后提问，绝不调用真实模型。"""
import os
import sys
import tempfile
import shlex
from pathlib import Path
from unittest.mock import patch
from ui_driver import Driver

RESPONDER=r'''
from pathlib import Path
import json,sys
q=json.load(sys.stdin)
p=q["prompt"]
if "看图助手" in p:
    assert "本机 STEP 几何测量数据" in p and "仅供测试的说明" not in p
    assert "本机测得的结果" in p
    print("收到几何摘要。原件保持不变。")
else:
    print(Path("examples/plate.fpart").read_text())
'''


def exercise(ui):
    app=ui.app
    app.new_ai()
    requirement="仅供测试的说明。板长 120、宽 80、厚 16 毫米，四个直径 10 的通孔。"
    result=ui.prompt(requirement,keyboard=True)
    assert app.drafts[result][0]==requirement
    assert not any(requirement.encode() in p.read_bytes() for p in result.iterdir() if p.is_file())
    ui.button("核对结果")
    dialog=app.review
    assert [r.label for r in dialog.discrepancies]==["板厚"]
    assert len([r for r in dialog.rows if r.state=="相符"])==4,dialog.rows
    with ui.export_to(ui.output/"核对.csv"):
        dialog.export.invoke()
    assert "仅供测试的说明" not in (ui.output/"核对.csv").read_text(encoding="utf-8-sig")
    ui.snap("100-核对生成结果")
    dialog.fix.invoke()
    assert app.result==result and "16 mm" in app.prompt.get("1.0","end") and not app.task
    assert app.ai.use_base.get()
    app.ai.clear_prompt()
    ui.button("核对结果")
    app.review.ask.invoke()
    ui.wait(lambda:app.reader)
    reader=app.reader
    question=reader.query.get("1.0","end")
    assert "仅供测试的说明" not in question and "本机测得的结果" in question
    assert not app.task
    reader.submit()
    ui.idle()
    assert reader.history and "收到几何摘要" in reader.text.get("1.0","end")
    reader.close()
    ui.view()
    ui.button("核对结果")
    app.review.include.set(True)
    app.review.ask.invoke()
    ui.wait(lambda:app.reader)
    assert requirement in app.reader.query.get("1.0","end") and not app.task
    app.reader.close()
    ui.view()
    print("本机自动核对、真实尺寸差异、修改草稿、按需附原要求、确认后发送模拟问答通过")
    second=ui.prompt("外形尺寸 120×80×12 毫米")
    assert app.drafts[second][1]
    ui.button("核对结果")
    assert "体积变化" in app.review.overview
    assert not app.review.discrepancies
    app.review.destroy()
    app.open_design(result)
    ui.view()
    ui.button("核对结果")
    assert app.review.text==requirement
    app.review.destroy()
    print("核对上一版外形体积与生成要求按版本隔离通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        fixture=Path(temp)/"模拟.py"
        fixture.write_text(RESPONDER)
        with patch.dict(os.environ,{"FORMA_AI_COMMAND":shlex.join([sys.executable,str(fixture)]),
                                    "CC_SWITCH_DB":str(Path(temp)/"absent.db")}):
            with Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
                exercise(ui)
