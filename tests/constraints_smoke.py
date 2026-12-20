"""真实编辑、保存、打开、重建和带约束的模型修改。"""
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver
from sketch_relations import LABELS
from part import Part


def exercise(ui,work):
    app=ui.app
    app.show_sketch()
    panel=app.design
    start=panel.part
    panel.select(0)
    dlg=panel.relations()
    ui.pause(.15)
    for ids,kind in [([0],"left"),([0],"bottom"),([0,1],"mirror_x"),([0,2],"mirror_y"),
                     ([2,3],"mirror_x"),([0,1,2,3],"diameter")]:
        dlg.holes.selection_set(*map(str,ids))
        ui.pause(.1)
        dlg.kind.set(LABELS[kind])
        dlg.update_kind()
        dlg.apply()
        ui.pause(.07)
        assert panel.part.constraints[-1]["kind"]==kind,dlg.note.get()
    ui.snap("166-约束编辑")
    dlg.accept()
    ui.pause(.08)
    linked=panel.part
    assert len(linked.constraints)==6
    panel.undo()
    assert panel.part==start
    panel.redo()
    panel.select(None)
    panel.entries["width"].delete(0,"end")
    panel.entries["width"].insert(0,"160")
    assert panel.apply()
    assert [h.x for h in panel.part.holes]==[-60,60,-60,60]
    panel.select(0)
    ui.snap("167-四孔联动")
    dlg=panel.relations()
    dlg.rules.selection_set("0")
    ui.pause(.1)
    dlg.value.set("25")
    dlg.apply()
    assert panel.part.holes[0].x==-55
    dlg.cancel()
    assert panel.part.holes[0].x==-60
    dlg=panel.sizes()
    dlg.fields["name"].set("短板")
    dlg.fields["width"].set("100")
    dlg.fields["depth"].set("6")
    assert dlg.apply(True),dlg.note.get()
    assert [h.x for h in dlg.part.holes]==[-30,30,-30,30]
    dlg.fields["width"].set("20")
    assert not dlg.apply()
    dlg.fields["width"].set("100")
    dlg.show()
    ui.pause(.12)
    ui.snap("170-尺寸配置")
    dlg.export(work)
    ui.wait(lambda:not dlg.job.proc)
    bundle=next(work.glob("尺寸配置-*"),None)
    assert bundle and len(list(bundle.iterdir()))==9,dlg.note.get()
    assert len(list(bundle.glob("*.step")))==2
    dlg.table.selection_set(next(str(i) for i,p in enumerate(dlg.rows) if p["name"]=="默认"))
    ui.pause(.12)
    assert dlg.part.width==160 and dlg.part.active=="默认"
    dlg.accept()
    assert panel.part.select_config("短板").width==100
    project=work/"四孔板.fpart"
    with ui.export_to(project):
        app.save()
    assert Part.loads(project.read_text())==panel.part
    panel.rebuild()
    ui.view()
    assert app.file.with_suffix(".step").is_file()
    app.load(project)
    ui.pause(.25)
    assert panel.part.constraints==linked.constraints
    # Simulate the model changing only the plate size. The local solver repositions constrained holes.
    suggestion=json.loads(project.read_text())
    for key in ("active","configurations","constraints"):
        del suggestion[key]
    suggestion["width"]=180
    reply=work/"draft.json"
    reply.write_text(json.dumps(suggestion))
    with patch.dict(os.environ,FORMA_AI_COMMAND="cat "+shlex.quote(str(reply))):
        app.ask_part_ai()
        ui.prompt("板长改为180，保留所有孔位约束")
        ui.idle()
        assert app.ai_part and app.ai_part.width==180,app.status.get()
        assert app.ai_part.constraints==linked.constraints
        assert app.ai_part.select_config("短板").width==100
        assert [h.x for h in app.ai_part.holes]==[-70,70,-70,70]
    print("约束选择、联动、修改、取消、撤销重做、草图重开、重建和 AI 改尺寸通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as f,Driver(f,sys.argv[1] if len(sys.argv)>1 else None) as ui:
        exercise(ui,Path(f))
