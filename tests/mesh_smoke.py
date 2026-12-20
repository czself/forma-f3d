"""X11 integration test with an entirely synthetic local assembly."""
import csv
import os
import sys
import tempfile
from pathlib import Path
from PIL import Image
from ui_driver import Driver
from mesh_fixture import bookshelf


def exercise(ui,folder):
    app=ui.app
    source=folder/"书柜.SLDASM"
    original=b"synthetic bookshelf source for local component identity"
    source.write_bytes(original)
    scratch=Path(app.reference_dir.name)/"SolidWorks-bookshelf"
    scratch.mkdir()
    info=bookshelf(scratch,source)
    app.show_sw(source,scratch,info)
    ui.view("80-书柜")
    ui.button("部件")
    m=app.mesh_panel
    log=os.dup(m.log.fileno())
    try:
        ui.wait(lambda:m.window or not m.proc,15)
        if not m.window:
            os.lseek(log,0,0)
            raise RuntimeError(os.read(log,2000).decode(errors="replace"))
    finally:
        os.close(log)
    ui.wait(lambda:m.version)
    ui.snap("81-部件")
    assert len(m.index.drawable)==8 and len(m.index.unavailable)==1
    m.search.set("层板")
    ui.wait(lambda:len(m._by_key)==1)
    m.choose_first()
    assert m.selected=={7}
    assert m.source_file().name=="层板.SLDPRT"
    frame=m.coordinates()
    assert [round(v,8) for v in frame.data["translation_mm"]]==[204,50,5]
    frame.query.set("侧板-2")
    frame.assign("a")
    assert [round(v,8) for v in frame.data["translation_m"]]==[-.096,.05,0]
    frame.swap()
    assert [round(v,8) for v in frame.data["translation_mm"]]==[96,-50,0]
    frame.copy(True)
    assert frame.clipboard_get()=='<origin xyz="0.096 -0.05 0" rpy="0 0 0"/>'
    frame.destroy()
    ui.pause(.18)
    m.buttons["元件资料"].invoke()
    ui.pause(.16)
    panel=app.library_panel
    src=panel.form.source
    assert src["key"].startswith("mesh-") and src["path"]==str(source) and "层板" in src["label"],src
    panel.form.vars["name"].set("演示层板")
    panel.form.submit.invoke()
    ui.pause(.15)
    saved=panel.row()["id"]
    panel.destroy()
    m.buttons["元件资料"].invoke()
    ui.pause(.2)
    assert app.library_panel.row()["id"]==saved
    m.set_selection({1})
    ui.pause(.16)
    shown=set(m.visible)
    app.library_panel.buttons["在图中选中"].invoke()
    ui.pause(.2)
    assert app.library_panel is None and m.selected=={7} and m.visible==shown
    print("合成书柜部件登记，按原图、层级、文件与配置重新定位通过")
    m.search.set("")
    ui.wait(lambda:len(m._by_key)==9)
    m.choose_row("n1")
    m.select_same()
    assert m.selected=={1,2}
    m.hide()
    assert not (m.visible & {1,2})
    ui.button("撤销显示")
    assert len(m.visible)==8
    ui.button("按原图显示")
    assert len(m.visible)==7 and 7 not in m.visible
    ui.button("全部显示")
    ui.button("右视")
    ui.pause(.3)
    w,h=m.canvas.winfo_width(),m.canvas.winfo_height()
    ui.click(m.window,w/2,h/2)
    assert m.selected=={0},(m.selected,w,h)
    ui.snap("82-三维点选")
    m.isolate()
    assert m.visible=={0}
    ui.button("近似测距")
    ui.pause(.25)
    ui.click(m.window,w*.43,h*.52)
    ui.click(m.window,w*.57,h*.52)
    assert "近似距离" in m.tip.get(),m.tip.get()
    print("按编号过滤、同名选择、隐藏、撤销、三维点选与测距通过",m.tip.get().splitlines()[0])
    ui.button("近似测距")
    m.reset()
    m.set_selection({1,2})
    ui.button("轴测")
    m.explode()
    m.step.set(32)
    m.flush_drag()
    m.fade()
    assert m.amount==.32
    ui.snap("83-分开展示")
    report=m.numbered()
    ui.wait(lambda:report.ready or (report.deadline is None and not report.job.proc))
    assert report.ready and {row["key"] for row in report.rows}=={1,2},(report.note.get(),report.rows)
    report.selected.set(False)
    report.populate()
    ui.wait(lambda:not report.job.proc)
    assert report.ready and 3<=len(report.rows)<=8,report.note.get()
    report.query.set("#2")
    report.first_match()
    ui.wait(lambda:report.current and report.current["id"]==2)
    cx,cy,_=report.targets[1]
    report.canvas.event_generate("<Button-1>",x=round(cx),y=round(cy))
    ui.wait(lambda:report.current and report.current["id"]==1)
    report.name.set("背板")
    report.rename()
    ui.wait(lambda:not report.job.proc)
    assert report.ready and report.rows[0]["name"]=="背板"
    ui.snap("171-装配编号图")
    with ui.export_to(folder/"编号图.pdf"):
        report.export()
    with ui.export_to(folder/"编号表.csv"):
        report.csv()
    assert (folder/"编号图.pdf").read_bytes().startswith(b"%PDF")
    assert "背板" in (folder/"编号表.csv").read_text()
    key=report.current["key"]
    report.locate()
    assert m.selected=={key} and m.ghost
    print("按编号搜索、图文互选、对应实例回到三维和导出 PDF / CSV 通过")
    m.set_selection({1,2})
    m.fade()
    m.section()
    assert not m.amount
    m.flip()
    m.edges()
    ui.pause(.4)
    assert m.cut_axis=="X" and m.inverted
    m.edges()
    m.reset()
    m.set_selection({1,2})
    out=folder/"侧板.glb"
    with ui.export_to(out):
        m.buttons["导出所选"].invoke()
    assert out.is_file() and out.stat().st_size<(scratch/"view.glb").stat().st_size
    with ui.export_to(folder/"清单.csv"):
        m.bom()
    with (folder/"清单.csv").open("r",encoding="utf-8-sig") as f:
        table=list(csv.reader(f))
    assert sum(int(row[3]) for row in table[1:])==9
    ui.button("存图")
    ui.wait(lambda:not m.waiting)
    image=next((folder/"截图").glob("*.png"))
    with Image.open(image) as im:
        assert im.width>=600 and im.height>=450 and len(im.resize((90,70)).getcolors(6500))>50
    m.buttons["AI 看所选"].invoke()
    ui.wait(lambda:app.reader is not None)
    assert m.visible=={1,2} and app.reader.mesh_panel is m and app.reader.snapshot==m.path
    assert not app.reader.model and len(app.reader.all_images)==1
    assert not app.task
    ui.snap("84-读所选")
    app.reader.close()
    ui.pause(.3)
    assert m.winfo_ismapped() and not app.reader
    prev=m.version
    app.geometry("990x690+0+0")
    ui.wait(lambda:m.version>prev)
    ui.snap("85-小窗口")
    print("爆炸、剖切、导出选区、清单、保存截图、AI 选件取景及返回通过")
    m.reset()
    m.menu()
    ui.pause(.2)
    assert m.popup.winfo_ismapped()
    m.popup.unpost()
    tmp=m.root
    ui.button("返回三维")
    ui.view()
    assert m.closed and not tmp.exists()
    ui.button("部件")
    m=app.mesh_panel
    app.load(out)
    ui.view()
    assert m.closed and not m.proc and not app.mesh_panel and app.file==out
    assert source.read_bytes()==original
    print("小窗口、菜单、切换时中断加载、单独重开 GLB 通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui,Path(temp))
