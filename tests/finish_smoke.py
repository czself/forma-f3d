"""Face finishing in generated and imported solids, using only empty generic boxes."""
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from ui_driver import Driver
from step_features import StepFeatures
from feature_tools import Preview
from feature_smoke import set_text
from part import Part
from step_design import native


def form(ui,dialog,kind,face,size,value):
    for item,text in (("特征",kind),("方向",face)):
        combo=dialog.fields_selector[item]
        combo.set(text)
        combo.event_generate("<<ComboboxSelected>>")
        ui.pause(.06)
    assert set(dialog.entries)=={"plane",size}
    set_text(dialog.entries[size],value)
    dialog.form.apply.invoke()
    ui.pause(.08)
    assert not dialog.form.winfo_exists()
    assert dialog.repeat_btn.instate(["disabled"])


def exercise(ui):
    app=ui.app
    path=ui.output/"原箱.step"
    part=Part(width=100,height=70,depth=14,corner=0,edge=0)
    native("part",path,part.dumps())
    old=path.read_bytes()
    app.load(path)
    ui.view()
    ui.button("添加特征")
    ui.wait(lambda:any(isinstance(w,StepFeatures) for w in app.winfo_children()))
    dialog=next(w for w in app.winfo_children() if isinstance(w,StepFeatures))
    ui.pause(.15)
    form(ui,dialog,"抽壳","顶面","thickness",2)
    dialog.edit(new=True)
    form(ui,dialog,"外缘圆角","底面","radius",1)
    dialog.edit(new=True)
    form(ui,dialog,"外缘倒角","顶面","distance",.5)
    dialog.undo()
    assert len(dialog.operations)==2
    dialog.redo()
    assert len(dialog.operations)==3
    view=Preview(dialog)
    ui.wait(lambda:view.proc is None)
    assert view.image,view.status.get()
    ui.snap("104-抽壳预览")
    view.close()
    dialog.commit()
    ui.view()
    result=app.result
    assert result and app.ai_step and app.ai_step.is_file() and old==path.read_bytes()
    volume=native("inspect",app.ai_step)["metrics"]["volume"]
    assert 21000<volume<21968,volume
    ui.snap("105-抽壳模型")
    archive=ui.output/"收纳盒.ff3d"
    with ui.export_to(archive):
        app.save()
    app.load(archive)
    ui.view()
    edit=app.step_actions()
    assert edit and [op["type"] for op in edit.operations]==["shell","fillet","chamfer"]
    edit.refresh(1)
    edit.toggle()
    edit.refresh(2)
    edit.toggle()
    edit.commit()
    ui.view()
    assert native("inspect",app.ai_step)["metrics"]["volume"]==21968
    assert old==path.read_bytes() and archive.is_file()
    print("抽壳、端面外缘圆角、倒角、预览、撤销、保存、重开与停用重算通过")
    app.new_ai()
    dest=ui.prompt("做一个长100宽70高14毫米的开口收纳盒，壁厚2毫米。")
    assert native("inspect",app.ai_step)["metrics"]["volume"]==21968
    after=ui.prompt("刚才的抽壳厚度调整到3。")
    assert dest!=after
    assert native("inspect",app.ai_step)["metrics"]["volume"]==100*70*14-94*64*11
    assert json.loads((after/"operations.json").read_text())["operations"][0]["thickness"]==3
    print("模拟 AI 直接生成带抽壳收纳盒，追问厚度后保留原特征重放通过")


REPLIER=r'''
import json,sys
q=json.load(sys.stdin)["prompt"]
assert "shell" in q and "thickness" in q
if "existingFeatures" in q and "调整到3" in q:
    print(json.dumps({"updates":[{"index":1,"set":{"thickness":3}}],"operations":[]}))
else:
    print(json.dumps({"stock":{"profile":"rectangle","width":100,"height":70,"depth":14,"corner":0,"edge":0,
          "holes":[]},"operations":[{"type":"shell","face":"+Z","thickness":2}]}))
'''


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        fixture=Path(tmp)/"offline.py"
        fixture.write_text(REPLIER)
        with patch.dict(os.environ,{"FORMA_AI_COMMAND":shlex.join([sys.executable,str(fixture)]),
                                    "CC_SWITCH_DB":str(Path(tmp)/"none.db")}):
            with Driver(tmp,sys.argv[1] if sys.argv[1:] else None) as ui:
                exercise(ui)
