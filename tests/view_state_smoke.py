"""用合成书架和方块验证 VTK 三维命名视图。请在独立 Xvfb 中运行。"""
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver, ROOT
from mesh_fixture import bookshelf


def pause_dialog(ui,owner,action="button"):
    if action=="button":
        ui.button("命名视图")
    elif action=="tk":
        ui.app.focus_force()
        ui.pause(.1)
        ui.app.event_generate("<F8>")
    else:
        subprocess.run(["xdotool","key","--window",str(owner.window),"F8"],check=True,timeout=5)
    ui.wait(lambda:owner.views.dialog is not None,5)
    return owner.views.dialog


def save(ui,owner,name,action="button",snap=None):
    dlg=pause_dialog(ui,owner,action)
    dlg.name.set(name)
    dlg.save_btn.invoke()
    ui.wait(lambda:not dlg.pending)
    assert name in dlg.rows,dlg.status.get()
    result=dlg.rows[name]["state"]
    assert dlg.store.file.stat().st_mode & 0o777==0o600
    if snap:
        ui.snap(snap)
    dlg.dismiss()
    return result


def restore(ui,owner,name):
    win=pause_dialog(ui,owner)
    win.table.selection_set(str(win.names.index(name)))
    win.select()
    win.restore_btn.invoke()
    ui.wait(lambda:not owner.views.dialog or not win.pending)
    assert not owner.views.dialog,win.status.get()


def same(a,b):
    for k in ("selected","visible","amount","axis","ratio","reverse","edge","ghost"):
        assert a[k]==b[k],(k,a[k],b[k])
    ref=a["camera"]
    actual=b["camera"]
    for k in ("eye","target","up"):
        assert all(math.isclose(i,j,abs_tol=1e-8) for i,j in zip(ref[k],actual[k])),(k,ref[k],actual[k])
    for k in ("scale","angle","parallel"):
        assert math.isclose(ref[k],actual[k],abs_tol=1e-8)


def move_camera(ui,owner):
    x=owner.canvas.winfo_width()//2
    y=owner.canvas.winfo_height()//2
    subprocess.run(["xdotool","mousemove","--window",str(owner.window),str(x),str(y),
                    "mousedown","1","mousemove_relative","--","85","23","mouseup","1",
                    "click","4","click","4"],check=True,timeout=4)
    ui.pause(.45)


def fake_sw(ui,source,view,info):
    app=ui.app
    app.show_sw(source,view,info)
    ui.view()
    ui.button("部件")
    obj=app.mesh_panel
    ui.wait(lambda:obj.window and obj.version,20)
    return obj


def mesh(root,shots):
    source=root/"书架.SLDASM"
    source.touch()
    stage=root/"mesh"
    stage.mkdir()
    info=bookshelf(stage,source)
    with Driver(root,shots) as ui:
        m=fake_sw(ui,source,stage,info)
        assert not m.views.store.file.exists()
        pause_dialog(ui,m,"tk").dismiss()
        assert not m.views.store.file.exists()
        m.view(m.visible-{0,7})
        m.set_selection({1,2})
        m.section()
        m.step.set(27)
        m.flip()
        m.fade()
        m.edges()
        m.send("view","right")
        m.send("view","ortho")
        ui.pause(.3)
        move_camera(ui,m)
        first=save(ui,m,"侧面剖切","vtk")
        assert first["ratio"]==.27 and first["edge"] and first["reverse"]
        assert not first["camera"]["parallel"]
        m.reset()
        m.edges()
        m.send("view","iso")
        m.set_selection({4})
        m.explode()
        m.step.set(42)
        m.flush_drag()
        move_camera(ui,m)
        second=save(ui,m,"分开展示","button","117-命名视图")
        assert second["amount"]==.42 and second["camera"]["parallel"]
        ui.button("返回三维")
        ui.view()
        assert m.closed and not m.views.dialog and not m.views.binding
    with Driver(root,shots) as ui:
        m=fake_sw(ui,source,stage,info)
        m.search.set("层板")
        restore(ui,m,"侧面剖切")
        assert not m.search.get() and m.slider.winfo_ismapped()
        same(first,save(ui,m,"检验剖切"))
        ui.snap("118-恢复剖切")
        restore(ui,m,"分开展示")
        same(second,save(ui,m,"检验爆炸"))
        win=pause_dialog(ui,m)
        win.table.selection_set(str(win.names.index("分开展示")))
        with patch("view_state_panel.messagebox.askyesno",return_value=False):
            win.remove()
            assert "分开展示" in win.rows
        win.remove()
        assert "分开展示" not in win.rows and "侧面剖切" in win.rows
        win.dismiss()
        ui.app.geometry("896x637+0+0")
        ui.pause(.15)
        dlg=pause_dialog(ui,m,"tk")
        assert dlg.save_btn.winfo_ismapped() and dlg.table.winfo_height()>40
        dlg.table.selection_set(str(dlg.names.index("检验剖切")))
        with patch("view_state_panel.simpledialog.askstring",return_value="检查视图"):
            dlg.rename_btn.invoke()
        assert "检查视图" in dlg.rows and "检验剖切" not in dlg.rows
        assert dlg.grab_current() is dlg
        source.write_bytes(b"new")
        dlg.restore()
        assert "变化" in dlg.status.get(),dlg.status.get()
        dlg.dismiss()
        m.close()
        ui.view()
    print("合成装配跨窗口恢复旋转、缩放、反向剖切、爆炸、淡化、选择、可见性和边线；F8、删除取消、文件变更拦截通过")


def step(root,shots):
    code=root/"方块.forma"
    code.write_text('units("mm")\na=box(10,12,8)\nb=box(10,10,10)|move(17,0,0)\n'
                    'c=box(14,10,6)|move(0,15,0)\n')
    dest=root/"块"
    result=subprocess.run(["node",ROOT/"bin/forma-f3d.mjs","generate","--script",code,"--out-dir",dest],
                          capture_output=True,text=True,timeout=70)
    assert not result.returncode,result.stderr[:180]
    source=root/"三方块.STEP"
    shutil.copyfile(dest/"model.step",source)
    original=source.read_bytes()
    with Driver(root,shots) as ui:
        app=ui.app
        app.load(source)
        ui.view()
        ui.button("部件")
        ui.wait(lambda:app.assembly and app.assembly.picker and app.assembly.picker.version)
        p=app.assembly
        m=p.picker
        p.tree.selection_set("2")
        p.hide()
        p.tree.selection_set("1")
        m.section()
        m.section()
        m.slide(.2)
        m.flip()
        m.edges()
        m.fade()
        m.send("view","top")
        move_camera(ui,m)
        first=save(ui,m,"顶视剖面","tk")
        assert first["selected"]==[1] and first["visible"]==[1,3] and first["axis"]=="Y"
        m.clear()
        p.explode()
        p.tree.selection_remove(*p.tree.selection())
        second=save(ui,m,"方块展开")
        assert not second["selected"] and second["amount"]==.75
        p.close()
        ui.view()
    with Driver(root,shots) as ui:
        app=ui.app
        app.load(source)
        ui.view()
        ui.button("部件")
        ui.wait(lambda:app.assembly and app.assembly.picker and app.assembly.picker.version)
        p=app.assembly
        m=p.picker
        restore(ui,m,"顶视剖面")
        same(first,save(ui,m,"核对剖切"))
        restore(ui,m,"方块展开")
        same(second,save(ui,m,"核对爆炸"))
        dlg=pause_dialog(ui,m)
        p.close()
        ui.view()
        assert m.views.dialog is None and not dlg.winfo_exists()
    assert source.read_bytes()==original
    print("多实体 STEP 保存、重开、剖切 / 爆炸互切、多角度镜头、空选区和原件不变通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        photos=sys.argv[1] if sys.argv[1:] else None
        mesh(Path(folder),photos)
        step(Path(folder),photos)
