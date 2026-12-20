"""合成二页工程图的真实窗口操作。无需联网、第三方读图器或原生 CAD 样件。"""
from pathlib import Path
import csv
import subprocess
import sys
import tempfile
from unittest.mock import patch
from PIL import Image, ImageChops

from ui_driver import Driver, ROOT
from test_sw_drawing import drawing
import mark_data


def exercise(ui):
    a = ui.app
    source = drawing(ui.output/"支架.SLDDRW")
    original = source.read_bytes()
    clean = ui.output/"支架.pdf"
    clean.write_bytes((ROOT/"docs/示例/02-沉孔槽板.pdf").read_bytes())
    (ui.output/"支架.dxf").write_bytes(b"demo")
    (ui.output/"支架旧版.pdf").write_bytes(b"do not match")
    (ui.output/"支架.SLDPRT").write_bytes(b"demo")
    (ui.output/"支架.stp").write_bytes(b"demo")
    a.load(source)
    ui.idle()
    ui.wait(lambda:a.file in a.sw_files and a.picture.transform)
    assert a.picture.source.size == (1100,760)
    assert a.drawing == (source,1,2)
    assert not a.reader and not a.task
    ui.snap("SW-01-内嵌图页")
    ui.button("图页列表")
    ui.pause(.12)
    win = a.drawing_dialog
    assert len(win.rows) == 2 and win.rows[0][-1] == "支架.SLDPRT"
    win.query.set("接线")
    ui.pause(.08)
    assert win.grid_view.get_children() == ("1",)
    ui.snap("SW-02-图页列表")
    win.action.invoke()
    ui.pause(.15)
    assert a.drawing == (source,2,2) and a.picture.source.size == (520,330)
    assert a.file.name == "sheet-2.png"
    ui.button("上一页")
    ui.pause(.12)
    assert a.drawing == (source,1,2)
    a.picture.focus_force()
    ui.pause(.08)
    a.browse(1)
    ui.pause(.12)
    assert a.drawing == (source,2,2)
    ui.button("图上测距")
    ui.wait(lambda:a.ruler)
    assert a.file not in a.rendered_pages
    a.ruler.close()
    ui.pause(.08)
    ui.button("上一页")
    ui.pause(.15)
    a.find_drawing()
    ui.pause(.08)
    win = a.drawing_dialog
    assert win.kind == "texts"
    win.query.set("84.")
    assert win.grid_view.get_children() == ("0",)
    assert win.action.instate(("disabled",))
    win.copy()
    assert "84.00" in win.clipboard_get()
    win.destroy()
    ui.button("明细表")
    win = a.drawing_dialog
    win.query.set("铜柱")
    assert win.grid_view.get_children() == ("1",)
    win.copy()
    assert win.clipboard_get() == "铜柱\t4"
    out = ui.output/"明细.csv"
    with ui.export_to(out):
        win.export()
        assert out.exists(), win.note.get()
        before = out.stat().st_ino
        win.export()
        assert out.stat().st_ino == before and "已" in win.note.get(), win.note.get()
    with out.open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == [["名称","数量"],["铜柱","4"],["'=BAD()","1"]]
    ui.snap("SW-03-本地明细")
    win.destroy()
    ui.button("配套模型")
    win = a.companion_dialog
    assert len(win.rows)==2 and win.rows[0].reason=="图中引用名"
    assert not win.grid_view.selection() and win.buttons["open"].instate(("disabled",))
    win.grid_view.selection_set("1")
    ui.pause(.12)
    changed = win.rows[1].path
    changed.write_bytes(b"changed")
    win.buttons["open"].invoke()
    assert "更新" in win.note.get()
    win.destroy()
    ui.button("清晰图纸")
    win = a.companion_dialog
    assert [r.path.suffix for r in win.rows] == [".pdf", ".dxf"]
    assert not win.grid_view.selection()
    win.grid_view.selection_set("0")
    ui.pause(.1)
    ui.snap("SW-04-清晰图纸")
    win.buttons["open"].invoke()
    ui.idle()
    assert a.file == clean and not a.reader and not a.task, a.status.get()
    ui.button("配套模型")
    win = a.companion_dialog
    assert len(win.rows)==2
    with patch.object(a.browser, "open_new") as new:
        win.grid_view.selection_set("0")
        ui.pause(.08)
        win.buttons["new"].invoke()
        new.assert_called_once_with(win.rows[0].path)
    a.ui.activate(source)
    ui.pause(.15)
    assert a.drawing == (source,1,2)
    ui.button("下一页")
    ui.pause(.12)
    ui.button("清晰图纸")
    win = a.companion_dialog
    win.grid_view.selection_set("0")
    ui.pause(.08)
    win.buttons["pair"].invoke()
    ui.wait(lambda:a.pair and (a.pair.version or not a.pair.proc),timeout=55)
    panel = a.pair
    assert panel.proc and panel.window and panel.info, a.status.get()
    assert panel.info[0]["page"]==2 and panel.info[0]["pages"]==2, panel.info
    assert panel.info[1]["type"]=="PDF" and not a.reader and not a.task
    ui.snap("SW-05-图纸对照")
    panel.back()
    ui.idle()
    ui.pause(.2)
    assert a.drawing == (source,2,2), a.drawing
    assert source.read_bytes()==original
    print("通过多页切换、缺少定位时禁用、原文查找、CSV、匹配与重名选择、版本检查、标签恢复、PDF 同窗对照。")
    ui.button("上一页")
    ui.pause(.15)
    ui.button("批注")
    marks(ui)
    assert not a.reader and not a.task and source.read_bytes()==original


def marks(ui):
    win=ui.app.markup
    pic=win.picture
    ui.wait(lambda:pic.transform)

    def stroke(name,p,q,text=None,shift=False):
        win.tools[name].invoke()
        ui.pause(.06)
        if text is not None:
            win.text.set(text)
        x,y,r,b=pic.transform[1]
        for event,pos in [("<ButtonPress-1>",p),("<B1-Motion>",q),("<ButtonRelease-1>",q)]:
            pic.event_generate(event,x=round(x+(r-x)*pos[0]),y=round(y+(b-y)*pos[1]),state=int(shift))
            ui.pause(.025)

    stroke("尺寸",(.30,.34),(.70,.34),"")
    assert not win.items and win.scale is None
    stroke("校准",(.30,.77),(.70,.77),"84")
    assert win.kind.get()=="尺寸" and win.scale and len(win.items)==1, win.note.get()
    stroke("尺寸",(.70,.34),(.30,.34),"")
    assert win.items[-1]["text"].startswith("≈84"),win.items
    stroke("直径",(.276,.54),(.324,.54),"Ø4.5")
    stroke("半径",(.707,.35),(.737,.29),"R5")
    stroke("引线",(.76,.54),(.85,.72),"预留过线孔")
    stroke("基准",(.40,.25),(.40,.11),"a")
    stroke("序号",(.24,.45),(.155,.40))
    stroke("序号",(.24,.54),(.155,.54))
    assert win.items[-1]["text"]=="2" and win.text.get()=="3"
    stroke("中心线",(.2,.54),(.80,.546),shift=True)
    assert win.items[-1]["xy"][1]==win.items[-1]["xy"][3]
    stroke("圆心",(.3,.34),(.325,.34))
    win.buttons["填写公差"].invoke()
    ui.pause(.15)
    dialog=win.tolerance_dialog
    dialog.value.set("nan")
    dialog.confirm.invoke()
    assert dialog.winfo_exists()
    dialog.value.set(".1")
    dialog.diameter.set(True)
    dialog.references[0].set("a")
    ui.snap("SW-06-形位公差")
    dialog.confirm.invoke()
    ui.pause(.1)
    assert win.kind.get()=="形位公差" and win.text.get()=="位置度|Ø.1|A"
    stroke("形位公差",(.70,.54),(.84,.43))
    assert len(win.items)==11 and win.items[-1]["text"]=="位置度|Ø.1|A",win.items
    stroke("移动",(.84,.43),(.84,.43))
    assert win.active==10,win.active
    win.buttons["填写公差"].invoke()
    ui.pause(.06)
    dialog=win.tolerance_dialog
    dialog.value.set("0.05")
    dialog.confirm.invoke()
    assert win.items[-1]["text"]=="位置度|Ø0.05|A"
    win.undo()
    assert win.items[-1]["text"]=="位置度|Ø.1|A"
    win.redo()
    ui.snap("SW-07-工程批注")
    win.buttons["图框 PDF"].invoke()
    ui.pause(.12)
    dialog=win.print_dialog
    dialog.save.invoke()
    assert "图名" in dialog.note.get()
    dialog.values["图名"].set("电控底板安装位置")
    dialog.values["图号"].set("RM-E-01")
    dialog.values["版本"].set("C")
    dialog.values["备注"].set("先核对过线孔位置，避免压线")
    dialog.values["纸张"].set("A3 纵向")
    ui.snap("SW-08-标题栏")
    framed=ui.output/"电控底板.pdf"
    with ui.export_to(framed):
        dialog.save.invoke()
        ui.wait(lambda:not dialog.busy)
    assert framed.exists(),dialog.note.get()
    page=subprocess.check_output(["pdfinfo",framed])
    assert b"A3" in page and b"841.89 x 1190.55" in page,page
    text=subprocess.check_output(["pdftotext",framed,"-"]).decode()
    assert all(v in text for v in ("电控底板安装位置","RM-E-01","预留过线孔","0.05","请勿按图量取")),text
    if ui.photos:
        subprocess.run(["pdftoppm","-png","-scale-to","1080","-singlefile",framed,ui.photos/"SW-09-图框导出"],check=True)
    old=win.items
    paths=[ui.output/("工程批注"+ext) for ext in (".ffmark",".png",".pdf")]
    for i,target in enumerate(paths):
        with ui.export_to(target):
            win.save(i==0)
        assert target.exists(), win.note.get()
    assert paths[2].read_bytes().startswith(b"%PDF-")
    source,items=mark_data.load(paths[0])
    assert items==old
    with Image.open(paths[1]) as rendered:
        assert ImageChops.difference(rendered,source.convert("RGB")).getbbox()
        assert not ImageChops.difference(rendered,mark_data.render(source,items)).getbbox()
    win.close()
    ui.app.load(paths[0])
    ui.pause(.2)
    assert ui.app.markup.scale and ui.app.markup.items==old
    ui.app.markup.close()
    print("通过尺寸校准、估算与手工标注、直径、半径、基准、自动序号、中心线、圆心、引线、公差框编辑与撤销、工程回读、A3 标题栏与 PDF 文字回读。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        with Driver(Path(temp),sys.argv[1] if sys.argv[1:] else None) as driver:
            exercise(driver)
