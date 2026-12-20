"""Offline feature editor exercises on a single synthetic STEP block, with real rendering."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import ImageGrab

from ui_driver import Driver
from feature_tools import repeat
from feature_sketch import set_text
from part import Part
from step_design import native
from step_features import StepFeatures


def screenshot(ui, dialog, name):
    if not ui.photos:
        return
    ui.photos.mkdir(exist_ok=True,parents=True)
    ui.pause(.2)
    x,y=dialog.winfo_rootx(),dialog.winfo_rooty()
    region=x,y,x+dialog.winfo_width(),y+dialog.winfo_height()
    ImageGrab.grab(bbox=region,xdisplay=os.environ["DISPLAY"]).save(ui.photos/(name+".png"))


def visible(ui, window):
    ui.pause(.12)
    assert window.apply.winfo_ismapped()
    assert window.apply.winfo_rooty()+window.apply.winfo_height()<=window.winfo_screenheight()
    assert window.apply.winfo_rootx()+window.apply.winfo_width()<=window.winfo_screenwidth()
    if window.sketch:
        assert window.sketch.canvas.winfo_height()>75,window.geometry()
        assert window.sketch.canvas.winfo_width()>200


def preview(ui,window,expected=None,name=None):
    window.preview.invoke()
    ui.pause(.1)
    assert hasattr(window,"check"),window.tip.get()
    p=window.check
    ui.wait(lambda: p.proc is None)
    assert p.image,p.status.get()
    if expected is not None:
        assert abs(p.result["volume"]-expected)<1e-3,p.result
    if name:
        screenshot(ui,p,name)
    p.close()
    assert window.grab_current()==window
    return p.result


def exercise(ui):
    app=ui.app
    source=ui.output/"测试板.step"
    stock=Part(width=120,height=80,depth=12,corner=0,edge=0)
    v=native("part",source,stock.dumps())["metrics"]["volume"]
    old=source.read_bytes()
    app.load(source)
    ui.view()
    ui.button("添加特征")
    ui.wait(lambda:any(isinstance(w,StepFeatures) for w in app.winfo_children()))
    d=next(w for w in app.winfo_children() if isinstance(w,StepFeatures))
    ui.pause(.2)
    edit=d.form
    visible(ui,edit)
    edit.quick_buttons["extrude"].invoke()
    visible(ui,edit)
    board=edit.sketch
    start=board.points[0]
    x,y=board.view(start)
    cx,cy=board.view((12,0))
    board.canvas.event_generate("<Button-1>",x=round(x),y=round(y))
    board.canvas.event_generate("<B1-Motion>",x=round(cx),y=round(cy))
    board.canvas.event_generate("<ButtonRelease-1>",x=round(cx),y=round(cy))
    ui.pause(.14)
    assert board.points[0]==[12,0],board.points
    board.undo_btn.invoke()
    assert board.points[0]==[10,0]
    board.redo_btn.invoke()
    assert board.points[0]==[12,0]
    board.undo()
    board.insert_point()
    edit.apply.invoke()
    assert "共线" in edit.tip.get() and edit.winfo_exists()
    board.undo()
    board.choice.set("L 形")
    board.choice.event_generate("<<ComboboxSelected>>")
    ui.pause(.08)
    assert len(board.points)==6
    table=board.bulk()
    table.entry.delete("1.0","end")
    table.entry.insert("1.0","0 0\n1 1\n0 1\n1 0")
    table.confirm.invoke()
    assert table.winfo_exists()
    table.entry.delete("1.0","end")
    table.entry.insert("1.0","-6, -5\n6，-5；6 5\n-6 5")
    table.confirm.invoke()
    assert len(board.points)==4 and not table.winfo_exists()
    shape=board.resize_dialog()
    set_text(shape.sizes[0],18)
    shape.confirm.invoke()
    assert board.points[0]==[-9,-5]
    set_text(edit.entries["x"],-36)
    set_text(edit.entries["y"],18)
    set_text(edit.entries["depth"],4)
    set_text(board.vertex[0],-9)
    set_text(board.vertex[1],-6)
    board.set_btn.invoke()
    assert board.points[0]==[-9,-6]
    edit.toggle_kind.invoke()
    assert edit.sketch.points[0]==[-9,-6]
    v-=4*18*10.5
    preview(ui,edit,v)
    assert not d.operations
    edit.apply.invoke()
    assert len(d.operations)==1 and d.operations[0]["type"]=="extrude_cut"
    d.undo()
    assert not d.operations
    d.redo()
    print("轮廓拖点、撤销、粘贴、改大小、切除、直接预览和错误拦截通过")
    edit=d.edit(new=True)
    edit.quick_buttons["revolve"].invoke()
    visible(ui,edit)
    set_text(edit.entries["angle"],270)
    set_text(edit.entries["start"],35)
    screenshot(ui,edit,"201-旋转凸台")
    v+=math.pi*368*.75
    preview(ui,edit,v,"202-旋转预览")
    edit.apply.invoke()
    assert d.operations[-1]["type"]=="revolve"
    edit=d.edit(new=True)
    edit.quick_buttons["loft"].invoke()
    visible(ui,edit)
    edit.sketch.section.set("top_points")
    edit.sketch.section_changed()
    assert len(edit.sketch.points)==4
    set_text(edit.entries["x"],35)
    set_text(edit.entries["y"],18)
    set_text(edit.entries["depth"],7)
    screenshot(ui,edit,"203-放样凸台")
    edit.apply.invoke()
    v+=20*14*7*(1+.6+.6**2)/3
    edit=d.edit(new=True)
    edit.quick_buttons["sweep"].invoke()
    visible(ui,edit)
    set_text(edit.entries["x"],-11)
    set_text(edit.entries["y"],-20)
    set_text(edit.entries["corner"],12)
    edit.apply.invoke()
    assert "半径" in edit.tip.get() and edit.winfo_exists()
    set_text(edit.entries["corner"],3)
    edit.sketch.redraw()
    screenshot(ui,edit,"204-扫描路径")
    v+=math.pi*1.5**2*(42-12+math.pi*3)
    preview(ui,edit,v,"205-截面组合")
    edit.apply.invoke()
    assert len(d.operations)==4
    print("旋转 270 度、双截面放样、U 形扫描、弯曲半径和实际体积通过")
    edit=d.edit(new=True)
    set_text(edit.entries["x"],-40)
    set_text(edit.entries["y"],-20)
    wizard=edit.wizard()
    wizard.kind.set("锥形沉头孔")
    wizard.refresh()
    for key,value in [("shaft",3.8),("gap",.2),("head",8),("angle",90),("depth",0)]:
        set_text(wizard.entries[key],value)
    wizard.draw()
    screenshot(ui,wizard,"206-孔向导")
    wizard.confirm.invoke()
    visible(ui,edit)
    assert edit.value()["type"]=="countersink"
    assert edit.value()["x"]==-40 and edit.value()["y"]==-20
    set_text(edit.entries["plane"],12)
    edit.apply.invoke()
    arr=repeat(d)
    arr.choice.set("矩形阵列")
    arr.choice.event_generate("<<ComboboxSelected>>")
    ui.pause(.1)
    for key,value in [("count",2),("rows",2),("u",10),("v",10)]:
        set_text(arr.entries[key],value)
    v-=4*math.pi*(40+56/3)
    preview(ui,arr,v)
    assert len(d.operations)==5
    arr.apply.invoke()
    assert len(d.operations)==8
    d.undo()
    assert len(d.operations)==5
    d.redo()
    assert len(d.operations)==8
    screenshot(ui,d,"207-特征列表")
    d.commit()
    ui.view()
    assert app.result and app.ai_step and len(json.loads((app.result/"operations.json").read_text())["operations"])==8
    assert abs(native("inspect",app.ai_step)["metrics"]["volume"]-v)<1e-3
    assert source.read_bytes()==old
    archive=ui.output/"抽样.ff3d"
    with ui.export_to(archive):
        app.save()
    assert archive.exists()
    app.load(archive)
    ui.view()
    d=app.step_actions()
    assert len(d.operations)==8 and d.operations[2]["type"]=="loft"
    d.refresh(1)
    edit=d.edit()
    assert edit.value()["angle"]==270
    set_text(edit.entries["angle"],360)
    edit.apply.invoke()
    v+=92*math.pi
    d.refresh(3)
    d.toggle()
    v-=math.pi*1.5**2*(42-12+math.pi*3)
    d.commit()
    ui.view()
    assert abs(native("inspect",app.ai_step)["metrics"]["volume"]-v)<1e-3
    assert source.read_bytes()==old
    print("孔向导、矩形阵列、阵列预览、8 项特征重建、另存、离线重开、修改和停用重放通过")



def click(ui,picker,u=.5,v=.5):
    canvas=picker.canvas
    x=round(canvas.winfo_rootx()+canvas.winfo_width()*u)
    y=round(canvas.winfo_rooty()+canvas.winfo_height()*v)
    subprocess.run(["xdotool","mousemove",str(x),str(y),"click","1"],timeout=3,check=True)
    ui.pause(.2)


def pick_exercise(ui):
    app=ui.app
    source=ui.output/"壳体.step"
    stock=Part(width=120,height=80,depth=12,corner=0,edge=0)
    volume=native("part",source,stock.dumps())["metrics"]["volume"]
    old=source.read_bytes()
    app.load(source)
    ui.view()
    ui.button("添加特征")
    ui.wait(lambda:any(isinstance(w,StepFeatures) for w in app.winfo_children()))
    dialog=next(w for w in app.winfo_children() if isinstance(w,StepFeatures))
    edit=dialog.form
    popup=edit.locate()
    picker=popup.picker
    ui.wait(lambda:picker.window or picker.closed)
    assert picker.window,picker.msg.cget("text")
    picker.send("view","+X")
    ui.pause(.26)
    click(ui,picker)
    assert popup.face=="+X",picker.status.get()
    popup.mode.set("面中心")
    popup.recalc()
    assert popup.point==[60,0,6]
    popup.mode.set("点选位置")
    popup.recalc()
    set_text(popup.fields[0][1],5)
    popup.display()
    picker.send("view","iso")
    ui.pause(.2)
    screenshot(ui,popup,"213-模型上定位")
    popup.confirm.invoke()
    assert picker.closed and edit.value()["face"]=="+X"
    assert edit.value()["y"]==5 and edit.value()["z"]==6 and edit.value()["plane"]==60
    preview(ui,edit,volume-120*9*math.pi)
    edit.side.set("顶面")
    edit.fields()
    edit.quick_buttons["edge_fillet"].invoke()
    picker=edit.picker
    visible(ui,edit)
    ui.wait(lambda:picker.window or picker.closed)
    assert picker.window,picker.msg.cget("text")
    edit.apply.invoke()
    assert "点选" in edit.tip.get() and edit.winfo_exists()
    picker.send("view","+Z")
    ui.pause(.2)
    half=1.14*40/math.sqrt(120**2+80**2+12**2)
    click(ui,picker,v=.5+half)
    click(ui,picker,v=.5-half)
    assert len(picker.selected)==2,picker.status.get()
    assert {ref[4] for ref in picker.selected}=={12}
    picker.undo_btn.invoke()
    assert len(picker.selected)==1
    click(ui,picker,v=.5-half)
    assert len(picker.selected)==2
    picker.send("view","iso")
    ui.pause(.15)
    screenshot(ui,edit,"208-逐边圆角")
    preview(ui,edit,volume-240*(4-math.pi))
    edit.quick_buttons["pick_edge_chamfer"].invoke()
    assert len(edit.value()["edges"])==2
    set_text(edit.entries["distance"],3)
    preview(ui,edit,volume-1080,"209-局部倒角")
    edit.quick_buttons["pick_draft"].invoke()
    visible(ui,edit)
    assert not picker.selected
    picker.send("view","+X")
    ui.pause(.22)
    click(ui,picker)
    assert picker.selected[0][-3:]==[1,0,0]
    picker.send("view","iso")
    set_text(edit.entries["angle"],10)
    screenshot(ui,edit,"210-拔模")
    preview(ui,edit,volume-12**2*80*math.tan(math.radians(10))/2)
    edit.quick_buttons["pick_face_shell"].invoke()
    picker.clear_btn.invoke()
    picker.send("view","+Z")
    ui.pause(.22)
    click(ui,picker)
    assert picker.selected[0][-1]==1
    picker.send("view","iso")
    screenshot(ui,edit,"211-选面抽壳")
    preview(ui,edit,volume-116*76*10,"212-抽壳预览")
    edit.apply.invoke()
    assert picker.closed and picker.proc is None and not picker.root.exists()
    assert dialog.repeat_btn.instate(["disabled"])
    dialog.undo()
    assert not dialog.operations
    dialog.redo()
    assert len(dialog.operations)==1
    dialog.commit()
    ui.view()
    assert native("inspect",app.ai_step)["metrics"]["volume"]==volume-116*76*10
    archive=ui.output/"选面壳体.ff3d"
    with ui.export_to(archive):
        app.save()
    app.load(archive)
    ui.view()
    dialog=app.step_actions()
    edit=dialog.edit()
    picker=edit.picker
    ui.wait(lambda:picker.window or picker.closed)
    assert picker.window,picker.msg.cget("text")
    assert edit.value()["faces"]==dialog.operations[0]["faces"]
    set_text(edit.entries["thickness"],3)
    picker.send("view","-Z")
    ui.pause(.22)
    click(ui,picker)
    assert len(edit.value()["faces"])==2
    edit.apply.invoke()
    dialog.commit()
    ui.view()
    assert native("inspect",app.ai_step)["metrics"]["volume"]==volume-114*74*12
    assert source.read_bytes()==old
    print("模型上定位、提取面中心、侧向孔预览、VTK 实际点选、多选、撤销、倒圆倒角和拔模预览、抽壳、保存重开、改壁厚与增选开口通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
        pick_exercise(ui)
