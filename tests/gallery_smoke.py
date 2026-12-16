"""Walk through each saved example from the same UI that opens user files."""
from pathlib import Path
import sys
import tempfile

from ui_driver import Driver, ROOT
from guide import guide
from step_design import native


def exercise(ui):
    app = ui.app
    examples=ROOT/"docs/示例"
    win = guide(app)
    ui.snap("108-怎么用")
    next(b for b in win.actions if b["text"]=="填入例句").invoke()
    assert not app.task and app.prompt.get("1.0","end").strip()
    ui.snap("109-例句")
    app.ai.clear_prompt()
    for source in sorted(examples.glob("*.ff3d")):
        app.load(source)
        ui.view()
        report=app.ai_record
        assert report["metrics"]["bodies"]>0 and app.result
        print(source.name,report["metrics"]["size"],report["metrics"]["bodies"],"个实体")
        if source.name.startswith("06"):
            ui.snap("110-可编辑底座")
        if source.name.startswith("07"):
            ui.snap("111-收纳盒")
    app.ui.start()
    app.open_example("layout")
    dlg=app.layout
    ui.wait(lambda:not dlg.busy)
    assert len(dlg.parts)==3 and dlg.report["size"]==[102,72,51],dlg.note.get()
    ui.wait(lambda:dlg.view.window)
    dlg.list.selection_set("1")
    ui.pause(.08)
    dlg.prompt.set("把 2 号贴到 1 号正上方，间隔为 0，保持 3 号相对 2 号的位置")
    ui.snap("112-装配练习")
    dlg.snap[2].invoke()
    ui.wait(lambda:not dlg.busy)
    assert dlg.report["size"]==[102,72,43],dlg.report["size"]
    dlg.inspect()
    ui.wait(lambda:not dlg.busy)
    assert len(dlg.scan_result["pairs"])==2 and all(p["status"]=="touch" for p in dlg.scan_result["pairs"])
    dlg.check_window.destroy()
    dlg.close()
    app.load(examples/"08-收纳盒装配.step")
    ui.view()
    ui.button("部件")
    ui.wait(lambda:app.assembly and app.assembly.picker and app.assembly.picker.window)
    p=app.assembly
    p.tree.selection_set("2")
    ui.pause(.3)
    ui.snap("113-单独操作")
    p.assemble_selected()
    ui.wait(lambda:app.layout.winfo_exists() and not app.layout.busy)
    dlg=app.layout
    assert len(dlg.parts)==1 and dlg.report["bodies"]==1
    assert native("inspect",dlg.model)["metrics"]["size"]==[102,72,4]
    dlg.close()
    p.close()
    ui.view()
    app.geometry("1000x680+0+0")
    ui.pause(.13)
    app.open_example("layout")
    dlg=app.layout
    ui.wait(lambda:not dlg.busy and dlg.view.window)
    ui.pause(.22)
    assert dlg.plan.winfo_ismapped() and dlg.apply_btn.winfo_ismapped() and dlg.list.winfo_height()>40
    dlg.close()
    print("通过 7 个可编辑工程、装配练习、对齐后重算、检查接触、从多实体中单独装入所选实体")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        with Driver(Path(tmp),sys.argv[1] if sys.argv[1:] else None) as ui:
            exercise(ui)
