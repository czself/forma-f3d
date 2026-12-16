"""验证格式回读、异步单文件导出、多文件队列和停止行为。"""

from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch
from tkinter import filedialog
from ui_driver import Driver,ROOT
from step_design import native
from convert_model import convert


def run(ui,folder):
    app=ui.app
    base=ROOT/"docs/示例"
    src=folder/"通用底座.STEP"
    newer=folder/"通用底座.stp"
    shutil.copyfile(base/"06-侧孔底座.step",src)
    shutil.copyfile(base/"02-沉孔槽板.step",newer)
    old=src.read_bytes()
    app.load(src)
    ui.view()
    ui.button("转换格式")
    panel=app.conversion
    panel.folder.set(str(folder/"输出"))
    panel.format.set("IGES 实体")
    with patch.object(filedialog,"askopenfilenames",return_value=[str(newer),str(src)]):
        panel.add_button.invoke()
    assert len(panel.planned)==2
    assert panel.planned[-1][1].name=="通用底座-2.iges"
    panel.go.invoke()
    ui.wait(lambda:not panel.process)
    assert len(panel.results)==2,panel.notice.get()
    ui.pause(.3)
    ui.snap("98-转换格式")
    for key,target in panel.results.items():
        original=panel.planned[int(key)][0]
        out=folder/(target.stem+"重开.step")
        convert(target,out)
        assert native("inspect",original)["metrics"]["size"]==native("inspect",out)["metrics"]["size"]
    panel.go.invoke()
    assert panel.process
    panel.exit.invoke()
    assert not app.task and not list((folder/"输出").glob("*.iges.new"))
    assert len(list((folder/"输出").glob("*.iges")))==2
    panel.close()
    print("单文件操作、多选转换、同名文件保护、IGES 回读、取消任务通过")
    for ext in (".3mf",".svg",".obj",".stl",".glb",".png",".brep"):
        path=folder/("结果"+ext)
        with ui.export_to(path):
            app.export(ext)
        ui.idle()
        assert path.stat().st_size>20
    assert src.read_bytes()==old
    app.load(folder/"结果.3mf")
    ui.view()
    ui.button("转换格式")
    assert ".step" not in app.conversion.options
    app.conversion.folder.set(str(folder/"返回"))
    app.conversion.go.invoke()
    ui.idle()
    assert len(app.conversion.results)==1
    app.conversion.open.invoke()
    ui.view()
    assert app.file.suffix.lower()==".stl"
    print("STL、3MF、GLB、PNG、SVG、OBJ 和 BREP 导出，3MF 重新打开并转换到 STL 通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        with Driver(temp,sys.argv[1] if len(sys.argv)>1 else None) as ui:
            run(ui,Path(temp))

