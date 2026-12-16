"""验证 PDF 放大按视窗重绘，搜索及 DXF 按层看图。"""
from pathlib import Path
import sys
import tempfile
from PIL import Image,ImageChops
from ui_driver import ROOT,Driver


def exercise(ui):
    app=ui.app
    base=ROOT/"docs/示例"
    path=base/"02-沉孔槽板.pdf"
    app.load(path)
    ui.idle()
    ui.pause(.24)
    pic=app.picture
    paper=pic.paper
    assert paper.path==path and not paper.ready
    app.focus_force()
    app.event_generate("<Control-f>")
    ui.wait(lambda:app.finder)
    win=app.finder
    win.var.set("尺寸与孔位图")
    win.find()
    ui.wait(lambda:paper.matches,6)
    ui.wait(lambda:paper.ready,5)
    assert len(paper.matches)==1 and pic.find_withtag("match")
    assert paper.processed[0]>pic.source.width and paper.processed[4]<1750,paper.processed
    ui.snap("101-PDF查找")
    win.var.set("mm")
    win.find()
    ui.pause(.38)
    assert " / " in win.note.get()
    win.var.set("xyz_no_matches")
    win.find()
    assert not paper.matches and "没有匹配" in win.note.get()
    win.close()
    assert not pic.find_withtag("match")
    for i in range(10):
        pic.zoom(1.17)
    ui.wait(lambda:paper.ready and pic.pending is None,4)
    assert pic.factor>4
    pic.fit()
    ui.pause(.2)
    assert not paper.ready and not paper.child
    x,y=pic.source.width//2,pic.source.height//2
    app.ask_area((x-96,y-44,x+96,y+44))
    assert paper.region_child
    app.escape()
    assert not paper.region_child and not app.reader
    app.ask_area((x-96,y-44,x+96,y+44))
    ui.wait(lambda:app.reader)
    assert app.reader.region and not app.task
    with Image.open(app.reader.images[0]) as detail:
        assert 1000<=detail.width<=2048 and abs(detail.width/detail.height-192/88)<.02,detail.size
    app.reader.close()
    print("PDF 页内搜索、查找定位、高倍局部重绘、框选原页独立渲染、取消与适合窗口通过")
    ui.button("查找文字")
    ui.wait(lambda:app.finder)
    pic.zoom(9)
    ui.pause(.2)
    path=base/"02-沉孔槽板.dxf"
    before=path.read_bytes()
    app.load(path)
    ui.idle()
    assert app.drawing_info["type"]=="DXF" and not paper.path and not paper.child and not app.finder
    complete=pic.source.copy()
    ui.button("图层")
    layer=app.layers
    layer.query.set("THR")
    assert len(layer.table.get_children())==1
    layer.table.selection_set(layer.table.get_children())
    layer.buttons["仅看所选"].invoke()
    assert layer.visible=={"THROUGH"}
    layer.buttons["隐藏"].invoke()
    assert layer.apply.instate(["disabled"])
    layer.buttons["仅看所选"].invoke()
    layer.query.set("")
    ui.snap("102-图层")
    layer.apply.invoke()
    ui.idle()
    assert app.drawing_info["shown"]==4 and len(app.drawing_info["snap"])==4
    assert ImageChops.difference(complete,pic.source).convert("RGB").getbbox() is not None
    ui.snap("103-图层过滤")
    image=ui.output/"仅所选图层.png"
    with ui.export_to(image):
        ui.button("保存当前图层图片")
    with Image.open(image) as view:
        assert view.convert("RGBA").tobytes()==pic.source.tobytes()
    ui.button("AI 读图")
    ui.wait(lambda:app.reader)
    assert len(app.reader.images)==1 and app.reader.images[0].read_bytes()==image.read_bytes()
    app.reader.close()
    ui.button("图层")
    app.layers.buttons["按原图"].invoke()
    app.layers.apply.invoke()
    ui.idle()
    assert complete.tobytes()==pic.source.tobytes()
    assert path.read_bytes()==before
    print("DXF 仅看所选图层、本层测距吸附、导出及 AI 范围、复原通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        with Driver(Path(tmp),sys.argv[1] if sys.argv[1:] else None) as ui:
            exercise(ui)
