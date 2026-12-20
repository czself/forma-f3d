"""矩形悬臂梁。通过三维图点选左右端面，检查位移、反力和结果导出。"""
import json
from pathlib import Path
import sys
import tempfile

from ui_driver import Driver
from step_design import native


def exercise(ui,work):
    app=ui.app
    step=work/"悬臂梁.step"
    native("part",step,json.dumps(dict(profile="rectangle",width=100,height=20,depth=10,holes=[])))
    app.load(step)
    ui.view()
    ui.button("静力分析")
    s=app.static_study
    ui.wait(lambda:s.window or (not s.proc and not s.job.proc))
    assert s.window,s.note.get()
    s.length.set("5")
    s.remesh()
    ui.wait(lambda:not s.job.proc and (s.window or not s.proc))
    assert s.window,s.note.get()
    def pick(direction):
        s.send("view",direction)
        ui.pause(.26)
        ui.click(s.window,s.canvas.winfo_width()/2,s.canvas.winfo_height()/2)
    pick("-X")
    pick("+X")
    assert len(s.sets["fixed"])==len(s.sets["loaded"])==1,(s.sets,s.note.get())
    s.send("view","iso")
    s.solve()
    ui.wait(lambda:not s.job.proc)
    r=s.result
    assert r,s.note.get()
    assert .09<r["displacement"]<.10 and abs(r["reaction"][2]-100)<.01,r
    assert abs(r["area"]-200)<1e-5 and r["stress"]>20
    ui.pause(.55)
    ui.click(s.window,s.canvas.winfo_width()*.5,s.canvas.winfo_height()*.5)
    assert "节点 " in s.probe.get(),s.probe.get()
    ui.snap("163-静力位移")
    s.mode.set("mises")
    s.paint()
    ui.snap("164-静力应力")
    for title,name in [("云图 PNG","云图.png"),("节点数据 CSV","节点.csv"),("求解文件 INP","梁.inp"),("计算条件和结果","载荷.json")]:
        with ui.export_to(work/name):
            s.export(title)
        ui.wait(lambda:not s.snapshot)
        assert (work/name).stat().st_size>400,s.note.get()
    s.length.set("9999")
    assert s.run_button.instate(["disabled"])
    s.remesh()
    assert s.result==r and not s.job.proc
    s.length.set("5")
    assert s.run_button.instate(["!disabled"])
    s.numbers["Z"].set("-50")
    assert not s.result
    s.solve()
    ui.wait(lambda:not s.job.proc)
    assert abs(s.result["displacement"]*2-r["displacement"])<.0001
    picked={k:v.copy() for k,v in s.sets.items()}
    s.length.set("4")
    s.remesh()
    ui.wait(lambda:not s.job.proc and s.window)
    assert s.sets==picked and s.result is None and s.mesh["length"]==4
    s.close()
    sheet=app.start_sheet()
    ui.wait(lambda:sheet.current and not sheet.job.proc)
    s=sheet.analyze()
    ui.wait(lambda:s.window or (not s.proc and not s.job.proc))
    assert s.window,s.note.get()
    ui.pause(.25)
    ui.snap("165-支架选面")
    s.close()
    assert sheet.grab_current()==sheet
    sheet.close()
    print(f"静力分析通过，{r['displacement']:.6f} mm，反力 Z {r['reaction'][2]:.5f} N，半载位移、支架网格和 4 种导出正常")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work,Driver(work,sys.argv[1] if len(sys.argv)>1 else None) as ui:
        exercise(ui,Path(work))
