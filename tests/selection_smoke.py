"""Use actual X11 pointer events to test visible-surface selection and menus."""
from pathlib import Path
import subprocess
import sys
import tempfile

from ui_driver import Driver,ROOT
from mesh_fixture import bookshelf


def mouse(ui,p,*argv):
    subprocess.run(["xdotool",*map(str,argv)],check=True,timeout=6)
    ui.pause(.30)


def exercise(ui):
    a=ui.app
    a.load(ROOT/"docs/示例/08-收纳盒装配.step")
    ui.view()
    ui.button("部件")
    ui.wait(lambda:a.assembly and a.assembly.picker and a.assembly.picker.version)
    panel=a.assembly
    p=panel.picker
    ui.button("正视")
    ui.pause(.5)

    def go(x,y):
        w,h=p.canvas.winfo_width(),p.canvas.winfo_height()
        return ["mousemove","--window",p.window,int(w*x),int(h*y)]

    def drag(top,lw,bot,rw,*keys):
        down=[item for key in keys for item in ["keydown",key]]
        up=[item for key in reversed(keys) for item in ["keyup",key]]
        mouse(ui,p,*go(lw,top),*down,"mousedown",1,"sleep",".07",*go(rw,bot),"sleep",".09","mouseup",1,*up)

    ui.button("框选部件")
    ui.wait(lambda:p.box_mode)
    mouse(ui,p,*go(.07,.81),"mousedown",1,*go(.95,.05))
    ui.snap("132-框选")
    mouse(ui,p,"mouseup",1)
    assert not p.box_mode and panel.selection()=={1,2,3},(panel.selection(),a.status.get())
    drag(.57,.25,.84,.74,"Shift_L")
    assert panel.selection()=={1},(panel.selection(),a.status.get())
    drag(.13,.41,.34,.59,"Shift_L","Control_L")
    assert len(panel.selection())>1,(panel.selection(),a.status.get())
    panel.tree.selection_remove(*panel.tree.selection())
    ui.pause(.12)
    mouse(ui,p,*go(.5,.51),"click",3)
    ui.wait(lambda:hasattr(panel,"popup") and panel.popup.winfo_ismapped(),4)
    assert panel.selection()=={1},panel.selection()
    ui.snap("133-右键选件")
    menu=panel.popup
    assert menu.entrycget("修改并放回","state")=="normal"
    menu.unpost()
    menu.invoke("隐藏")
    ui.pause(.35)
    assert 1 not in panel.visible
    drag(.99,.01,.01,.99,"Shift_L")
    assert panel.selection()=={2,3},panel.selection()
    ui.button("边线")
    ui.pause(.38)
    drag(.01,.01,.99,.99,"Shift_L")
    assert panel.selection()=={2,3}
    ui.button("剖切")
    ui.pause(.35)
    ui.snap("134-棱线")
    panel.close()
    ui.view()
    print("STEP 左键拖框、Shift 多选、Ctrl 追加、三维右键与隐藏、过滤隐藏件及剖切棱线通过")

    source=ui.output/"书柜.SLDASM"
    source.touch()
    folder=Path(a.reference_dir.name)/"SolidWorks-books"
    folder.mkdir()
    info=bookshelf(folder,source)
    a.show_sw(source,folder,info)
    ui.view()
    ui.button("部件")
    p=a.mesh_panel
    ui.wait(lambda:p.version)
    ui.button("右视")
    ui.pause(.35)
    drag(.01,.01,.99,.99,"Shift_L")
    assert p.selected and p.selected<=p.visible and 0 in p.selected,(p.selected,a.status.get())
    # The rear board covers the internal shelves when viewed orthographically from behind.
    p.send("view","left")
    ui.pause(.35)
    drag(.01,.01,.99,.99,"Shift_L")
    assert 0 in p.selected and 7 not in p.selected,(p.selected,p.visible)
    ui.button("右视")
    ui.pause(.35)
    p.set_selection(set())
    mouse(ui,p,*go(.5,.5),"click",3)
    ui.wait(lambda:getattr(p,"popup",None) and p.popup.winfo_ismapped(),4)
    assert p.selected=={0},p.selected
    ui.snap("135-装配右键")
    p.popup.unpost()
    p.popup.invoke("单独看")
    ui.pause(.35)
    assert p.visible=={0}
    ui.button("全部显示")
    ui.button("轴测")
    ui.button("边线")
    ui.pause(.45)
    ui.snap("136-装配棱线")
    assert p.proc and p.window and not ui.errors
    print("本机合成装配网格按可见面框选，右键选择、单独看、恢复和棱线显示通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder,Driver(folder,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
