"""从“文件”菜单打开、改孔、检查导出和重新打开。"""
import json
import os
import shlex
import tempfile
from unittest.mock import patch
from pathlib import Path
import sys
from ui_driver import Driver
from sheet_metal import load
from sheet_panel import FILES


def run(ui,root):
    app=ui.app
    s=next(entry[1] for entry in app.ui.file_commands() if entry and entry[0]=="钣金支架")()
    def done():
        ui.wait(lambda:not s.busy())
        assert s.matches(),s.note.get()
        ui.wait(lambda:s.view.window)
        ui.pause(.15)
    done()
    ui.snap("160-钣金支架")
    s.presets.current(1)
    s.preset(1)
    done()
    s.mode.set("展开")
    s.render()
    done()
    x,y,k,_=s.mapping
    s.canvas.event_generate("<Button-1>",x=round(x+8*k),y=round(y-30*k))
    ui.pause(.12)
    assert s.edits["panel"].get()=="1"
    s.edits["diameter"].set("5")
    s.add()
    done()
    assert len(s.current["holes"])==3,s.note.get()
    ui.snap("161-展开定位孔")
    s.undo()
    done()
    assert len(s.current["holes"])==2
    s.undo(True)
    done()
    for name,f in FILES.items():
        with ui.export_to(root/f):
            s.save(name)
        assert (root/f).stat().st_size>30,s.note.get()
    s.close()
    app.load(root/"sheet.ffsheet")
    s=app.sheet_panel
    done()
    assert s.current==load(root/"sheet.ffsheet")
    draft=root/"proposal.json"
    expected=dict(s.current,width=s.current["width"]+12)
    draft.write_text(json.dumps(expected))
    s.prompt.insert("1.0","板宽加 12 毫米，其他不变")
    with patch.dict(os.environ,FORMA_AI_COMMAND="cat "+shlex.quote(str(draft))):
        s.ask()
        ui.wait(lambda:not s.busy())
    assert s.proposal==expected and s.current!=expected,s.note.get()
    s.accept_ai()
    done()
    assert s.current==expected
    s.undo()
    done()
    assert s.current==load(root/"sheet.ffsheet")
    s.close()
    print("折弯、展开、点选加孔、撤销重做、7 种文件导出、工程重开、AI 建议预览和撤销通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as d,Driver(d,sys.argv[1] if len(sys.argv)>1 else None) as ui:
        run(ui,Path(d))
