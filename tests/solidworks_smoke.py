"""Read the first 13 public samples in the pinned converter manifest, using existing local files."""
import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile
import json
from unittest.mock import patch
from zipfile import ZipFile
from ui_driver import Driver
from sw_import import READER
from step_design import native


def check_samples(samples):
    manifest = (READER / "samples/manifest.tsv").read_text().splitlines()[:13]
    for line in manifest:
        _, _, name, digest = line.split("\t")
        f=samples/name
        assert f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest()==digest, name


def test_open(ui, samples, folder):
    app=ui.app
    for name in ("C00_cube_10mm","C04_cube_hole_5mm","C10_cube_shell_1mm","C15_torus","keycap_r3_100_sculpted"):
        path=samples/"parts"/(name+".SLDPRT")
        app.load(path)
        ui.view()
        source, info = app.sw_files[app.file]
        assert source==path and info["complete"] and info["type"]=="step" and info["bodies"]==1, info
        assert native("inspect",app.file)["metrics"]["valid"]
        print(name, info["size"], info["notices"])
        if name.startswith("C04"):
            ui.snap("17-SW零件")
            ui.button("三视图")
            ui.idle()
            assert app.drawing[0].read_bytes().startswith(b"%PDF-")
            ui.snap("17-SW三视图")
            ui.button("返回三维")
            ui.view()
            with ui.export_to(folder/"副本.step"):
                ui.button("另存 STEP")
            assert (folder/"副本.step").read_bytes() == app.file.read_bytes()
            ui.button("AI 修改")
            ui.view()
            assert app.mode=="ai" and app.ai_step.is_file()
    keycap=samples/"parts/keycap_r1_100.SLDPRT"
    app.load(keycap)
    ui.idle()
    if (Path.home()/".local/share/forma-f3d/saved-mesh/0.3.3/sldkit").exists():
        ui.view("18-快速三维")
        source,info=app.sw_files[app.file]
        assert source==keycap and info["type"]=="mesh" and info["triangles"]==2324,info
        print("小零件自动回退到可旋转三维预览",info["triangles"])
        app.inspect_source(keycap,"sw_preview")
        ui.idle()
    assert app.file.suffix==".png"
    assert "测量" not in [b["text"] for b in app.tool_buttons]
    ui.snap("18-内嵌图片")
    assembly=samples/"asm-pickering120/Pickering120.SLDASM"
    app.load(assembly)
    ui.view()
    assert app.sw_files[app.file][1]["bodies"]==5
    actions={row[0]:row[1] for row in app.ui.file_commands() if row}
    pack=actions["打包装配"]()
    ui.wait(lambda:not pack.future)
    assert len(pack.table.get_children())==3 and "未收录 0" in pack.summary.get(),pack.note.get()
    ui.snap("115-打包装配")
    archive=folder/"装配包.zip"
    with patch("pack_panel.filedialog.asksaveasfilename",return_value=str(archive)):
        pack.save.invoke()
        ui.wait(lambda:not pack.future)
    assert archive.exists(),pack.note.get()
    with ZipFile(archive) as bundle:
        manifest=json.loads(bundle.read("装配清单.json"))
        assert manifest["已收录"]==3 and manifest["未收录"]==0
        assert bundle.testzip() is None and len(bundle.namelist())==4
        for file in manifest["文件"]:
            assert bundle.read(file["相对路径"])==(assembly.parent/file["文件"]).read_bytes()
    pack.close()
    ui.view()
    print("通过装配文件表、主文件及两份引用打包、逐字节回读")
    ui.button("部件")
    ui.wait(lambda:app.assembly)
    panel=app.assembly
    panel.tree.selection_set(["2","3"])
    panel.measure()
    ui.wait(lambda:not panel.proc)
    assert "1.4696" in panel.note.get(), panel.note.get()
    print(panel.note.get())
    ui.snap("19-SW装配")
    panel.explode()
    ui.wait(lambda:not panel.proc)
    ui.view("20-SW爆炸")
    panel.close()
    ui.view()
    incomplete=folder/"[样件] 缺少引用"
    incomplete.mkdir()
    for name in ("Body.SLDPRT", "Pickering120.SLDASM"):
        shutil.copyfile(assembly.parent/name, incomplete/name)
    app.load(incomplete/assembly.name)
    ui.view()
    info=app.sw_files[app.file][1]
    assert not info["complete"] and "缺少 4 个引用" in " ".join(info["notices"]),info
    forbidden={"AI 修改","另存 STEP","添加特征","测量","部件","三视图","AI 读图"}
    assert not forbidden.intersection({b["text"] for b in app.tool_buttons})
    ui.snap("21-缺少零件")
    pack=app.browser.pack(incomplete/assembly.name)
    ui.wait(lambda:not pack.future)
    assert "未收录 1" in pack.summary.get(),pack.note.get()
    with patch("pack_panel.messagebox.askyesno",return_value=False),patch("pack_panel.filedialog.asksaveasfilename") as chooser:
        pack.save.invoke()
        chooser.assert_not_called()
    for name in ("a","b"):
        sub=incomplete/name
        sub.mkdir()
        shutil.copyfile(assembly.parent/"Pin.SLDPRT",sub/"Pin.SLDPRT")
    pack.scan()
    ui.wait(lambda:not pack.future)
    pack.gaps.set(True)
    pack.render()
    assert len(pack.table.get_children())==1
    pack.assign.invoke()
    pack.choices.items.selection_set(1)
    pack.choices.apply.invoke()
    assert "未收录 0" in pack.summary.get(),pack.note.get()
    assert pack.data["rows"][-1]["path"].parent.name=="b"
    pack.close()
    print("缺失引用只开放预览，装配清单缺件提醒与手动消除重名冲突通过")
    app.load(samples/"asm-ltm4644/LTM4644.SLDASM")
    ui.view()
    assert app.sw_files[app.file][1]["bodies"]==97
    ui.button("部件")
    ui.wait(lambda:app.assembly)
    assert len(app.assembly.bodies)==97
    ui.snap("22-97个实体")
    app.assembly.close()
    ui.view()
    print("97 实体装配打开通过")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("samples",type=Path)
    parser.add_argument("--shots",type=Path)
    args=parser.parse_args()
    samples=args.samples.resolve()
    check_samples(samples)
    with tempfile.TemporaryDirectory() as work:
        with Driver(work,args.shots) as ui:
            test_open(ui,samples,Path(work))
    check_samples(samples)
