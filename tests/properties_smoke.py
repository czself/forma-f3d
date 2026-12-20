"""用可手算的立方体组验证质量、质心、惯量和实体选择。"""
import sys
import csv
import subprocess
import tempfile
from ui_driver import Driver,ROOT
from step_design import native


def run(ui):
    app=ui.app
    d=ui.output
    plate=ROOT/"docs/示例/02-沉孔槽板.step"
    app.load(plate)
    ui.view()
    ui.button("质量属性")
    ui.idle()
    dialog=app.physical
    assert not dialog.report and len(dialog.bores)>=4
    dialog.rho.set("nan")
    dialog.all.invoke()
    assert "密度" in dialog.message.get() and not dialog.report
    dialog.rho.set("1.25")
    dialog.name.set("样件 A")
    dialog.all.invoke()
    expected=native("inspect",plate)["metrics"]
    report=dialog.report
    assert abs(report["massKg"]-expected["volume"]*1.25/1e6)<1e-9
    assert all(abs(x-y)<1e-6 for x,y in zip(report["centerMm"],expected["center"]))
    dialog.copy.invoke()
    assert "质量" in app.clipboard_get()
    ui.snap("99-质量属性")
    dialog.tabs.select(1)
    ui.pause(.1)
    with ui.export_to(d/"孔壁.csv"):
        dialog.save.invoke()
    assert len(list(csv.reader((d/"孔壁.csv").open(encoding="utf-8-sig"))))==len(dialog.bores)+1
    ui.snap("99-孔壁表")
    dialog.holes.selection_set(dialog.holes.get_children())
    mount=dialog.mount()
    ui.pause(.15)
    assert len(mount.part.holes)==4 and {h.diameter for h in mount.part.holes}=={10}
    mount.margin.set("10")
    mount.diameter.set("6.5")
    assert (mount.part.width,mount.part.height)==(100,60)
    ui.snap("169-按孔位做板")
    with ui.export_to(d/"安装板.fpart"):
        mount.save()
    with ui.export_to(d/"安装板.csv"):
        mount.csv()
    assert len((d/"安装板.csv").read_text(encoding="utf-8-sig").splitlines())==5
    mount.cancel()
    dialog.tabs.select(0)
    ui.pause(.1)
    dialog.ask_button.invoke()
    ui.wait(lambda:app.reader)
    assert "样件 A" not in app.reader.query.get("1.0","end")
    assert "重心" in app.reader.query.get("1.0","end") and app.reader.model==plate and not app.task
    app.reader.close()
    ui.view()
    print("几何重心、整圆孔壁列表、导出和本机质量摘要进入 AI 草稿通过")
    script=d/"two.forma"
    script.write_text('units("mm")\na=box(10,10,10)\nb=box(10,10,10)|move(20,0,0)\n')
    result=d/"异密度装配"
    subprocess.run(["node",ROOT/"bin/forma-f3d.mjs","generate","--script",script,"--out-dir",result],
                   check=True,timeout=45,capture_output=True)
    step=result/"model.step"
    app.load(step)
    ui.view()
    ui.button("部件")
    ui.wait(lambda:app.assembly)
    panel=app.assembly
    panel.tree.selection_set("1")
    panel.buttons["质量属性"].invoke()
    p=app.physical
    p.rho.set("1")
    p.name.set("样件 A")
    p.all.invoke()
    assert round(p.report["massKg"],6)==.001
    p.selection_only.set(False)
    p.refresh()
    assert round(p.report["massKg"],6)==.002
    for row,other in zip(p.report["inertiaKgMm2"],p.metrics["inertiaMm5"]):
        assert all(abs(a-b/1e6)<1e-6 for a,b in zip(row,other)),p.report
    right=max(p.parts,key=lambda key:p.parts[key]["center"][0])
    p.table.selection_set(str(right))
    p.rho.set("3")
    p.name.set("=test")
    p.some.invoke()
    cx=min(body["center"][0] for body in p.parts.values())
    assert abs(p.report["massKg"]-.004)<1e-8
    assert abs(p.report["centerMm"][0]-cx-15)<1e-8
    assert abs(p.report["inertiaKgMm2"][1][1]-(.004*100/6+.30))<1e-6,p.report
    with ui.export_to(d/"质量.csv"):
        p.save.invoke()
    assert "'=test" in (d/"质量.csv").read_text(encoding="utf-8-sig")
    p.destroy()
    panel.close()
    ui.view()
    print("不同密度、多选、总质量 0.004 kg、重心与惯量解析解、CSV 单元格保护通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        with Driver(temp,sys.argv[1] if len(sys.argv)>1 else None) as driver:
            run(driver)
