"""Run in xvfb-run. A local fixture provides replies, all CAD, rendering and UI code is real."""
from pathlib import Path
import json
import os
import shlex
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver
from PIL import Image
from transfer import drop_files
from ruler import convert

RESPONDER = r'''
from pathlib import Path
import json,sys,time
q=json.load(sys.stdin)
p=q["prompt"]
if "等我取消" in p:
    time.sleep(30)
if "看图助手" in p:
    assert q["image"]
    if "F3D 当前视角快照" in p:
        assert "本机 STEP 几何测量数据" not in p
        print("已接收剖切视图")
        sys.exit()
    print("孔距为 80 × 40 毫米。")
elif "侧孔组合件" in p:
    steps=json.loads(Path("examples/side-hole.json").read_text())
    steps["stock"]=json.loads(Path("examples/stock.fpart").read_text())
    print(json.dumps(steps))
elif "Current geometry:" in p:
    assert "选中位置" in p
    print('{"operations":[{"type":"hole","x":0,"y":20,"diameter":8,"depth":0}]}')
else:
    if "参考图" in p and q["image"]:
        assert len(q["images"])==2
    print(Path("examples/plate.fpart").read_text())
'''


def exercise(ui, folder):
    app = ui.app
    assert app.mode == "view"
    app.focus_force()
    app.event_generate("<F1>")
    ui.wait(lambda:hasattr(app,"guide_window"))
    app.guide_window.tutorial.invoke()
    ui.idle()
    assert app.drawing[0].name=="快速上手.pdf" and app.drawing[1]==1 and app.drawing[2]>=14
    ui.button("下一页")
    ui.idle()
    assert app.drawing[1]==2
    app.focus_force()
    app.event_generate("<F1>")
    ui.wait(lambda:app.guide_window.winfo_exists())
    print("内置图文教程打开和翻页通过")
    help_dialog=app.guide_window
    next(b for b in help_dialog.actions if b["text"]=="填入例句").invoke()
    assert app.mode=="ai" and "圆柱凸台" in app.prompt.get("1.0","end") and not app.task
    print("打开帮助与填入中文示例，不自动发送通过")
    app.show_ai()
    result = ui.prompt("做一个四孔安装板", True)
    assert app.ai_part.depth == 12 and len(app.ai_part.holes) == 4
    start = (result/"model.step").read_bytes()
    ui.button("尺寸图")
    ui.idle()
    assert app.linked_view == app.file
    with ui.export_to(folder/"保存.pdf"):
        app.export()
    assert (result/"dimensions.pdf").read_bytes() == (folder/"保存.pdf").read_bytes()
    ui.button("返回三维")
    ui.view()
    print("中文生成、打开尺寸图和保存副本通过")

    app.load(folder/"保存.pdf")
    ui.idle()
    before = set(folder.iterdir())
    ui.button("图上测距")
    ui.pause(.3)
    ruler=app.ruler
    def point(x,y):
        pic=app.picture
        px,py=convert((pic.source.width*x/842,pic.source.height*y/595),*pic.transform)
        for ev in ("<ButtonPress-1>","<ButtonRelease-1>"):
            pic.event_generate(ev,x=round(px),y=round(py))
        ui.pause(.08)
    point(74.5,389)
    point(419.5,389)
    assert not ruler.scale and "像素" in ruler.answer.get()
    ruler.value.insert(0,"120")
    ruler.apply.invoke()
    assert ruler.scale and not ruler.points
    point(132,193.5)
    point(362,193.5)
    answer=ruler.answer.get().splitlines()[0]
    assert "≈" in answer and abs(float(answer.split()[-2])-80)<.7,answer
    app.escape()
    assert not app.ruler and not app.picture.find_withtag("ruler")
    print("PDF 选点校准与估算测距通过")
    ui.button("AI 读图")
    reader = app.reader
    reader.fill("等我取消")
    reader.run.invoke()
    ui.wait(lambda:reader.busy)
    reader.run.invoke()
    assert not app.task and not reader.busy and not reader.history
    reader.fill("孔距是多少")
    reader.run.invoke()
    ui.idle()
    assert "80 × 40" in reader.history[-1][1]
    assert set(folder.iterdir()) == before
    reader.transfer.invoke()
    assert not app.reader and app.mode=="ai" and app.refs.active.page==1
    assert "80 × 40" in app.prompt.get("1.0","end")
    print("取消、读图和带入建模通过")

    ui.pause(.25)
    pic=app.picture
    ui.button("框选读图")
    app.escape()
    assert not pic.select_callback
    pic.zoom(1.85)
    ui.pause(.2)
    pic.event_generate("<ButtonPress-1>",x=334,y=150)
    pic.event_generate("<B1-Motion>",x=284,y=260)
    pic.event_generate("<ButtonRelease-1>",x=284,y=260)
    ui.pause(.2)
    ui.button("框选读图")
    ui.pause(.15)
    for event,x,y in [("<ButtonPress-1>",635,390),("<B1-Motion>",216,127),("<ButtonRelease-1>",216,127)]:
        pic.event_generate(event,x=x,y=y)
        ui.pause(.1)
    r=app.reader
    assert r.region and not r.busy and not r.history and len(r.images)==1
    with Image.open(r.images[0]) as img:
        assert img.tobytes()==pic.source.crop(pic.selection).tobytes()
    r.run.invoke()
    ui.idle()
    assert len(r.history)==1
    r.transfer.invoke()
    assert app.reference==r.images[0] and len(app.refs.items)==1
    assert pic.selection is None and app.reader is None
    print("缩放平移后框选与局部图像一致，未混入原图")

    app.new_ai()
    assert drop_files(app," ".join(p.as_uri() for p in [result/"dimensions.pdf",result/"forma.png"]))=="copy"
    ui.wait(lambda:app.task or app.reference)
    ui.idle()
    assert len(app.refs.items)==2
    app.ai.clear_prompt()
    app.prompt.insert("1.0","等我取消")
    app.ai.send.invoke()
    ui.wait(lambda:app.task)
    app.cancel.invoke()
    assert not app.task and app.refs.active
    image_model = ui.prompt("参考两张图生成同一件，按标注",True)
    assert image_model != result and app.ai_record["mode"]=="image"
    ui.button("原图 2 张")
    assert len(app.refs.items)==2
    ui.button("三维模型")
    ui.view()
    print("多图拖入、取消和再生成通过")

    app.load(result/"model.step")
    ui.view()
    ui.button("测量")
    m = app.measurement
    ui.wait(lambda:m.window)
    ui.button("俯视")
    ui.pause(.7)
    ui.measurement_point(-40,20)
    ui.measurement_point(40,20)
    ui.wait(lambda:len(m.points)==2)
    assert abs(m.summary["distance"] - 80)<1e-6, m.text()
    m.to_ai()
    ui.idle()
    ui.view()
    assert app.ai_step==result/"model.step"
    text = app.prompt.get("1.0","end")
    assert "选中位置" in text and "80" in text
    edit = ui.prompt(text+"中点加一个直径 8 的通孔")
    assert edit!=result and (edit/"source.step").read_bytes()==start
    assert (edit/"model.step").read_bytes()!=start
    dialog=app.step_actions()
    dialog.toggle()
    dialog.commit()
    ui.view()
    assert app.result!=edit
    assert (app.result/"model.step").read_bytes()==start
    assert json.loads((app.result/"operations.json").read_text())["operations"][0]["suppressed"]
    app.previous_design()
    ui.view()
    assert app.result==edit and (result/"model.step").read_bytes()==start
    print("实点测距、按测量修改、停用和回退通过")
    ui.button("对比上一版")
    ui.view()
    panel=app.comparison
    assert panel.data["removed"]["bodies"]==1 and panel.data["added"]["bodies"]==0
    ui.button("只看变化")
    ui.view()
    with ui.export_to(folder/"按版本对比.csv"):
        app.export()
    assert "切除" in (folder/"按版本对比.csv").read_text()
    ui.button("返回模型")
    ui.view()
    assert not app.comparison and not panel.folder.exists()
    print("实体差异、彩色预览和导出明细通过")

    app.new_ai()
    app.prompt.insert("1.0","测试保留后续编辑")
    app.ai.send.invoke()
    assert app.task
    app.editor.insert("end","# 生成期间的输入")
    ui.idle()
    assert "# 生成期间的输入" in app.editor.get("1.0","end")
    assert app.result is None
    with patch("tkinter.messagebox.askyesno",return_value=False):
        app.open_design(result)
        assert app.result is None
    app.load(result/"design.json")
    ui.view()
    assert app.result==result and (result/"model.step").read_bytes()==start
    assert not ui.errors
    print("生成时继续编辑、拒绝丢弃修改和重开设计通过")

    app.new_ai()
    generated=ui.prompt("侧孔组合件",True)
    assert app.ai_step and app.ai_record["metrics"]["size"]==[100,70,24]
    package=folder/"底座.ff3d"
    with ui.export_to(package):
        app.save()
    assert package.is_file()
    app.new_ai()
    app.load(package)
    ui.view()
    assert app.result!=generated and (app.result/"model.step").read_bytes()==(generated/"model.step").read_bytes()
    assert app.ai_step==app.result/"model.step"
    ui.button("三视图")
    ui.idle()
    assert app.drawing[0]==app.result/"dimensions.pdf"
    ui.button("返回三维")
    ui.view()
    app.geometry("980x690+0+0")
    ui.pause(.4)
    for control in (app.ai.edit,app.ai.previous,app.ai.details,app.ai.send):
        assert control.winfo_ismapped(),control
        assert control.winfo_height()>=control.winfo_reqheight()-2,(control,control.winfo_height())
    app.geometry("1260x850+0+0")
    ui.pause(.4)
    dlg=app.step_actions()
    window,entries=dlg.edit_stock()
    entries["depth"].delete(0,"end")
    entries["depth"].insert(0,"15")
    ui.pause(.25)
    window.event_generate("<Return>")
    ui.pause(.15)
    assert dlg.stock.depth==15
    dlg.commit()
    ui.view()
    assert app.result!=generated and app.ai_record["metrics"]["size"]==[100,70,25]
    assert json.loads((app.result/"operations.json").read_text())["stock"]["depth"]==15
    assert json.loads((generated/"operations.json").read_text())["stock"]["depth"]==14
    with ui.export_to(folder/"改后.pdf"):
        app.export(".pdf")
    assert (folder/"改后.pdf").read_bytes()==(app.result/"dimensions.pdf").read_bytes()
    print("带侧孔的可编辑零件、保存和重开工程、改基体、看三视图与导出通过")

    ui.pause(.65)
    ui.button("剖切")
    ui.pause(.5)
    ui.button("问当前视图")
    ui.wait(lambda:app.reader,20)
    reader=app.reader
    assert reader.snapshot and not reader.model and not app.task
    with ui.export_to(folder/"剖视.png"):
        reader.save_view()
    assert (folder/"剖视.png").read_bytes()==reader.images[0].read_bytes()
    with Image.open(reader.images[0]) as shot:
        assert shot.width<app.winfo_width() and shot.height<app.winfo_height()
    reader.run.invoke()
    ui.idle()
    assert reader.history[-1][1]=="已接收剖切视图"
    reader.close()
    ui.button("俯视")
    ui.pause(.6)
    ui.button("问当前视图")
    ui.wait(lambda:app.reader,20)
    assert reader.images[0].read_bytes()!=app.reader.images[0].read_bytes()
    app.reader.close()
    print("剖切视图、另存图片和切换视角后重新取图通过")
    ui.pause(.65)
    screenshots = folder/"截图"
    assert not screenshots.exists()
    app.viewport.key("F12")
    ui.wait(lambda: list(screenshots.glob("*.png")),15)
    manual, = screenshots.glob("*.png")
    with Image.open(manual) as shot:
        assert shot.format=="PNG"
        shot.verify()
    print("手动 F12 截图保存在输出目录，读图预览保持临时文件通过")

    import shutil
    standalone=folder/"单件.step"
    shutil.copyfile(generated/"model.step",standalone)
    app.load(standalone)
    ui.view()
    ui.button("三视图")
    ui.idle()
    assert app.linked_view==standalone and app.drawing[0].is_file()
    with ui.export_to(folder/"临时三视图.pdf"):
        app.export()
    assert (folder/"临时三视图.pdf").read_bytes().startswith(b"%PDF-")
    ui.button("返回三维")
    ui.view()
    assert app.file==standalone
    print("外部 STEP 生成三视图、另存和返回三维通过")
    pieces=folder/"整批看图"
    pieces.mkdir()
    a,b,pic,pdf=(pieces/n for n in ("底座2.STP","底座10.step","参考图.png","孔位图.pdf"))
    for src,dst in ((standalone,a),(result/"model.step",b),(result/"forma.png",pic),
                    (result/"dimensions.pdf",pdf)):
        shutil.copyfile(src,dst)
    app.load(a)
    ui.view()
    ui.button("下一件")
    ui.view()
    assert app.file==b
    entry,table=app.browser.show()
    entry.insert(0,"座2")
    app.update()
    assert len(table.get_children())==1
    entry.focus_force()
    entry.event_generate("<Return>")
    ui.wait(lambda:app.file==a)
    ui.view()
    ordered=[b,pic,pdf,a]
    assert drop_files(app," ".join(p.as_uri() for p in ordered))=="copy"
    ui.wait(lambda:app.file==b)
    ui.view()
    ui.button("下一件")
    assert app.file==pic
    ui.button("下一张")
    ui.idle()
    assert app.file==pdf
    ui.button("下一份")
    ui.view()
    assert app.file==a
    ui.button("上一件")
    ui.idle()
    assert app.file==pdf and not app.task
    print("目录翻件、文件名搜索与拖入一批模型图纸逐份切换通过")
    app.new_ai()
    app.build(script="a=box(5,8,9)\nb=box(7,8,9)|move(20,0,0)")
    ui.view()
    step=app.result/"model.step"
    app.load(step)
    ui.view()
    app.inspect_source(step,"edit",selection="这次只改第二个零件")
    ui.wait(lambda:app.assembly)
    app.assembly.tree.selection_set("2")
    app.assembly.ask_ai()
    ui.wait(lambda:app.assembly is None and not app.task)
    ui.view()
    assert app.ai_record["metrics"]["bodies"]==1 and app.ai_step!=step
    assert "这次只改第二个零件" in app.prompt.get("1.0","end")
    print("装配体选择单件加工与保留读图回答通过")
    from part import Part, Hole
    plate=Part(holes=[Hole(-30,20,6,4,length=22,angle=-35)])
    panel=app.design
    assert panel.commit(plate,0)
    buttons=panel.mirror()
    buttons["四角"].invoke()
    app.update()
    assert panel.part==plate.mirror(0,"四角")
    panel.undo()
    assert panel.part==plate
    panel.redo()
    assert panel.part==plate.mirror(0,"四角")
    panel.rebuild()
    ui.view()
    assert app.mode=="part" and app.file.with_suffix(".step").is_file()
    print("四角镜像斜槽、撤销、重做和重建三维通过")
    printable=folder/"镜像.3mf"
    with ui.export_to(printable):
        app.export(".3mf")
    assert printable.is_file(),ui.errors
    app.load(printable)
    ui.view()
    assert app.file==printable and app.mesh_preview[1].stat().st_size>84
    assert app.browser.current()==printable and "3MF 网格" in app.status.get()
    print("3MF 导出、重新打开并在三维视窗显示通过")


def main():
    with tempfile.TemporaryDirectory(prefix="forma-desktop-test-") as work:
        folder = Path(work)
        fixture = folder/"reply.py"
        fixture.write_text(RESPONDER)
        with patch.dict(os.environ,{"FORMA_AI_COMMAND":shlex.join([sys.executable,str(fixture)]),
                                    "CC_SWITCH_DB":str(folder/"absent.db")}):
            with Driver(folder) as ui:
                exercise(ui,folder)
        assert not (folder/"absent.db").exists()


if __name__=="__main__":
    main()
