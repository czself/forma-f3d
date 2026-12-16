"""Test section preview and exports against a synthetic CAD model."""
import csv
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch
from PIL import ImageGrab
from ui_driver import Driver,ROOT


def done(ui,d):
    ui.wait(lambda:not d.command_id and not d.job,55)
    assert d.valid(),d.note.get()
    ui.pause(.25)


def capture(ui,d,name):
    if ui.photos:
        ui.photos.mkdir(parents=True,exist_ok=True)
        ui.pause(.4)
        x,y=d.winfo_rootx(),d.winfo_rooty()
        ImageGrab.grab(bbox=(x,y,x+d.winfo_width(),y+d.winfo_height()),
                       xdisplay=os.environ["DISPLAY"]).save(ui.photos/(name+".png"))


def exercise(ui):
    a=ui.app
    part=ROOT/"docs/示例/02-沉孔槽板.step"
    original=part.read_bytes()
    a.load(part)
    ui.view()
    ui.button("剖面图")
    ui.idle()
    d=a.section_dialog
    assert d
    done(ui,d)
    assert d.data["axis"]=="Z" and d.data["value"]==8
    d.position.set("nan")
    assert not d.valid() and d.buttons["DXF"].instate(["disabled"])
    d.position.set("13")
    d.start()
    done(ui,d)
    assert d.data["items"][0]["loops"]==6
    capture(ui,d,"129-剖面图")
    d.pic.zoom(5.)
    ui.wait(lambda:d.pic.paper.ready)
    assert d.pic.paper.path==d.out/"section.pdf"
    d.pic.fit()
    for name,ext in (("PDF","pdf"),("DXF","dxf"),("PNG","png"),("明细","csv")):
        dest=ui.output/("剖面图."+ext)
        with patch("section_panel.filedialog.asksaveasfilename",return_value=str(dest)):
            d.buttons[name].invoke()
            assert dest.is_file(),d.note.get()
            before=dest.read_bytes()
            d.save(name)
            assert before==dest.read_bytes()
    with (ui.output/"剖面图.csv").open(encoding="utf-8-sig",newline="") as f:
        exported=list(csv.reader(f))
    assert len(exported)==2 and exported[1][0:2]==["Z","13.0"] and exported[1][6]=="6"
    for axis in "XY":
        d.axis.set(axis)
        d.orient()
        done(ui,d)
        assert d.data["axis"]==axis and d.data["value"]==0
    d.scale.set(.6)
    ui.pause(.1)
    done(ui,d)
    assert d.data["value"]==8
    d.geometry("900x565+6+3")
    ui.pause(.2)
    capture(ui,d,"130-小窗剖面")
    d.start()
    d.cancel()
    assert not d.pending and not d.job and d.valid()
    d.buttons["AI"].invoke()
    ui.wait(lambda:a.reader and a.reader.section)
    r=a.reader
    assert len(r.images)==1 and r.images[0].is_file() and not r.model and not r.toggle
    assert part.name not in r.prompt("比较") and "剖面" in r.prompt("比较")
    assert not a.section_dialog and not d.root_dir.exists()
    r.close()
    print("剖面三轴、坐标和滑块、放大重绘、停止计算、四种导出防覆盖及只附剖面问答通过")
    for kind in ("pdf","dxf"):
        a.load(ui.output/("剖面图."+kind))
        ui.idle()
        assert a.drawing[0].suffix=="."+kind and a.picture.source
    script="""from pathlib import Path
import sys
sys.path.append(str(Path.home()/'.local/share/forma-f3d/python'))
import ezdxf,json
doc=ezdxf.readfile(sys.argv[1])
items=list(doc.modelspace())
assert doc.units==4 and all(i.closed and i.dxf.layer=='BODY_1' for i in items)
print(json.dumps([len(items),max(x for i in items for x,y in i.get_points('xy'))]))"""
    result=subprocess.run(["/usr/bin/python3","-c",script,ui.output/"剖面图.dxf"],capture_output=True,text=True,timeout=10)
    assert result.returncode==0 and json.loads(result.stdout)==[6,60],result.stderr[-160:]
    assert part.read_bytes()==original
    print("导出后在软件内重开 PDF 与 DXF，回读 6 条闭合轮廓、毫米单位、真实坐标和图层通过")
    a.load(ROOT/"docs/示例/08-收纳盒装配.step")
    ui.view()
    ui.button("部件")
    ui.wait(lambda:a.assembly and a.assembly.picker and a.assembly.picker.version)
    panel=a.assembly
    panel.tree.selection_set("3")
    panel.picker.section()
    ui.button("剖面图")
    d=a.section_dialog
    done(ui,d)
    assert d.data["axis"]=="X" and len(d.data["items"])==3
    capture(ui,d,"131-装配剖面")
    d.scope.set("仅所选")
    d.combo.event_generate("<<ComboboxSelected>>")
    done(ui,d)
    assert [i["id"] for i in d.data["items"]]==[3]
    d.scope.set("全部实体")
    d.axis.set("Z")
    d.orient()
    done(ui,d)
    old=d.out
    d.position.set("36")
    d.start()
    ui.wait(lambda:not d.job)
    assert d.out==old and "没有截到" in d.note.get() and not d.valid(),d.note.get()
    d.position.set("41")
    d.start()
    done(ui,d)
    d.buttons["AI"].invoke()
    ui.wait(lambda:a.reader)
    assert not a.reader.selection and a.reader.section and not a.reader.toggle
    a.reader.close()
    assert a.assembly is panel and panel.picker.cut=="X"
    print("从装配继承剖切位置、按所选实体重算、空剖面回退、问答和恢复原装配通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder,Driver(folder,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
