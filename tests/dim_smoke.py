"""Measure repeated pairs on a plate, a PDF, and a DXF without calling AI."""
import csv
import shutil
import sys
import tempfile

from PIL import Image
from ui_driver import Driver,ROOT
from ruler import convert


def check_png(path):
    with Image.open(path) as image:
        assert image.format=="PNG" and min(image.size)>200
        with image.convert("RGB") as colors:
            pal=colors.getcolors(maxcolors=1000000)
            if pal:
                assert any(n>10 and r>140 and g<100 and b<60 for n,(r,g,b) in pal)


def step(ui,source):
    app=ui.app
    ui.button("测量")
    ui.wait(lambda:app.measurement and app.measurement.window)
    m=app.measurement
    ui.button("俯视")
    ui.pause(.45)
    for x,y in [(-40,20),(40,20),(40,20),(40,-20),(-40,-20),(40,20)]:
        ui.measurement_point(x,y)
    h=m.history
    ui.wait(lambda:len(h.rows)==3)
    assert [round(h.result(pair)["distance"],3) for pair in h.rows]==[80,40,89.443]
    assert m.tools.listbox.size()==3 and h.active==2
    assert "89.4427" in m.text() and "80 mm" not in m.text()
    ui.snap("145-多条测量")
    frame=m.installation()
    frame.pickers[0].set("1A")
    frame.pickers[1].set("1B")
    frame.pickers[2].set("2A")
    frame.create("a")
    assert frame.a=="world" and "直线" in frame.note.get()
    frame.pickers[2].set("2B")
    frame.create("a")
    frame.select("3A")
    frame.assign("b")
    assert [round(v,3) for v in frame.data["translation_mm"]]==[0,40,0]
    assert round(abs(frame.data["rotation_xyzw"][0]),4)==1
    ui.snap("172-安装坐标")
    frame.destroy()
    ui.button("轴测")
    ui.pause(.3)
    assert h.active==2 and "89.4427" in m.result.get()
    ui.snap("146-旋转后标注")
    m.tools.listbox.selection_clear(0,"end")
    m.tools.listbox.selection_set(0)
    m.tools.listbox.event_generate("<<ListboxSelect>>")
    ui.pause(.2)
    assert h.active==0 and "80 mm" in m.text() and "89.4427" not in m.text()
    csv_path=ui.output/"三维读数.csv"
    with ui.export_to(csv_path):
        m.tools.csv.invoke()
    with csv_path.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.reader(f))
    assert len(rows)==4 and [round(float(row[3])) for row in rows[1:]]==[80,40,89]
    png=ui.output/"三维标注.png"
    with ui.export_to(png):
        m.tools.png.invoke()
    ui.wait(lambda:not m.capture_id)
    assert png.is_file(),app.status.get()
    check_png(png)
    if ui.photos:
        shutil.copyfile(png,ui.photos/"147-导出标注图.png")
    before=png.read_bytes()
    with ui.export_to(png):
        m.tools.png.invoke()
    ui.wait(lambda:not m.capture_id)
    assert png.read_bytes()==before and "存在" in app.status.get(),app.status.get()
    m.tools.buttons["delete"].invoke()
    assert len(h.rows)==2
    m.tools.buttons["undo"].invoke()
    assert len(h.rows)==3
    m.tools.buttons["redo"].invoke()
    assert len(h.rows)==2
    m.tools.buttons["undo"].invoke()
    m.tools.keep.invoke()
    assert m.store.previous
    m.mode.set("只选圆心")
    m.switch_mode(None)
    assert not m.points and len(h.rows)==3
    app.geometry("980x690+0+0")
    ui.pause(.35)
    assert m.tools.png.winfo_ismapped() and m.tools.listbox.winfo_ismapped()
    m.change("clear")
    assert not h.rows
    m.change("undo")
    assert len(h.rows)==3
    m.back()
    ui.view()
    ui.button("测量")
    ui.wait(lambda:app.measurement and app.measurement.window)
    m=app.measurement
    assert len(m.history.rows)==3 and "恢复" in app.status.get(),app.status.get()
    source.touch()
    m.to_ai()
    assert "变化" in app.status.get() and app.measurement is m
    m.tools.keep.invoke()
    assert "变化" in app.status.get(),app.status.get()
    m.back()
    ui.view()
    app.geometry("1260x850+0+0")
    print("STEP 连续量三组、旋转、选中单条带入、增删撤销、原件变化校验、标注图和 CSV 导出通过")


def sheet(ui,source):
    app=ui.app
    app.load(source)
    ui.idle()
    ui.button("图上测距")
    ui.pause(.45)
    r=app.ruler
    h=r.history
    pic=r.pic

    def point(x,y):
        a,b=convert((pic.source.width*x/842,pic.source.height*y/595),*pic.transform)
        for ev in ("<ButtonPress-1>","<ButtonRelease-1>"):
            pic.event_generate(ev,x=round(a),y=round(b))
        ui.pause(.05)
    point(74.5,389)
    point(419.5,389)
    assert len(h.rows)==1 and "px" in h.caption(h.rows[0])
    r.value.insert(0,"120")
    r.apply.invoke()
    assert h.calibration and not h.rows and r.scale
    point(132,193.5)
    point(362,193.5)
    point(362,193.5)
    point(362,308.5)
    assert len(h.rows)==2 and abs(h.result(h.rows[0])["distance"]-80)<1
    assert abs(h.result(h.rows[1])["distance"]-40)<1
    assert all("≈" in h.caption(pair) for pair in h.rows)
    ui.snap("148-图上多条测距")
    pic.zoom(2.)
    ui.pause(.3)
    assert len(pic.find_withtag("ruler"))>=6
    png=ui.output/"平面标注.png"
    with ui.export_to(png):
        r.tools.png.invoke()
    check_png(png)
    with Image.open(png) as saved:
        assert abs(saved.width/saved.height-pic.source.width/pic.source.height)<.01
    csv_path=ui.output/"图纸读数.csv"
    with ui.export_to(csv_path):
        r.tools.csv.invoke()
    assert csv_path.read_text(encoding="utf-8-sig").count("校准估算")==2
    r.reset()
    assert not h.scale and len(h.rows)==2
    r.change("undo")
    assert h.scale
    r.tools.keep.invoke()
    r.close()
    assert app.ruler is None and not pic.find_withtag("ruler")
    app.load(source)
    ui.idle()
    ui.button("图上测距")
    ui.pause(.28)
    r=app.ruler
    assert r.scale and len(r.history.rows)==2
    r.change("clear")
    r.reset()
    r.remember()
    assert not r.store.file.exists()
    source.touch()
    r.pick(*convert((200,200),*pic.transform))
    assert "变化" in app.status.get() and not r.points
    r.close()
    print("PDF 校准后连续测量、缩放、整图导出、校准撤销、同页恢复与移除本机标注通过")


def dxf(ui,source):
    app=ui.app
    app.load(source)
    ui.idle()
    ui.button("图上测距")
    ui.pause(.3)
    r=app.ruler
    assert r.snaps and r.default
    for p in r.snaps[:2]:
        xy=convert(p,*r.pic.transform)
        r.pick(*xy)
    assert all(r.snapped) and r.history.scale and "≈" not in r.history.caption(r.history.rows[0])
    app.geometry("980x690+0+0")
    ui.pause(.3)
    assert r.tools.png.winfo_ismapped() and r.tools.listbox.winfo_ismapped()
    r.close()
    print("DXF 原图毫米换算、端点吸附和小窗口导出控件通过")


def exercise(ui):
    for ext,fn in [("step",step),("pdf",sheet),("dxf",dxf)]:
        source=ROOT/"docs/示例"/("02-沉孔槽板."+ext)
        filename=ui.output/source.name
        shutil.copyfile(source,filename)
        if ext=="step":
            ui.app.load(filename)
            ui.view()
        fn(ui,filename)
        assert source.read_bytes()==filename.read_bytes()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
