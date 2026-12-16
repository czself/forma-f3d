"""STEP 装配扩展端到端回归。仅用临时生成的几何，不联网、不需要 AI。"""
import copy
import csv
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import tkinter as tk
from unittest.mock import patch

from ui_driver import Driver
from assembly_smoke import close_window
from part import Part
from step_design import native


def vectors(a,b):
    assert len(a)==len(b) and all(abs(x-y)<1.e-5 for x,y in zip(a,b)),(a,b)


def open_independent(ui,w):
    children=[]
    name=f"所选部件-{w.selected+1}-"
    with patch.object(ui.app.browser,"_watch",side_effect=lambda p,label:children.append(p)):
        w.controls["新窗口看原件"].invoke()
    child,=children
    folder=w.folder
    w.close()
    assert not folder.exists()
    def attached():
        assert child.poll() is None,"原件窗口未能打开"
        found=subprocess.run(["xdotool","search","--onlyvisible","--pid",str(child.pid),"--name","Forma"],
                             text=True,capture_output=True,timeout=4)
        for window in found.stdout.split():
            title=subprocess.run(["xdotool","getwindowname",window],text=True,capture_output=True,timeout=4)
            if name in title.stdout:
                return window
    try:
        ui.wait(attached,18)
        ui.pause(1)
        close_window(attached())
        ui.wait(lambda:child.poll() is not None,10)
        assert child.returncode==0
    finally:
        if child.poll() is None:
            try:
                os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError:
                pass
            child.wait(timeout=5)


def exercise(ui):
    d=ui.output
    base,old,new,bad=[d/n for n in ("托盘.step","方盒.step","圆角盒.stp","无法解析.step")]
    for path,dim in ((base,(160,160,7,8)),(old,(26,19,16,1)),(new,(28,22,23,6))):
        width,height,depth,corner=dim
        native("part",path,Part(width=width,height=height,depth=depth,corner=corner,edge=0).dumps())
    bad.write_text("ISO-10303-21;\n"+"?"*100)
    sources=[base,old,new,bad]
    original=[p.read_bytes() for p in sources]
    w=ui.app.start_layout(source=base)
    w.geometry("935x590+100+95")

    def idle(show=False):
        ui.wait(lambda:not w.busy)
        ui.pause(.09)
        if show:
            ui.wait(lambda:w.view.window)
    def dialog(key,size="760x520"):
        w.controls[key].invoke()
        dlg=w.modal
        assert dlg,w.note.get()
        dlg.geometry(size+"+175+126")
        ui.pause(.1)
        assert dlg.grab_current()==dlg
        return dlg
    def preview(dlg,snap=None,ok=True):
        before=(copy.deepcopy(w.parts),w.model,len(w.back),len(w.forward))
        dlg.preview.invoke()
        ui.wait(lambda:not dlg.busy and not w.busy)
        ui.pause(.08)
        assert before==(w.parts,w.model,len(w.back),len(w.forward))
        if ok:
            assert dlg.path and dlg.path.is_file() and dlg.view.window,dlg.note.get()
            assert not dlg.accept.instate(["disabled"]),dlg.note.get()
            assert native("inspect",dlg.path)["metrics"]["bodies"]==dlg.report["bodies"]
            if snap:
                ui.snap(snap)
        else:
            assert dlg.accept.instate(["disabled"]) and dlg.path is None,dlg.note.get()
    def commit(dlg):
        path=dlg.path
        n=len(w.back)
        dlg.accept.invoke()
        idle(True)
        assert w.modal is None and path==w.model and len(w.back)==n+1 and not w.forward
    def choose(dlg,path):
        with patch("layout_extra_ui.filedialog.askopenfilename",return_value=str(path)):
            dlg.choose_button.invoke()
    def undo_redo(before):
        after=copy.deepcopy(w.parts)
        w.controls["撤销"].invoke()
        idle()
        assert before==w.parts,w.note.get()
        w.controls["重做"].invoke()
        idle(True)
        assert after==w.parts,w.note.get()
    idle(True)
    assert all(btn.winfo_ismapped() and btn.winfo_width()>=btn.winfo_reqwidth() for btn in w.controls.values())
    w.add([old])
    idle()
    w.snap[2].invoke()
    idle()
    w.offset[0].set("52")
    w.rotation[2].set("90")
    w.controls["替换原件"].invoke()
    assert not w.modal and "应用位置" in w.note.get()
    w.apply_btn.invoke()
    idle(True)
    vectors(w.report["components"][1]["shift"],[52,0,7])
    pair=copy.deepcopy(w.parts)

    # Right-click on the actual Tk tree, choose solo and return using the toolbar.
    x,y,width,height=w.list.bbox("1")
    w.list.event_generate("<Button-3>",x=x+10,y=y+height//2)
    ui.pause(.08)
    menu=next(m for m in w.winfo_children() if isinstance(m,tk.Menu) and m.winfo_ismapped())
    ui.click(menu.winfo_id(),20,menu.yposition(0)+9)
    assert w.solo and w.grab_current()==w
    idle(True)
    assert Path(w.view.process.args[-1])==w.folder/"source-2.step"
    w.list.selection_set("0")
    ui.wait(lambda:w.selected==0 and w.view.window)
    assert Path(w.view.process.args[-1])==w.folder/"source-1.step"
    w.locate(1,solo=True)
    idle(True)
    ui.snap("layout-solo")
    w.controls["单独看"].invoke()
    idle(True)
    assert not w.solo and w.parts==pair and Path(w.view.process.args[-1])==w.model
    print("单独查看、切换原件、右键菜单与返回装配通过")

    dlg=dialog("阵列")
    dlg.count.set("3")
    dlg.steps[0].set("0")
    preview(dlg,ok=False)
    assert "非零" in dlg.note.get()
    dlg.steps[0].set("-52")
    dlg.preview.invoke()
    dlg.end.invoke()
    ui.pause(.18)
    assert not w.busy and w.modal is None and not w.pending and w.parts==pair
    dlg=dialog("阵列")
    dlg.count.set("3")
    dlg.steps[0].set("-52")
    preview(dlg,"layout-linear")
    assert dlg.report["bodies"]==4
    path=dlg.path
    dlg.steps[0].set("-50")
    assert not path.exists() and dlg.accept.instate(["disabled"])
    preview(dlg)
    commit(dlg)
    assert len(w.parts)==4 and w.parts[1]==pair[1] and w.parts[-1]["align"]==[None]*3
    vectors(w.report["components"][-1]["shift"],[-48,0,7])
    undo_redo(pair)
    w.undo()
    idle()
    assert w.parts==pair
    print("线性阵列、参数变化、取消预览及单步撤销重做通过")

    dlg=dialog("阵列")
    dlg.kind.set("circular")
    dlg.count.set("6")
    dlg.arc.set("360")
    dlg.origin[0].set("52")
    preview(dlg,ok=False)
    assert "旋转轴" in dlg.note.get(),dlg.note.get()
    dlg.origin[0].set("0")
    preview(dlg,"layout-circle")
    commit(dlg)
    assert len(w.parts)==7
    vectors(w.report["components"][4]["shift"],[-52,0,7])
    vectors(w.report["components"][4]["size"],[19,26,16])
    vectors(w.report["components"][2]["shift"],[26,45.033321,7])
    undo_redo(pair)
    array=copy.deepcopy(w.parts)
    print("圆周阵列、三维预览与实际放置坐标通过")

    w.locate(1)
    dlg=dialog("替换原件")
    choose(dlg,bad)
    preview(dlg,ok=False)
    assert w.parts==array and len(list(w.folder.glob("source-*.step")))==2
    choose(dlg,new)
    preview(dlg)
    assert len(list(w.folder.glob("source-*.step")))==3
    dlg.end.invoke()
    assert w.parts==array and len(list(w.folder.glob("source-*.step")))==2
    dlg=dialog("替换原件")
    choose(dlg,new)
    preview(dlg)
    commit(dlg)
    assert w.parts[1]==dict(array[1],asset=3) and w.parts[2:]==array[2:]
    vectors(w.report["components"][1]["size"],[22,28,23])
    vectors(w.report["components"][2]["shift"],[26,45.033321,7])
    undo_redo(array)
    w.undo()
    idle(True)
    assert w.parts==array
    dlg=dialog("替换原件")
    choose(dlg,new)
    dlg.all_same.set(True)
    dlg.rename.set(True)
    preview(dlg,"layout-replace")
    commit(dlg)
    assert w.parts[0]==array[0]
    for p,old_part in zip(w.parts[1:],array[1:]):
        assert p==dict(old_part,asset=4,name="圆角盒")
    vectors(w.report["size"],[160,160,30])
    undo_redo(array)
    print("坏件回退、预览放弃、单件与同源替换、对齐与历史通过")

    w.locate(0)
    w.label.set("=托盘")
    w.apply_btn.invoke()
    idle(True)
    dlg=dialog("明细表","650x410")
    assert len(dlg.summary.get_children())==2
    dlg.summary.selection_set("4")
    ui.wait(lambda:len(dlg.details.get_children())==6)
    dlg.details.selection_set("6")
    dlg.details.see("6")
    output=d/"明细.csv"
    with ui.export_to(output):
        dlg.export_button.invoke()
    with output.open(encoding="utf-8-sig",newline="") as stream:
        rows=list(csv.reader(stream))
    assert rows[1][1]=="'=托盘" and rows[2][:6]==["4","圆角盒","6","1","6","2、3、4、5、6、7"]
    ui.snap("layout-inventory")
    output.write_bytes(b"existing")
    with ui.export_to(output):
        dlg.export_button.invoke()
    assert output.read_bytes()==b"existing" and "未能保存" in dlg.note.get()
    dlg.solo.invoke()
    idle(True)
    assert w.selected==5 and w.solo
    dlg=dialog("明细表")
    dlg.details.selection_set("7")
    dlg.jump.invoke()
    idle(True)
    assert w.selected==6 and not w.solo
    print("明细、公式保护、防覆盖、实例定位与单独查看通过")

    saved=d/"托盘装配.ffasm"
    out=d/"托盘装配.step"
    with ui.export_to(saved):
        w.controls["保存装配"].invoke()
    idle()
    with ui.export_to(out):
        w.controls["导出 STEP"].invoke()
    idle()
    assert saved.is_file() and native("inspect",out)["metrics"]["bodies"]==7
    assert original==[p.read_bytes() for p in sources]
    before=copy.deepcopy(w.parts)
    w.close()
    for p in sources:
        p.unlink()
    w=ui.app.start_layout(project=saved)
    idle(True)
    assert w.parts==before and len(list(w.folder.glob("source-*.step")))==2
    w.locate(1)
    ui.snap("layout-result")
    open_independent(ui,w)
    print("STEP 导出、源文件无改动、ffasm 独立重开及原件独立窗口通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as d,Driver(d,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
