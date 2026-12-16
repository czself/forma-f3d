"""Place two independent rectangular STEP parts and exercise the saved project."""
import os
import shlex
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from ui_driver import Driver
from part import Part
from step_design import native


def exercise(ui):
    a = ui.app
    base, top = ui.output/"测试底板.step", ui.output/"临时盖板.stp"
    for path,values in ((base,(120,84,8)),(top,(58,32,20))):
        w,h,d=values
        native("part",path,Part(width=w,height=h,depth=d,corner=0,edge=0).dumps())
    old = [p.read_bytes() for p in (base,top)]
    a.load(base)
    ui.view()
    ui.button("加入装配")
    dlg = a.layout
    def idle():
        ui.wait(lambda:not dlg.busy)
        ui.pause(.09)
    idle()
    assert len(dlg.parts)==1, dlg.note.get()
    ui.wait(lambda:dlg.view.window)
    with patch("layout_panel.filedialog.askopenfilenames",return_value=(str(top),)):
        dlg.controls["＋ 添加 STEP"].invoke()
    idle()
    assert len(dlg.parts)==2 and dlg.selected==1,dlg.note.get()
    dlg.snap[2].invoke()
    idle()
    assert dlg.report["size"]==[120,84,28],dlg.report
    dlg.rotation[2].set("90")
    dlg.offset[2].set("4")
    dlg.apply_btn.invoke()
    idle()
    assert dlg.report["size"]==[120,84,32] and dlg.report["components"][1]["size"]==[32,58,20]
    dlg.controls["检查装配"].invoke()
    idle()
    assert dlg.scan_result["complete"] and not dlg.scan_result["pairs"]
    dlg.check_window.event_generate("<Escape>")
    ui.pause(.09)
    if dlg.check_window.winfo_exists():
        dlg.check_window.destroy()
        dlg.grab_set()
    dlg.offset[2].set("-2")
    dlg.apply()
    idle()
    dlg.inspect()
    idle()
    assert dlg.scan_result["pairs"][0]["status"]=="overlap",dlg.scan_result
    ui.snap("106-装配检查")
    dlg.check_window.destroy()
    dlg.grab_set()
    dlg.undo()
    idle()
    assert dlg.report["size"]==[120,84,32]
    dlg.redo()
    idle()
    assert dlg.report["size"]==[120,84,26]
    dlg.prompt.set("把 2 号和 1 号的竖直间隔改成 6 毫米")
    dlg.plan.invoke()
    idle()
    assert dlg.report["size"]==[120,84,34],dlg.note.get()
    dlg.controls["复制实例"].invoke()
    idle()
    assert len(dlg.parts)==3 and dlg.parts[-1]["asset"]==dlg.parts[1]["asset"]
    dlg.list.selection_set("1")
    ui.pause(.08)
    dlg.remove()
    idle()
    assert "参照" in dlg.note.get() and len(dlg.parts)==3,dlg.note.get()
    dlg.undo()
    idle()
    assert dlg.selected==1 and len(dlg.parts)==2
    dlg.offset[0].set("nan")
    dlg.apply_btn.invoke()
    assert "有效" in dlg.note.get() and dlg.report["size"]==[120,84,34]
    dlg.discard.invoke()
    ui.wait(lambda:dlg.view.window)
    ui.snap("107-装配设计")
    out = ui.output/"布置.ffasm"
    step = ui.output/"装配.step"
    with patch("layout_panel.filedialog.asksaveasfilename",return_value=str(out)):
        dlg.controls["保存装配"].invoke()
    idle()
    assert out.is_file() and dlg.saved==dlg.parts,dlg.note.get()
    dlg.close()
    assert old==[p.read_bytes() for p in (base,top)]
    top.rename(top.with_suffix(".moved"))
    a.load(out)
    dlg=a.layout
    idle()
    assert dlg.parts==dlg.saved and len(dlg.parts)==2 and not dlg.back,dlg.note.get()
    assert dlg.report["size"]==[120,84,34]
    with patch("layout_panel.filedialog.asksaveasfilename",return_value=str(step)):
        dlg.controls["导出 STEP"].invoke()
    idle()
    assert step.is_file(),dlg.note.get()
    assert native("inspect",step)["metrics"]["bodies"]==2
    assert base.read_bytes()==old[0]
    invalid=ui.output/"坏件.step"
    invalid.write_text("ISO-10303-21;\n" + "!"*100)
    dlg.add([invalid])
    idle()
    assert len(dlg.parts)==2 and not dlg.back and dlg.model.is_file()
    dlg.close()
    a.load(step)
    ui.view()
    print("通过 STEP 装配添加、定位、旋转、干涉、模拟 AI、撤销、重做、离线重开、回读、失败回退")


REPLIER = '''
import json,sys
request=sys.stdin.read()
assert "测试底板" not in request and "临时盖板" not in request and ".step" not in request
assert "竖直间隔改成 6" in request
print(json.dumps({"updates":[{"index":2,"offset":[0,0,6]}]}))
'''

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        fixture=Path(tmp)/"offline.py"
        fixture.write_text(REPLIER)
        with patch.dict(os.environ,{"FORMA_AI_COMMAND":shlex.join([sys.executable,str(fixture)]),
                                    "CC_SWITCH_DB":str(Path(tmp)/"none.db")}):
            with Driver(tmp,sys.argv[1] if sys.argv[1:] else None) as ui:
                exercise(ui)
