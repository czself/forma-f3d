"""X11 regression for SW mesh inspection and estimate-only annotations."""

import csv
from pathlib import Path
import sys
import tempfile
from PIL import Image

from ui_driver import Driver
from mesh_fixture import bookshelf


def exercise(ui,folder):
    app=ui.app
    source=folder/"机框.SLDASM"
    source.write_bytes(b"synthetic")
    scratch=Path(app.reference_dir.name)/"SolidWorks-measure"
    scratch.mkdir()
    info=bookshelf(scratch,source)
    app.show_sw(source,scratch,info)
    ui.view()
    ui.button("近似测距")
    m=app.mesh_panel
    ui.wait(lambda:m.window and m.dims and m.measuring)
    ui.button("右视")
    ui.pause(.35)
    d=m.dims
    assert d and d.history.mesh and d.tools.keep.instate(["disabled"])
    w,h=m.canvas.winfo_width(),m.canvas.winfo_height()
    def pick(x,y):
        ui.click(m.window,w*x,h*y)
        ui.pause(.2)
    d.mode.set("三角面")
    d.switch()
    ui.pause(.18)
    pick(.38,.51)
    pick(.49,.51)
    assert len(d.history.rows)==1 and "平行三角面" in d.extra.get(),(d.extra.get(),app.status.get(),d.history.rows,d.mode.get())
    assert abs(d.history.result(d.history.rows[0])["separation"])<1e-6
    d.mode.set("表面")
    d.switch()
    ui.pause(.18)
    pick(.56,.51)
    pick(.62,.59)
    assert len(d.history.rows)==2
    assert all(d.history.caption(pair).startswith("~") for pair in d.history.rows)
    ui.button("轴测")
    ui.pause(.3)
    ui.snap("SW-网格测量")
    app.history(False)
    assert len(d.history.rows)==1
    app.history(True)
    assert len(d.history.rows)==2
    d.remember()
    assert d.store.previous, app.status.get()
    csv_path=folder/"标注.csv"
    png=folder/"标注.png"
    with ui.export_to(csv_path):
        d.tools.csv.invoke()
    with csv_path.open(encoding="utf-8-sig") as f:
        rows=list(csv.reader(f))
        assert len(rows)==3 and rows[1][1]=="三角面" and rows[2][-1]=="三维显示网格近似值"
    with ui.export_to(png):
        ui.button("存图")
        ui.wait(lambda:not d.shot)
    assert png.exists(),app.status.get()
    with Image.open(png) as image:
        assert image.width>=w*1.9
    ui.button("近似测距")
    ui.pause(.08)
    assert not m.measuring and m.winfo_ismapped()
    m.set_selection({1})
    m.isolate()
    m.measure()
    assert not d.history.rows
    m.measure()
    m.reset()
    m.measure()
    assert len(d.history.rows)==2
    m.close()
    ui.view()
    ui.button("近似测距")
    m=app.mesh_panel
    ui.wait(lambda:m.window and m.measuring)
    assert len(m.dims.history.rows)==2
    app.geometry("1000x640+0+0")
    ui.pause(.3)
    assert m.dims.tools.listbox.winfo_height()>26
    ui.snap("SW-小窗口测量")
    app.escape()
    ui.wait(lambda:not m.measuring)
    m.set_selection({1,2})
    ui.button("两件间距")
    ui.wait(lambda:not m.gap_job.proc)
    assert m.measuring and abs(m.dims.history.result(m.dims.history.points)["distance"]-580)<.001,app.status.get()
    assert "最近距离" in app.status.get()
    ui.snap("SW-表面间隙")
    app.escape()
    m.set_selection({0,1})
    ui.button("两件间距")
    ui.wait(lambda:not m.gap_job.proc)
    assert "约 0 mm" in app.status.get(), app.status.get()
    m.close()
    assert source.read_bytes()==b"synthetic"
    print("近似测量、平行面片、连续标注、导出、撤销重做、隔离、记住标注及小窗口通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as t,Driver(t,sys.argv[1] if len(sys.argv)>1 else None) as ui:
        exercise(ui,Path(t))
