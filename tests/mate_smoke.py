"""在 Xvfb 中点选真实 STEP 面，验证配合预览、修改、归档和撤销。"""
import copy
import os
from pathlib import Path
import shlex
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver, ROOT


def exercise(ui):
    docs = ROOT / "docs/示例"
    one, two = docs/"02-沉孔槽板.step", docs/"06-侧孔底座.step"
    originals = [p.read_bytes() for p in (one,two)]
    w = ui.app.start_layout(source=one)

    def idle():
        ui.wait(lambda:not w.busy)
        ui.wait(lambda:w.view.window)
        ui.pause(.1)

    def opened():
        w.controls["面配合"].invoke()
        d = w.modal
        assert d is not None, w.note.get()
        ui.wait(lambda:(d.moving.window and d.target.window) or d.moving.closed or d.target.closed)
        assert d.moving.window and d.target.window, (d.note.get(),d.moving.msg["text"],d.target.msg["text"])
        ui.pause(.2)
        return d

    def preview(d, success=True):
        before = (copy.deepcopy(w.parts),w.model,len(w.back))
        d.preview.invoke()
        ui.wait(lambda:not d.busy)
        ui.pause(.1)
        assert before == (w.parts,w.model,len(w.back))
        if success:
            assert not d.accept.instate(["disabled"]) and d.view.window, d.note.get()
        else:
            assert d.accept.instate(["disabled"]) and not d.view.window, d.note.get()

    idle()
    assert w.controls["面配合"].instate(["disabled"])
    w.add([two])
    idle()
    w.geometry("935x590+48+65")
    ui.pause(.2)
    assert all(b.winfo_ismapped() and b.winfo_width()>=b.winfo_reqwidth() for b in w.controls.values())
    ui.snap("mate-start")
    d = opened()
    assert d.grab_current()==d and d.kind()=="plane"
    assert d.target.faces[d.target.selected]["center"]==[0,0,16]
    assert d.moving.faces[d.moving.selected]["center"]==[0,0,0]
    ui.snap("mate-pick")
    # 真实点击俯视图中偏离中心的位置，确保本件底面换为顶面。
    picker=d.moving
    picker.actions["俯视"].invoke()
    ui.pause(.26)
    width, height = picker.canvas.winfo_width(), picker.canvas.winfo_height()
    ui.click(picker.window, width*.75, height*.5)
    assert picker.faces[picker.selected]["center"][2]==14, (picker.selected,d.note.get())
    picker.actions["仰视"].invoke()
    ui.pause(.22)
    ui.click(picker.window, width*.75, height*.5)
    assert picker.faces[picker.selected]["center"][2]==0, (picker.selected,d.note.get())
    d.distance.set("2")
    preview(d)
    assert d.report["components"][1]["shift"]==[0,0,18]
    stale = d.path
    d.distance.set("-1")
    assert not stale.exists() and d.accept.instate(["disabled"])
    d.distance.set("2")
    d.plus.invoke()
    assert d.kind()=="axis" and d.current==1
    ui.pause(.18)
    # 同轴使用孔口、圆柱面，也接受按列表编号选择。
    d.target.actions["俯视"].invoke()
    ui.pause(.25)
    target = d.target
    width,height = target.canvas.winfo_width(), target.canvas.winfo_height()
    factor = min(width/120,height/80)/1.14
    ui.click(target.window,width/2-40*factor,height/2+20*factor)
    assert target.faces[target.selected]["center"][:2]==[-40,-20],(target.selected,d.note.get())
    own = next((i for i,f in enumerate(picker.options) if f["center"]==[0,0,12]), None)
    picker.selector.current(own)
    picker.selector.event_generate("<<ComboboxSelected>>")
    ui.pause(.14)
    assert picker.faces[picker.selected]["center"]==[0,0,12]
    ui.snap("mate-bore")
    preview(d)
    assert d.report["components"][1]["shift"]==[-40,-20,18]
    ui.snap("mate-preview")
    n=len(w.back)
    d.accept.invoke()
    idle()
    assert len(w.back)==n+1 and w.modal is None
    assert w.report["components"][1]["shift"]==[-40,-20,18]
    assert all(f.instate(["readonly"]) for f in w.fields)
    assert w.controls["面配合"]["text"]=="编辑配合" and w.reset["text"]=="解除配合"
    assert "配合间距" in w.plan_hint.get()
    ui.snap("mate-applied")
    w.controls["替换原件"].invoke()
    assert w.modal is None and "解除配合" in w.note.get()
    print("双视窗点选顶面、底面和孔心，复合配合、陈旧预览保护、回读后确认通过")
    snapshot=copy.deepcopy(w.parts)
    w.undo()
    idle()
    assert "mates" not in w.parts[1]
    w.redo()
    idle()
    assert w.parts==snapshot
    d=opened()
    d.geometry("880x553+98+62")
    ui.pause(.14)
    d.tabs.current(1)
    d.tabs.event_generate("<<ComboboxSelected>>")
    ui.pause(.15)
    assert d.kind()=="axis"
    d.flip_button.invoke()
    preview(d,False)
    assert "冲突" in d.note.get()
    assert w.parts==snapshot
    d.flip_button.invoke()
    d.minus.invoke()
    assert d.kind()=="plane"
    ui.snap("mate-small")
    preview(d)
    assert d.report["components"][1]["shift"]==[-40,-20,18]
    d.preview.invoke()
    d.preview.invoke()
    d.cancel_btn.invoke()
    assert not d.busy and not d.path and d.accept.instate(["disabled"])
    d.close()
    assert w.modal is None and w.parts==snapshot and w.grab_current()==w
    print("冲突回退、编辑旧条件、撤销重做、中止预览和取消草稿通过")
    w.locate(0)
    w.offset[0].set("4")
    w.rotation[2].set("90")
    w.apply()
    idle()
    assert w.report["components"][1]["shift"]==[24,-40,18]
    w.locate(1)
    w.prompt.set("2 号的第 1 项配合改为 6 毫米")
    w.plan.invoke()
    idle()
    assert w.report["components"][1]["shift"]==[24,-40,22],w.note.get()
    result=copy.deepcopy(w.report)
    saved=ui.output/"配合装配.ffasm"
    with ui.export_to(saved):
        w.save()
    idle()
    assert w.parts==w.saved and saved.is_file(),w.note.get()
    w.close()
    w=ui.app.start_layout(project=saved)
    idle()
    assert w.report==result,w.note.get()
    w.locate(1)
    w.reset.invoke()
    idle()
    assert "mates" not in w.parts[1] and w.report["size"]==result["size"]
    assert w.report["components"][1]["shift"]==[24,-40,22]
    w.undo()
    idle()
    assert w.parts==w.saved
    w.close()
    assert originals==[p.read_bytes() for p in (one,two)]
    print("移动参照件后自动跟随、模拟 AI 改间距、保存重开、解除后不跳位和原件保护通过")


REPLIER = '''
import json,sys
req=sys.stdin.read()
assert "沉孔槽板" not in req and "侧孔底座" not in req and ".step" not in req
assert "2 号的第 1 项配合改为 6 毫米" in req
print(json.dumps({"updates":[{"index":2,"mate":1,"distance":6}]}))
'''

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        fixture=Path(tmp)/"offline.py"
        fixture.write_text(REPLIER)
        with patch.dict(os.environ,{"FORMA_AI_COMMAND":shlex.join([sys.executable,str(fixture)]),
                                    "CC_SWITCH_DB":str(Path(tmp)/"none.db")}):
            with Driver(tmp,sys.argv[1] if sys.argv[1:] else None) as ui:
                exercise(ui)
