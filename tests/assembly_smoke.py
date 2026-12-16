"""Mechanical QA with overlapping and non-overlapping generic blocks."""
import csv
import json
import os
import subprocess
import sys
import tempfile

from ui_driver import Driver,ROOT
from step_design import native
from assembly import ColoredScene, part_label
from unittest.mock import patch

def close_window(window):
    # A real window manager requests WM_DELETE_WINDOW. On bare Xvfb, xdotool
    # windowclose destroys the X resource without letting Tk release F3D.
    import ctypes as ct
    class Event(ct.Structure):
        _fields_=[("type",ct.c_int),("serial",ct.c_ulong),("sent",ct.c_int),
                  ("display",ct.c_void_p),("window",ct.c_ulong),("kind",ct.c_ulong),
                  ("format",ct.c_int),("data",ct.c_long*5),("pad",ct.c_long*24)]
    x=ct.CDLL("libX11.so.6")
    x.XOpenDisplay.restype=ct.c_void_p
    x.XInternAtom.restype=ct.c_ulong
    screen=ct.c_void_p(x.XOpenDisplay(None))
    assert screen
    try:
        event=Event(type=33,display=screen,window=int(window),format=32,
                    kind=x.XInternAtom(screen,b"WM_PROTOCOLS",False))
        event.data[0]=x.XInternAtom(screen,b"WM_DELETE_WINDOW",False)
        assert x.XSendEvent(screen,ct.c_ulong(int(window)),False,ct.c_long(0),ct.byref(event))
        x.XFlush(screen)
    finally:
        x.XCloseDisplay(screen)


def exercise(ui):
    app=ui.app
    d=ui.output
    code=d/"示例.forma"
    code.write_text('units("mm")\na=box(10,10,10)\nb=box(10,10,10)|move(8,0,0)\n'
                    'c=box(10,10,10)|move(0,10,0)\nd=box(10,10,10)|move(0,0,25)\n'
                    'e=box(2,2,2)|move(1,0,0)\n')
    dest=d/"三维练习"
    result=subprocess.run(["node",ROOT/"bin/forma-f3d.mjs","generate","--script",code,"--out-dir",dest],
                          capture_output=True,text=True,timeout=70)
    assert not result.returncode,result.stderr[:200]
    s=dest/"model.step"
    a=native("inspect",s)
    bodies={i:a["parts"][f"实体 {i}"] for i in range(1,6)}
    names=ColoredScene(dest/"model.glb",bodies).names
    ids={name:i for i,name in names.items()}
    app.load(s)
    ui.view()
    ui.button("部件")
    ui.wait(lambda:app.assembly)
    panel=app.assembly
    assert len(panel.bodies)==5
    ui.wait(lambda:panel.picker is not None and panel.picker.window)
    picker=panel.picker
    picker.send("view","top")
    panel.tree.selection_remove(*panel.tree.selection())
    ui.pause(.48)
    # In the top view, the center is inside block b (world X=4,Y=5 touches an edge).
    w,h=picker.winfo_width(),picker.winfo_height()
    ui.click(picker.window,w*.5,h*.61)
    assert len(panel.selection())==1,panel.selection()
    clicked=panel.selection().copy()
    panel.hide()
    assert len(panel.visible)==4 and panel.visible.isdisjoint(clicked)
    picker.undo()
    assert len(panel.visible)==5
    picker.section()
    picker.slide(.1)
    picker.flip()
    assert picker.cut=="X" and picker.reverse
    picker.clear()
    picker.send("view","iso")
    picker.capture("save")
    ui.wait(lambda:list((ui.output/"截图").glob("*.png")))
    assert not app.reader
    picker.clear()
    panel.tree.selection_set("1")
    ui.pause(.1)
    print("通过 STEP 实体点选、高亮、隐藏、撤销、换轴剖切、截图和恢复")
    for chosen in [("1",),("2","3")]:
        panel.tree.selection_set(*chosen)
        previous = getattr(app,"layout",None)
        panel.assemble_selected()
        ui.wait(lambda:getattr(app,"layout",None) is not previous and not app.layout.busy)
        dlg=app.layout
        assert len(dlg.parts)==1,dlg.note.get()
        assert dlg.parts[0]["name"]==(part_label(panel.names[1]) if len(chosen)==1 else "已选 2 个实体")
        assert native("inspect",dlg.model)["metrics"]["bodies"]==len(chosen)
        with patch("layout_panel.messagebox.askyesno",return_value=True):
            dlg.close()
        assert app.assembly is panel and not panel.proc and app.grab_current() is None
    panel.tree.selection_set("1")
    print("通过从 STEP 单选及多选加入装配，保留易读名称并返回原文件")
    dialog=panel.check_all()
    dialog.limit.set("-1")
    dialog.start()
    assert not dialog.busy
    dialog.limit.set("15.5")
    dialog.start()
    dialog.start()
    assert not dialog.busy and not panel.proc
    dialog.start()
    ui.wait(lambda:not dialog.busy)
    assert dialog.report and dialog.report["complete"],dialog.note.get()
    assert dialog.report["total"]==10
    pairs={frozenset((names[row["i"]],names[row["j"]])):row for row in dialog.report["pairs"]}
    assert pairs[frozenset("ab")]["overlap"]==200 and pairs[frozenset("ae")]["overlap"]==8
    assert pairs[frozenset("ac")]["status"]=="touch"
    assert pairs[frozenset("ad")]["status"]=="near" and pairs[frozenset("ad")]["distance"]==15
    assert frozenset("de") not in pairs
    dialog.filter.set("干涉")
    dialog.populate()
    assert len(dialog.table.get_children())==2
    ui.snap("97-批量干涉")
    report=d/"检查.csv"
    with ui.export_to(report):
        dialog.export()
    with report.open("r",encoding="utf-8-sig") as f:
        assert len(list(csv.reader(f)))==len(pairs)+3
    dialog.ask_button.invoke()
    ui.wait(lambda:app.reader)
    r=app.reader
    assert r.kind=="parts" and len(r.selection)==2 and "200" in r.query.get("1.0","end")
    assert native("inspect",r.model)["metrics"]["bodies"]==2 and not app.task
    ui.snap("98-只问两件")
    r.close()
    dialog=panel.check_all()
    assert dialog.scope.get()=="列表所选"
    dialog.start()
    ui.wait(lambda:not dialog.busy)
    assert dialog.report["total"]==1
    dialog.show_button.invoke()
    ui.wait(lambda:panel.proc is None)
    ui.view("99-定位干涉")
    assert panel.visible=={ids["a"],ids["b"]}
    picker.capture("ask")
    ui.wait(lambda:app.reader)
    assert len(app.reader.selection)==2
    app.reader.close()
    print("批量干涉、包含实体、接触、间距、取消重算、CSV、所选实体问答与定位通过")
    # An independent window must receive the geometry even when this one is immediately closed.
    processes=[]
    watch=app.browser._watch
    app.browser._watch=lambda p,label:processes.append(p)
    panel.buttons["单独打开"].invoke()
    ui.wait(lambda:processes)
    panel.close()
    app.browser._watch=watch
    child=processes[0]
    def attached():
        if child.poll() is not None:
            raise AssertionError("独立窗口异常退出")
        matches=subprocess.run(["xdotool","search","--onlyvisible","--pid",str(child.pid),"--name","Forma"],
                               text=True,capture_output=True).stdout.split()
        for window in matches:
            title=subprocess.run(["xdotool","getwindowname",window],text=True,capture_output=True).stdout
            if "所选部件-2.step" in title:
                return window
        return None
    try:
        ui.wait(attached,12)
        window=attached()
        ui.pause(1)
        assert child.poll() is None
        close_window(window)
        ui.wait(lambda:child.poll() is not None,8)
        assert child.returncode==0,child.returncode
    finally:
        if child.poll() is None:
            try:
                os.killpg(child.pid,15)
            except ProcessLookupError:
                pass
        child.wait(timeout=4)
    print("独立 STEP 窗口在装配面板关闭并清理临时文件后仍能显示通过")
    inputs=[dict(path="三维练习",scanIds=sorted(ids.values()),clearanceMm=15.5),
            dict(path="三维练习",scanIds=[1,1]),dict(path="三维练习",pair=[1,2],scanIds=[3,4]),
            dict(path="三维练习",scanIds=[1,2],clearanceMm=True),dict(path="三维练习",clearanceMm=1),
            dict(path="三维练习",densityGcm3=True),dict(path="三维练习",densityGcm3=-1),
            dict(path="三维练习",densityGcm3=1.5,scanIds=[1,2]),dict(path="三维练习",densityGcm3=1.5)]
    lines="\n".join(json.dumps({"jsonrpc":"2.0","method":"tools/call","id":i,
                    "params":{"name":"inspect_model","arguments":args}}) for i,args in enumerate(inputs))
    p=subprocess.run([sys.executable,ROOT/"bin/forma-f3d-mcp.py"],env=dict(os.environ,FORMA_WORKSPACE=str(d)),
                     input=lines+"\n",text=True,capture_output=True,timeout=20)
    responses=[json.loads(x)["result"] for x in p.stdout.splitlines()]
    assert len(responses)==len(inputs) and all(item["isError"] for item in responses[1:-1])
    ps=json.loads(responses[-1]["content"][0]["text"])["physical"]
    assert round(ps["massKg"],7)==.006012,ps
    assert json.loads(responses[0]["content"][0]["text"])["pairs"]==list(pairs.values())
    print("AI 助手本地工具的批量干涉与输入限制通过")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
