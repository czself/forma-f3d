"""End-to-end navigation using only local samples, with an isolated display."""
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver,ROOT
from transfer import drop_files

def exercise(ui):
    app=ui.app
    nav=app.ui
    sample=ROOT/"docs"/"示例"
    one=sample/"02-沉孔槽板.step"
    two=sample/"06-侧孔底座.step"
    pdf=sample/"02-沉孔槽板.pdf"
    pic=ROOT/"examples/shaft.png"
    ui.snap("00-首页")
    nav.files()
    ui.pause(.1)
    assert app._popup.winfo_ismapped()
    app._popup.unpost()
    app.receive_files([one,two,pdf,pic])
    ui.view("86-文件标签")
    assert nav.current==one and nav.paths==[one,two,pdf,pic]
    nav.tab_buttons[two].invoke()
    ui.view()
    assert nav.current==two and nav.original()==two
    nav.next_tab(1)
    ui.idle()
    assert nav.current==pdf
    nav.tab_buttons[pic].invoke()
    ui.pause(.1)
    assert nav.current==pic and app.picture.winfo_ismapped()
    nav.close_tab()
    ui.idle()
    assert nav.current==pdf and pic not in nav.paths
    nav.close_tab(one)
    assert nav.current==pdf and nav.paths==[two,pdf]
    nav.next_tab(-1)
    ui.view()
    app.nav["part"].invoke()
    ui.snap("87-零件页")
    app.nav["view"].invoke()
    ui.view()
    assert nav.current==two
    import pinned_files
    nav.pin(two)
    assert pinned_files.load()==[two] and pinned_files.location().stat().st_mode&0o777==0o600
    nav.start()
    assert two in nav.home.pinned_buttons
    app.update()
    listing=nav.pins()
    assert len(listing.grid_files.get_children())==1
    listing.destroy()
    nav.home.pinned_buttons[two].invoke()
    ui.view()
    assert nav.current==two
    nav.pin(two)
    assert not pinned_files.load()
    print("当前用户固定及取消常用文件、首页重开通过")
    nav.start()
    ui.snap("88-最近文件")
    assert app.surface==app.empty and nav.last==two
    nav.return_view()
    ui.view()
    print("批量拖入、切换标签、关标签、设计后回原图、首页最近文件通过")
    nav.search()
    ui.pause(.1)
    nav.search_entry.insert(0,"测距")
    ui.snap("89-找功能")
    first=nav.results.selection()[0]
    assert nav.results.item(first,"values")[1]=="测量"
    nav.search_entry.focus_force()
    nav.search_entry.event_generate("<Return>")
    ui.wait(lambda:app.measurement and app.measurement.window)
    app.measurement.back()
    ui.view()
    app.geometry("984x690+0+0")
    ui.pause(.2)
    assert all(b.winfo_width()>=b.winfo_reqwidth()-2 for b in app.toolbar.pack_slaves() if b.winfo_class()=="TButton")
    nav.more("更多")
    ui.snap("90-更多")
    assert app._popup.winfo_ismapped()
    app._popup.unpost()
    assert set(b["text"] for b in app.tool_buttons)==set(b["text"] for b in app.tool_buttons if b.winfo_ismapped())|set(b["text"] for group in nav.menu_items.values() for b in group)
    nav.assist()
    ui.wait(lambda:app.reader)
    assert app.reader.model==two and not app.task
    app.reader.close()
    print("搜索同义词并启动测量、小窗口显示所有操作、AI 就近问当前模型通过")
    target=ui.output/"保存副本.step"
    with ui.export_to(target):
        dict(app.browser.file_actions(nav.original()))["另存副本"]()
    ui.wait(lambda:not app.browser._copy)
    assert target.read_bytes()==two.read_bytes()
    with ui.export_to(two):
        app.export()
    assert ui.errors
    reason=ui.errors.pop()
    assert any(x in reason for x in ("File exists","已存在","已经存在")),reason
    assert target.read_bytes()==two.read_bytes()
    with patch.object(app.browser,"show_folder") as show:
        assert drop_files(app,"{"+str(sample)+"}")=="copy"
        ui.pause(.1)
        show.assert_called_once_with(sample)
    app.load(sample)
    ui.pause(.3)
    panel=app.browser.panel
    assert all(p in panel.files for p in (one,two,sample/"06-侧孔底座.ff3d"))
    ui.snap("91-文件列表")
    from file_browser import TREE
    app.geometry("1260x850+0+0")
    ui.pause(.22)
    panel.win.geometry("980x624+130+108")
    panel.change_scope(TREE, sample.parent)
    panel.entry.insert(0,"示例")
    panel.kind.set("STEP")
    ui.wait(lambda:not panel.searching)
    assert one in panel.visible and two in panel.visible and all(p.suffix==".step" for p in panel.visible),panel.visible
    ui.snap("116-子目录")
    panel.win.destroy()
    app.load(sample/"06-侧孔底座.ff3d")
    ui.view()
    assert nav.original()==sample/"06-侧孔底座.ff3d"
    ui.snap("92-可编辑示例")
    nav.return_view()
    ui.view()
    assert nav.original()==two
    print("另存原件副本与防覆盖、打开文件夹、离线工程后返回原件通过")
    nav.start()
    ui.pause(.12)
    def shortcut(label):
        card=nav.home.shortcuts[label]
        assert card.winfo_ismapped()
        card.event_generate("<Button-1>",x=8,y=8)
    with patch("tkinter.filedialog.askdirectory",return_value=str(sample.parent)):
        shortcut("找零件")
    panel=app.browser.panel
    ui.wait(lambda:not panel.searching)
    assert panel.scope.get()==TREE
    panel.entry.insert(0,"侧孔底座")
    ui.wait(lambda:two in panel.visible and one not in panel.visible)
    panel.win.destroy()
    with patch("tkinter.filedialog.askopenfilename",return_value=str(one)):
        shortcut("量尺寸")
    ui.wait(lambda:app.measurement and app.measurement.window)
    assert nav.current==one
    m=app.measurement
    combo=next(w for w in m.side.winfo_children() if w.winfo_class()=="TCombobox")
    combo.set("只选圆心")
    combo.event_generate("<<ComboboxSelected>>")
    ui.button("俯视")
    ui.pause(.6)
    ui.measurement_point(-40,20)
    ui.measurement_point(40,20)
    ui.wait(lambda:len(m.points)==2,6)
    assert all(pt["kind"]=="center" for pt in m.points) and abs(m.summary["distance"]-80)<1.e-6
    ui.snap("119-量孔距")
    print("首页量尺寸，示例沉孔槽板两孔圆心实测 80 mm")
    app.measurement.back()
    ui.view()
    nav.start()
    ui.pause(.12)
    with patch("tkinter.filedialog.askopenfilenames",return_value=(str(one),str(two))):
        shortcut("同窗对照")
    ui.wait(lambda:app.pair and app.pair.version)
    assert app.pair.paths==[one,two]
    app.pair.back()
    ui.view()
    nav.start()
    ui.pause(.12)
    with patch("tkinter.filedialog.askopenfilenames",return_value=(str(two),)), \
         patch("tkinter.filedialog.askopenfilename",return_value=""):
        shortcut("同窗对照")
    assert app.surface is app.empty and not app.pair
    with patch("tkinter.filedialog.askopenfilenames",return_value=(str(two),str(one))):
        nav.home.open.invoke()
    ui.view()
    assert nav.current==two and app.browser.batch==[two,one]
    print("首页搜索子文件夹、直接量尺寸、两图对照、取消和多选打开通过")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp,Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)

