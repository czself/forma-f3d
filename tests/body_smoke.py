"""Exercise in-context STEP editing using the local training box only."""
import os
import sys
import tempfile
from unittest.mock import patch

from PIL import ImageGrab
from ui_driver import ROOT,Driver
from step_design import native

SAMPLE=ROOT/"docs/示例/08-收纳盒装配.step"
AI_TEST="在顶面正中央 X=0 Y=0 加一个直径 5 毫米、高 4 毫米的圆柱凸台。只加这一个。"


def make_dialog(ui):
    a=ui.app
    a.load(SAMPLE)
    ui.view()
    ui.button("部件")
    ui.wait(lambda:a.assembly and a.assembly.picker and a.assembly.picker.version)
    panel=a.assembly
    panel.tree.selection_set("1","2")
    ui.pause(.14)
    button=panel.buttons["修改并放回"]
    assert button.instate(["disabled"])
    panel.tree.selection_set("3")
    ui.pause(.14)
    assert not button.instate(["disabled"])
    ui.snap("124-选择修改")
    button.invoke()
    ui.wait(lambda:panel.body_edit or not panel.proc)
    assert panel.body_edit,panel.note.get()
    view=panel.body_edit
    ui.wait(lambda:view.view.version)
    return view


def update(ui,dialog):
    ui.wait(lambda:not dialog.busy,215)
    assert dialog.report,dialog.status.get()
    ui.wait(lambda:dialog.view and (dialog.view.version or not dialog.view.proc))
    assert dialog.view.version,dialog.status.get()


def snap(ui,dialog,name):
    if ui.photos:
        ui.pause(.5)
        x,y=dialog.winfo_rootx(),dialog.winfo_rooty()
        rect=(x,y,x+dialog.winfo_width(),y+dialog.winfo_height())
        ImageGrab.grab(bbox=rect,xdisplay=os.environ["DISPLAY"]).save(ui.photos/(name+".png"))


def generate(ui,d,online):
    d.prompt.insert("1.0",AI_TEST)
    if online:
        assert ui.app.model_settings.source=="cc" and not os.environ.get("FORMA_AI_COMMAND")
        d.askbtn.invoke()
    else:
        reply=ui.output/"sample-ai.py"
        reply.write_text("""import sys,json,pathlib
req=json.load(sys.stdin)
pathlib.Path(__file__).with_suffix('.txt').write_text(req['prompt'])
print(json.dumps(dict(operations=[dict(type='boss',x=0,y=0,diameter=5,depth=4,face='+Z')])))
""")
        with patch.dict(os.environ,FORMA_AI_COMMAND="python3 "+str(reply)):
            d.askbtn.invoke()
    update(ui,d)
    assert d.report["after"]["size"]==[24,12,11],d.status.get()
    if not online:
        seen=reply.with_suffix(".txt").read_text()
        assert AI_TEST in seen and SAMPLE.name not in seen and str(SAMPLE.parent) not in seen
        assert '"bodies":1' in seen and '"size":[24,12,7]' in seen and "33367" not in seen
    print("AI 实际配置" if online else "AI 离线固定回答",d.report["before"]["size"],"→",d.report["after"]["size"],
          "装配回读",d.report["bodies"],"件，所选件的重叠数",len(d.report["overlaps"]))
    snap(ui,d,"125-修改并放回")
    assert d.model and d.model.is_file() and d.expected=="features"


def exercise(ui,online):
    original=SAMPLE.read_bytes()
    old=native("inspect",SAMPLE)
    d=make_dialog(ui)
    generate(ui,d,online)
    if online:
        return
    d.beforebtn.invoke()
    ui.wait(lambda:d.view.version)
    assert d.show_old.get() and d.savebtn.instate(["disabled"])
    d.beforebtn.invoke()
    ui.wait(lambda:d.view.version)
    d.manual()
    ui.pause(.2)
    e=d.editor
    assert e.operations[0]["type"]=="boss"
    form=e.edit()
    height=e.entries["depth"]
    height.delete(0,"end")
    height.insert(0,"6")
    form.apply.invoke()
    e.apply_button.invoke()
    update(ui,d)
    assert d.report["after"]["size"]==[24,12,13]
    assert not d.warning() and d.report["neighbors"]==2
    with patch("body_edit.filedialog.asksaveasfilename",return_value=str(SAMPLE)):
        d.save()
        assert "已存在" in d.status.get() and not d.saved
    one=ui.output/"仅新件.step"
    new=ui.output/"新装配.step"
    with patch("body_edit.filedialog.asksaveasfilename",return_value=str(one)):
        d.solo_save.invoke()
        ui.wait(lambda:not d.busy)
        assert native("inspect",one)["metrics"]["size"]==[24,12,13]
    with patch("body_edit.filedialog.asksaveasfilename",return_value=str(new)):
        d.savebtn.invoke()
        assert d.saved and new in ui.app.ui.paths
    loaded=native("inspect",new)
    assert loaded["metrics"]["bodies"]==3
    assert all(loaded["parts"][label]==old["parts"][label] for label in ["实体 1","实体 2"])
    print("手动回改 AI 特征，原件切换，单件和整份另存、拒绝覆盖、逐项回读其他实体通过")
    d.tabs.select(1)
    ui.pause(.15)
    assert d.savebtn.instate(["disabled"])
    d.vars[2][1].set("-3")
    d.apply.invoke()
    update(ui,d)
    assert d.warning() and d.report["overlaps"][0]["id"]==2,d.status.get()
    before=d.model
    snap(ui,d,"126-移动干涉")
    with patch("body_edit.messagebox.askyesno",return_value=False),patch("body_edit.filedialog.asksaveasfilename") as save:
        d.savebtn.invoke()
        save.assert_not_called()
    d.vars[0][1].set("bad")
    d.apply.invoke()
    assert d.model==before and d.savebtn.instate(["disabled"]) and not d.busy
    d.use(new)
    d.apply.invoke()
    ui.wait(lambda:not d.busy)
    assert "恰好" in d.status.get() and d.model==before,d.status.get()
    d.use(ROOT/"docs/示例/02-沉孔槽板.step")
    d.vars[2][0].set("最小边")
    d.apply.invoke()
    update(ui,d)
    assert d.report["after"]["size"]==[120,80,16] and d.report["after"]["min"][2]==44,d.status.get()
    assert not before.exists()
    snap(ui,d,"127-替换实体")
    d.geometry("900x605+2+2")
    ui.pause(.3)
    snap(ui,d,"128-小窗修改")
    assert d.apply.winfo_ismapped() and d.apply.winfo_rooty()>d.inputs[-1][0].winfo_rooty()
    assert d.apply.winfo_height()>=25 and d.resetbtn.winfo_height()>=25
    d.tabs.select(0)
    ui.pause(.2)
    assert d.askbtn.winfo_height()>=25
    d.tabs.select(1)
    ui.pause(.2)
    keep=d.model
    d.apply.invoke()
    d.cancel()
    assert not d.busy and d.model==keep and d.model.exists() and d.job is None
    d.close()
    ui.pause(.2)
    assert not d.folder.exists() and ui.app.assembly.body_edit is None
    assert original==SAMPLE.read_bytes() and new.is_file()
    ui.app.ui.activate(new)
    ui.view()
    assert ui.app.file==new
    print("移动重叠提示、拒绝多实体替换、基准对齐、取消回滚、原件保护及打开新版本通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as root,Driver(root,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui,sys.argv[2:]==["--online-sample"])

