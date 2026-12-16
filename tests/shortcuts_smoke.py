"""Xvfb only. Real input routing after focus moves to a nested renderer."""
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
from ui_driver import Driver, ROOT
from guide import guide
from workbench import popup


def xdo(*args):
    subprocess.run(["xdotool", *map(str,args)], timeout=5,check=True)


def exercise(ui):
    app=ui.app
    nav=app.ui
    route=nav.drawing_keys
    assert route.connection and route.actions
    # xdotool's text form of F9 can add Alt on Xvfb. Use its raw unmodified code.
    toggle=next(str(k[0]) for k,h in route.actions.items() if h==nav.toggle_mode and k[1]==0)

    def press(win,key):
        xdo("windowfocus","--sync",win,"key",key)
        ui.pause(.24)

    other=tk.Toplevel(app)
    entry=tk.Entry(other)
    entry.pack()
    app.update()
    entry.focus_force()
    ui.pause(.15)
    xdo("key","ctrl+i")
    ui.pause(.15)
    assert not getattr(app,"library_panel",None)
    other.destroy()
    print("独立窗口收到快捷键时不触发看图快捷键通过")

    app.geometry("981x690+0+0")
    ui.pause(.16)
    popup(app,[(str(i),lambda:None) for i in range(46)],nav.buttons["电控工具 ▾"])
    ui.pause(.18)
    assert app._popup.winfo_height()<app.winfo_screenheight()
    app._popup.unpost()
    help_window=guide(app)
    ui.pause(.16)
    assert help_window.winfo_height()<=app.winfo_screenheight()-35
    assert all(b.winfo_ismapped() for b in help_window.actions)
    help_window.destroy()
    print("长菜单自动分栏及帮助窗口可见性通过")

    model=ROOT/"docs/示例/08-收纳盒装配.step"
    app.load(model)
    ui.view()
    win=app.viewport.window
    assert win and nav.simple
    press(win,toggle)
    assert not nav.simple and app.viewport.window==win
    press(win,toggle)
    assert nav.simple and app.viewport.window==win
    press(win,"ctrl+i")
    d=app.library_panel
    assert d.winfo_exists() and d.source["path"]==str(model)
    d.destroy()
    print("普通三维子窗口内 F9 切换和 Ctrl+I 元件清单通过")

    ui.button("部件")
    ui.wait(lambda:app.assembly and app.assembly.picker and app.assembly.picker.window)
    board=app.assembly
    win=board.picker.window
    board.tree.selection_set("2")
    ui.pause(.2)
    visible=set(board.visible)
    press(win,"ctrl+i")
    assert app.library_panel.winfo_exists()
    app.library_panel.destroy()
    assert board.selection()=={2} and board.visible==visible
    press(win,"ctrl+shift+j")
    assert app.manual_qa_window.winfo_exists() and not app.manual_qa_window.files
    app.manual_qa_window.destroy()
    press(win,"ctrl+l")
    assert app.signal_log_dialog.winfo_exists() and app.signal_log_dialog.log is None
    app.signal_log_dialog.destroy()
    assert app.file==model and board.picker.window==win and board.visible==visible
    print("点选窗口打开清单、资料问答和日志，选择、可见状态与原窗口保持通过")
    board.close()
    ui.view()
    ui.button("测量")
    ui.wait(lambda:app.measurement and app.measurement.window)
    win=app.measurement.window
    press(win,toggle)
    assert not nav.simple and app.measurement.window==win
    press(win,"ctrl+shift+j")
    assert app.manual_qa_window.winfo_exists()
    app.manual_qa_window.destroy()
    assert not ui.errors
    print("三维测量中切换界面、打开资料问答通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(Path(temp),sys.argv[1] if sys.argv[1:] else None) as driver:
        exercise(driver)
