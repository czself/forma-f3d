"""Exercise native point picking and the local editing workflow end to end."""
import json
import math
import sys
import tempfile

from ui_driver import Driver,ROOT
from feature_tools import repeat,Preview
from part import Part
from step_design import native


def set_text(entry,value):
    entry.delete(0,"end")
    entry.insert(0,str(value))


def exercise(ui):
    folder=ui.output
    app=ui.app
    source=folder/"平板.step"
    stock=Part(profile="rectangle",width=120,height=80,depth=12,corner=2,edge=0)
    original=native("part",source,stock.dumps())["metrics"]
    initial=source.read_bytes()
    app.load(source)
    ui.view()
    ui.button("测量")
    m=app.measurement
    ui.wait(lambda:m.window)
    ui.button("俯视")
    ui.pause(.45)
    ui.measurement_point(30,20)
    assert m.points[-1]["face"]=="+Z" and not m.feature.instate(["disabled"])
    ui.snap("93-点选平面")
    d=m.add_feature()
    ui.pause(.35)
    assert abs(float(d.entries["x"].get())-30)<.5 and abs(float(d.entries["y"].get())-20)<.5
    assert float(d.entries["plane"].get())==12
    set_text(d.entries["x"],30)
    set_text(d.entries["y"],20)
    set_text(d.entries["diameter"],8)
    ui.snap("94-就地加孔")
    d.form.apply.invoke()
    ui.pause(.1)
    assert len(d.operations)==1
    ctrl=repeat(d)
    ctrl.choice.current(2)
    ctrl.choice.event_generate("<<ComboboxSelected>>")
    ui.pause(.12)
    ctrl.apply.invoke()
    assert len(d.operations)==2 and d.operations[1]["x"]==-30
    d.undo()
    assert len(d.operations)==1
    d.redo()
    d.toggle()
    d.undo()
    assert not d.operations[1].get("suppressed")
    ctrl=repeat(d)
    ctrl.choice.current(3)
    ctrl.choice.event_generate("<<ComboboxSelected>>")
    ui.pause(.12)
    ctrl.apply.invoke()
    d.refresh(0)
    ctrl=repeat(d)
    ctrl.choice.current(3)
    ctrl.choice.event_generate("<<ComboboxSelected>>")
    ui.pause(.12)
    ctrl.apply.invoke()
    assert len(d.operations)==4 and {(op["x"],op["y"]) for op in d.operations}=={(x,y) for x in (-30,30) for y in (-20,20)}
    ui.snap("95-特征阵列")
    preview=Preview(d)
    ui.wait(lambda:preview.proc is None)
    assert preview.image,preview.status.get()
    volume=original["volume"]-4*math.pi*4**2*12
    assert abs(preview.result["volume"]-volume)<1e-4
    preview.swap()
    ui.wait(lambda:preview.proc is None)
    assert preview.axis=="+Z" and preview.image
    ui.snap("96-本地预览")
    preview.close()
    assert source.read_bytes()==initial and len(list(folder.iterdir()))==1
    print("点选面读坐标、确认孔径、两次镜像、特征撤销、停用和实体双视角预览通过")
    d.commit()
    ui.view()
    assert app.mode=="ai" and app.ai_step and not app.measurement
    assert abs(native("inspect",app.ai_step)["metrics"]["volume"]-volume)<1e-4
    assert source.read_bytes()==initial and len(json.loads((app.result/"operations.json").read_text())["operations"])==4
    print("重建前后体积相同，保留原始 STEP 和 4 项可编辑特征通过")
    app.load(ROOT/"docs/示例/06-侧孔底座.ff3d")
    ui.view()
    d=app.step_actions()
    assert d.stock and len(d.operations)>=3
    prev=d.stock.depth
    dialog,entries=d.edit_stock()
    set_text(entries["depth"],prev+1)
    dialog.focus_force()
    ui.pause(.15)
    dialog.event_generate("<Return>")
    ui.pause(.25)
    assert d.stock.depth==prev+1
    d.undo()
    assert d.stock.depth==prev
    d.redo()
    assert d.stock.depth==prev+1
    preview=Preview(d)
    ui.wait(lambda:not preview.proc)
    assert preview.image and preview.result["size"][2]==25,preview.status.get()
    preview.close()
    d.operations[0].update(dict(x=9999))
    preview=Preview(d)
    ui.wait(lambda:not preview.proc)
    assert not preview.image
    preview.close()
    preview=Preview(d)
    tmp=preview.work.name
    preview.close()
    assert not __import__("os").path.exists(tmp) and not preview.proc
    d.destroy()
    print("带基体参数的旧工程回改、失败提示、取消清理和无覆盖通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)

