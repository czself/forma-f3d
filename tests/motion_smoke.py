"""收纳盒从相离、接触到干涉，检查采样位置和导出。"""
import sys
import tempfile
from pathlib import Path
from ui_driver import Driver,ROOT
from step_design import native


def exercise(ui,work):
    app=ui.app
    app.load(ROOT/"docs/示例/08-收纳盒装配.step")
    ui.view()
    ui.button("部件")
    ui.wait(lambda:app.assembly and app.assembly.picker and app.assembly.picker.window)
    panel=app.assembly
    panel.tree.selection_set("2","3")
    ui.pause(.12)
    ui.button("运动检查")
    s=panel.study
    ui.wait(lambda:s.window or not s.proc)
    assert s.window,s.note.get()
    s.settings["z"].set("-10")
    s.settings["samples"].set("6")
    s.settings["gap"].set("2.5")
    ui.pause(.25)
    s.run()
    ui.wait(lambda:not s.job.proc)
    assert len(s.rows)==6,s.note.get()
    assert s.rows[0]["hits"]==0 and abs(s.rows[3]["distance"]-2)<1e-5
    assert s.rows[4]["distance"]==0 and s.rows[4]["overlap"]==0
    assert s.rows[5]["overlap"]>1
    s.table.selection_set("5")
    ui.pause(.4)
    assert s.ratio.get()==1
    ui.snap("162-运动干涉")
    with ui.export_to(work/"检查.csv"):
        s.export()
    assert (work/"检查.csv").stat().st_size>100
    s.goto(.8)
    s.run(work/"姿态.step")
    ui.wait(lambda:not s.job.proc)
    assert (work/"姿态.step").is_file(),s.note.get()
    assert native("inspect",work/"姿态.step")["metrics"]["size"]==[102,72,43]
    s.axis.set("Y")
    s.settings["angle"].set("90")
    ui.pause(.2)
    s.goto(0)
    s.play()
    ui.pause(.7)
    s.pause()
    assert 0<s.ratio.get()<1
    assert not s.rows
    s.close()
    panel.close()
    ui.view()
    print("装配运动、接触和干涉、姿态 STEP、CSV、旋转播放通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work,Driver(work,sys.argv[1] if len(sys.argv)>1 else None) as ui:
        exercise(ui,Path(work))
