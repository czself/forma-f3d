"""Interactive image/PDF and 3D markup with no uploads."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image,ImageChops
from ui_driver import Driver, ROOT
import mark_data


def exercise(ui):
    app=ui.app
    page=ROOT/"docs/示例/02-沉孔槽板.pdf"
    original=page.read_bytes()
    app.load(page)
    ui.idle()
    ui.button("批注")
    win=app.markup
    pic=win.picture
    ui.wait(lambda:pic.transform is not None)
    def stroke(kind,xy,end):
        win.tools[kind].invoke()
        ui.pause(.08)
        x,y,w,h=pic.transform[1]
        for event,v in [("<ButtonPress-1>",xy),("<B1-Motion>",end),("<ButtonRelease-1>",end)]:
            pic.event_generate(event,x=round(x+v[0]*(w-x)),y=round(y+v[1]*(h-y)))
            ui.pause(.05)
    stroke("方框",(.67,.12),(.96,.44))
    win.color.set("蓝")
    stroke("箭头",(.48,.26),(.66,.31))
    win.text.set("请核对孔径和数量")
    stroke("文字",(.34,.17),(.34,.17))
    stroke("椭圆",(.22,.31),(.28,.4))
    stroke("画笔",(.22,.32),(.25,.44))
    assert len(win.items)==5 and win.items[2]["kind"]=="文字",win.items
    win.undo()
    win.undo()
    win.redo()
    for n in range(2):
        pic.zoom(1.4)
    ui.pause(.18)
    pic.fit()
    ui.pause(.18)
    text=win.items[2]
    stroke("移动",(.36,.19),(.39,.20))
    assert len(win.items)==4 and win.items[2]["xy"]!=text["xy"],win.items
    win.undo()
    ui.snap("114-图纸批注")
    paths=[ui.output/("评审"+ext) for ext in (".ffmark",".png",".pdf")]
    for i,name in enumerate(paths):
        with patch("mark_panel.filedialog.asksaveasfilename",return_value=str(name)):
            win.save(i==0)
        assert name.exists(),win.note.get()
    assert paths[2].read_bytes()[:5]==b"%PDF-"
    with Image.open(paths[1]) as img:
        assert img.size==pic.source.size and ImageChops.difference(img,pic.source.convert("RGB")).getbbox()
        desired=img.convert("RGB")
    loaded,marks=mark_data.load(paths[0])
    assert marks==win.items and loaded.tobytes()==pic.source.tobytes()
    win.close()
    app.load(paths[0])
    win=app.markup
    ui.pause(.2)
    assert win.items==marks
    win.buttons["问 AI"].invoke()
    ui.wait(lambda:app.reader)
    assert len(app.reader.images)==1 and not app.task and "逐项说明" in app.reader.query.get("1.0","end")
    with Image.open(app.reader.images[0]) as seen:
        assert not ImageChops.difference(seen,desired).getbbox()
    app.reader.close()
    next(row[1] for row in app.ui.file_commands() if row and row[0]=="继续批注")()
    assert app.markup.items==marks
    win=app.markup
    win.saved=[]
    win.ask()
    ui.wait(lambda:app.reader)
    app.reader.close()
    draft=app.mark_draft
    with patch("mark_panel.messagebox.askyesno",return_value=False) as prompt:
        app.close()
        assert prompt.call_args.args[0]=="批注尚未保存"
        assert app.winfo_exists() and app.mark_draft is draft
        app.load(paths[0])
        app.markup.ask()
        assert app.mark_draft is draft and not app.reader
        assert prompt.call_args.args[0]=="上次批注尚未保存"
        app.markup.close()
    app.markup_view(resume=True)
    assert app.markup.items==marks and app.markup.saved==[]
    app.markup.close()
    print("未保存的 AI 批注草稿在退出或被替换前可取消并恢复，通过")
    assert page.read_bytes()==original and app.mark_draft is None
    print("通过图纸批注、拖动、高倍缩放、撤销重做、工程与 PNG/PDF 另存、AI 单页预览后继续编辑")
    app.load(ROOT/"docs/示例/08-收纳盒装配.step")
    ui.view()
    ui.button("批注")
    ui.wait(lambda:app.markup.winfo_exists())
    assert app.markup.picture.source.width>540
    app.markup.close()
    ui.button("部件")
    ui.wait(lambda:app.assembly and app.assembly.picker and app.assembly.picker.window)
    ui.button("批注")
    ui.wait(lambda:app.markup.winfo_exists())
    assert not app.reader and not app.task
    app.markup.close()
    app.assembly.close()
    print("通过三维窗口和点选视图单独截图批注，未启动 AI 请求")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        with Driver(Path(tmp),sys.argv[1] if sys.argv[1:] else None) as ui:
            exercise(ui)
