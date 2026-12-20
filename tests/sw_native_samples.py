"""只读检查本机安装的 sld2step 样件（使用原清单的 SHA256）。"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver, ROOT
from mesh_scene import Index, dimensions
from sw_import import READER


def verify(folder):
    samples=[]
    for line in (READER/"samples/manifest.tsv").read_text().splitlines():
        _,_,file,digest=line.split("\t")
        path=folder/file
        assert path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==digest, file
        samples.append(path)
    return samples


def check_mesh(files):
    for f in files:
        if f.suffix.lower()!=".sldasm":
            continue
        with tempfile.TemporaryDirectory() as temp:
            def run(script,*args):
                return json.loads(subprocess.check_output(["/usr/bin/python3","-I",ROOT/"bin"/script,f,*args],
                                  stderr=subprocess.PIPE,timeout=70))
            data=run("sw_metadata.py")
            meta=run("sw_mesh.py",temp,"--configuration="+data["active"])
            index=Index(Path(temp)/"view.glb")
            assert data["total"]==meta["count"]==len(index.nodes)==sum(r[2] for r in data["bom"])
            assert not meta["missing"] and not meta["gaps"]
            assert meta["hiddenCount"]==data["hidden"] and meta["skipped"]==data["suppressed"]
            assert len(index.stored)+data["hidden"]==len(index.nodes)
            size=dimensions(index.bounds)
            saved=[float(v) for v in data["configs"][0][5].split(" × ")]
            assert max(abs(a-b) for a,b in zip(size,saved))<.025,(size,saved)
            if meta["count"]==97:
                # This fixture actually saves 12 repeated transforms. All occurrences must survive.
                assert meta["groups"]==2 and meta["repeats"]==12
                assert sum("同位" in r[3] for r in data["components"])==24
            print(f.name,meta["count"],size,"保存范围核对通过")


def check_ui(folder,ui):
    app=ui.app
    part=folder/"parts/C04_cube_hole_5mm.SLDPRT"
    app.inspect_source(part,"sw_mesh")
    ui.view()
    ui.button("设计树")
    dialog=app.sw_inspector
    ui.wait(lambda:not dialog.job.proc)
    assert dialog.tab=="features" and len(dialog.indices)==28, dialog.status.get()
    dialog.query.set("D1")
    ui.wait(lambda:len(dialog.indices)==1)
    assert dialog.report["features"][dialog.indices[0]][3]=="D1 = 10"
    dialog.query.set("")
    ui.wait(lambda:len(dialog.indices)==28)
    features=dialog.report["features"]
    sketch=next(i for i,r in enumerate(features) if r[2]=="33")
    parent=next(i for i,r in enumerate(features) if r[2]=="46")
    assert dialog.tree.parent(str(sketch))==str(parent),features
    ui.snap("SW-零件设计树")
    dialog.close()
    path=folder/"asm-ltm4644/LTM4644.SLDASM"
    app.inspect_source(path,"sw_mesh")
    ui.view("SW-装配快速三维")
    ui.button("装配明细")
    doc=app.sw_inspector
    ui.wait(lambda:not doc.job.proc)
    assert doc.tab=="bom" and len(doc.indices)==2,doc.status.get()
    doc.order(2)
    assert doc.report["bom"][doc.indices[0]][2]==1
    doc.query.set("ball")
    ui.wait(lambda:len(doc.indices)==1)
    output=ui.output/"parts.csv"
    with patch("properties_panel.filedialog.asksaveasfilename",return_value=str(output)):
        doc.buttons["导出 CSV"].invoke()
    with output.open(encoding="utf-8-sig") as stream:
        assert list(csv.reader(stream))[1][2]=="96"
    doc.choose("components")
    ui.wait(lambda:len(doc.indices)==97)
    doc.tree.selection_set("25")
    ui.pause(.2)
    assert doc.buttons["打开原件"].instate(["!disabled"])
    with patch.object(app.browser,"open_new") as new:
        doc.buttons["打开原件"].invoke()
        assert new.call_args.args[0].name=="LTM4644-Ball.SLDPRT"
    ui.snap("SW-装配树")
    doc.buttons["定位到三维"].invoke()
    ui.wait(lambda:app.mesh_panel and app.mesh_panel.window)
    panel=app.mesh_panel
    assert len(panel.selected)==1
    assert list(panel.index.nodes[next(iter(panel.selected))].path)==doc.report["components"][25][-1]
    ui.snap("SW-定位部件")
    ui.button("装配明细")
    doc=app.sw_inspector
    ui.wait(lambda:not doc.job.proc)
    doc.tree.selection_set(str(next(i for i,r in enumerate(doc.report["bom"]) if r[2]==96)))
    ui.pause(.2)
    doc.locate()
    ui.wait(lambda:len(panel.selected)==96)
    panel.isolate()
    ui.wait(lambda:len(panel.visible)==96)
    ui.snap("SW-同件联选")
    panel.close()
    ui.view()
    doc=ui.app.sw_inspector
    assert not doc
    ui.button("设计树")
    app.sw_inspector.close()
    ui.pause(.2)
    assert not app.sw_inspector
    print("设计树、明细、原件、批量定位、筛选导出、读取取消通过")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("samples",type=Path)
    parser.add_argument("--shots",type=Path)
    args=parser.parse_args()
    inputs=verify(args.samples)
    check_mesh(inputs)
    with tempfile.TemporaryDirectory() as tmp,Driver(tmp,args.shots) as ui:
        check_ui(args.samples,ui)
    verify(args.samples)
