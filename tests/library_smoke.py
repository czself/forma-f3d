"""日常看图、元件资料及版本核对，完全隔离的本机练习件。"""
import csv
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver,ROOT
from transfer import drop_files
import parts_library as data


def exercise(ui):
    a=ui.app
    nav=a.ui
    samples=ROOT/"docs"/"示例"
    original=samples/"08-收纳盒装配.step"
    step=ui.output/"示例外壳.step"
    step.write_bytes(original.read_bytes())
    pdf=ui.output/"日常使用手册.pdf"
    pdf.write_bytes((ROOT/"docs/快速上手.pdf").read_bytes())
    img=ROOT/"examples/shaft.png"
    assert nav.simple and not a.nav["part"].winfo_ismapped()
    ui.snap("150-看图首页")
    assert len(nav.home.shortcuts)==6
    for w in nav.home.shortcuts.values():
        assert w.winfo_ismapped()
    a.focus_force()
    a.event_generate("<F9>")
    ui.pause(.2)
    assert not nav.simple and not data.simple_mode() and a.nav["part"].winfo_ismapped()
    nav.buttons["界面"].invoke()
    ui.pause(.2)
    assert nav.simple and data.simple_mode()
    nav.buttons["电控工具 ▾"].invoke()
    ui.pause(.2)
    assert a._popup.winfo_ismapped() and a._popup.entrycget(0,"label")=="元件清单"
    a._popup.unpost()
    nav.home.shortcuts["元件清单"].event_generate("<Button-1>",x=8,y=8)
    ui.pause(.1)
    d=a.library_panel
    assert not d.items and not d.future
    template=ui.output/"元件模板.csv"
    with ui.export_to(template):
        d.buttons["清单模板"].invoke()
    assert len(data.import_csv(template))==2 and not d.items and not data.records()
    assert data.import_csv(template)==data.import_csv(samples/"09-元件清单模板.csv")
    d.buttons["添加元件"].invoke()
    ui.pause(.2)
    d.form.submit.invoke()
    assert "请输入" in d.form.info.get() or "填写" in d.form.info.get()
    for field,value in dict(name="环境显示屏",model="DEMO-27",qty="2",group="展示台").items():
        d.form.vars[field].set(value)
    d.form.submit.invoke()
    ui.pause(.12)
    assert d.row()["qty"]==2 and d.row()["source"] is None
    assert d.drop_link("file://remote/share/not-a-local-file.pdf")=="refuse_drop"
    assert d.drop_link("{"+str(img)+"} {"+str(pdf)+"}")=="refuse_drop"
    assert d.drop_link(img.as_uri())=="copy"
    ui.pause(.16)
    assert d.form.row["id"]==d.row()["id"] and not d.row()["links"]
    d.form.destroy()
    assert not d.row()["links"]
    assert d.drop_link(img.as_uri())=="copy"
    ui.pause(.15)
    d.form.submit.invoke()
    ui.wait(lambda:not d.future)
    assert len(d.row()["links"])==1,d.note.get()
    with patch.object(a.browser,"open_new") as new:
        d.buttons["打开资料"].invoke()
        new.assert_called_once_with(img)
    csv_file=ui.output/"元件列表.csv"
    csv_file.write_text("名称,型号,数量,项目,备注\n温度记录器,TM-DEMO,3,展示台,每周归档\n指示灯,LED-TEST,8,展示台,附尺寸图\n环境显示屏,DEMO-27,1,展示台,跳过重复记录\n",encoding="utf-8-sig")
    with patch("tkinter.filedialog.askopenfilename",return_value=str(csv_file)):
        d.buttons["导入清单"].invoke()
    ui.pause(.2)
    assert len(d.items)==3 and len(d.visible)==3,d.note.get()
    d.search.set("温度 demo")
    ui.pause(.12)
    assert len(d.visible)==1 and d.row()["name"]=="温度记录器"
    table=ui.output/"筛选.csv"
    with ui.export_to(table):
        d.buttons["导出 CSV"].invoke()
    rows=list(csv.reader(table.read_text(encoding="utf-8-sig").splitlines()))
    assert len(rows)==2 and rows[1][3]=="3"
    with ui.export_to(table):
        d.buttons["导出 CSV"].invoke()
    assert "未被占用" in d.note.get() or "存在" in d.note.get(),d.note.get()
    d.destroy()
    print("默认精简界面、F9 切换及保留设置、登记、模板、导入去重、筛选和导出保护通过")
    q=a.ask_manual()
    q.example_btn.invoke()
    ui.wait(lambda:not q.busy())
    assert q.hits and q.hits[0].page==2 and "记录周期" in q.hits[0].text
    assert q.example_btn.instate(["disabled"])
    ui.snap("154-手册示例")
    assert q.drop(q.files[0].as_uri())=="copy" and q.hits
    assert q.drop(img.as_uri())=="refuse_drop" and q.hits
    assert q.drop("{"+str(pdf)+"} "+(samples/"07-收纳盒.pdf").as_uri())=="copy"
    assert len(q.files)==3 and not q.hits and not q.choices
    print("拖入 PDF、重复文件保留结果、拒绝非本机资料与取消关联通过")
    q.destroy()
    ui.pause(.12)
    print("练习手册中文查找命中记录周期所在页，未调用远程服务")
    a.load(step)
    ui.view()
    assert a.ui.simple
    assert len([b for b in a.tool_buttons if b.winfo_ismapped()])<=10
    ui.button("部件")
    ui.wait(lambda:a.assembly and a.assembly.picker and a.assembly.picker.window)
    panel=a.assembly
    panel.tree.selection_set("1","2")
    ui.pause(.16)
    assert panel.buttons["元件资料"].instate(["disabled"])
    panel.tree.selection_set("2")
    ui.pause(.18)
    assert not panel.buttons["元件资料"].instate(["disabled"])
    assert not panel.buttons["修改并放回"].winfo_ismapped()
    nav.buttons["界面"].invoke()
    ui.pause(.2)
    assert panel.buttons["修改并放回"].winfo_ismapped() and panel.selection()=={2}
    nav.buttons["界面"].invoke()
    ui.pause(.1)
    ui.snap("151-部件资料入口")
    panel.buttons["元件资料"].invoke()
    ui.pause(.15)
    d=a.library_panel
    assert d.form.source["key"]=="body-2"
    d.form.vars["name"].set("收纳盒上盖")
    d.form.vars["group"].set("展示台")
    d.form.vars["model"].set("BOX-DEMO")
    d.form.note.insert("1.0","需要查阅时直接打开手册第 4 页。")
    d.form.submit.invoke()
    ui.pause(.2)
    assert d.row()["name"]=="收纳盒上盖" and d.row()["source"]["key"]=="body-2",d.note.get()
    row_id=d.row()["id"]
    panel.tree.selection_set("1")
    ui.pause(.15)
    d.buttons["关联当前"].invoke()
    assert "改变" in d.note.get() and d.row()["source"]["key"]=="body-2",d.note.get()
    panel.tree.selection_set("2")
    ui.pause(.15)
    for path,page in [(pdf,4),(samples/"07-收纳盒.pdf",1)]:
        with patch("tkinter.filedialog.askopenfilename",return_value=str(path)):
            d.buttons["关联资料"].invoke()
        d.form.page.set(str(page))
        d.form.submit.invoke()
        ui.wait(lambda:not d.future)
        assert d.row()["links"][-1]["page"]==page,d.note.get()
        ui.pause(.12)
        assert d.link_index()==len(d.row()["links"])-1,d.link_index()
    d.link_table.selection_set("0")
    d.buttons["核对版本"].invoke()
    ui.wait(lambda:not d.future)
    assert d.link_status(d.row(),0)=="内容一致",d.note.get()
    ui.snap("152-元件清单")
    with patch.object(a,"open_document_page") as go:
        d.buttons["打开资料"].invoke()
        go.assert_called_once_with(pdf,4)
    d.buttons["问这些 PDF"].invoke()
    ui.wait(lambda:a.manual_qa_window and not a.manual_qa_window.busy())
    question=a.manual_qa_window
    assert len(question.files)==2 and question.hits and question.hits[0].page==4
    question.destroy()
    ui.pause(.22)
    d.destroy()
    panel.buttons["元件资料"].invoke()
    ui.pause(.2)
    d=a.library_panel
    assert d.row()["id"]==row_id and len(d.row()["links"])==2
    panel.tree.selection_set("1")
    ui.pause(.15)
    visible=set(panel.visible)
    d.buttons["在图中选中"].invoke()
    ui.pause(.22)
    assert not d.winfo_exists() and panel.selection()=={2} and panel.visible==visible
    d=a.show_library()
    ui.pause(.2)
    assert d.row()["id"]==row_id
    print("点选实体登记、重开命中同件、反选到模型保留可见状态、PDF 第 4 页、双手册本地预览和切换界面不丢选择通过")
    pdf.write_bytes((samples/"07-收纳盒.pdf").read_bytes())
    d.buttons["核对版本"].invoke()
    ui.wait(lambda:not d.future)
    assert d.row()["id"]==row_id and d.link_status(d.row(),0)=="已变化",d.note.get()
    d.geometry("902x562+12+15")
    ui.pause(.18)
    ui.snap("153-核对版本")
    assert all(b.winfo_ismapped() and b.winfo_width()>=b.winfo_reqwidth()-5 for b in d.buttons.values()),[
        (k,b.winfo_width(),b.winfo_reqwidth()) for k,b in d.buttons.items()]
    with patch("tkinter.messagebox.askyesno",return_value=False),patch.object(a,"open_document_page") as op:
        d.buttons["打开资料"].invoke()
        op.assert_not_called()
    d.buttons["确认版本"].invoke()
    ui.wait(lambda:not d.future)
    assert "第" in d.note.get() or "页" in d.note.get(),d.note.get()
    pdf.unlink()
    d.buttons["核对本件"].invoke()
    ui.wait(lambda:not d.future)
    assert d.link_status(d.row(),0)=="找不到"
    with patch("tkinter.filedialog.askopenfilename",return_value=str(img)):
        d.buttons["更换文件"].invoke()
    d.form.submit.invoke()
    ui.wait(lambda:not d.future)
    assert d.row()["links"][0]["path"]==str(img),d.note.get()
    d.buttons["取消关联"].invoke()
    ui.pause(.1)
    assert img.exists() and len(d.row()["links"])==1
    import os
    stamp=step.stat()
    os.utime(step,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+10000))
    os.utime(step,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    d.buttons["在图中选中"].invoke()
    assert d.winfo_exists() and "变更" in d.note.get(),d.note.get()
    d.buttons["移除"].invoke()
    assert row_id not in data.records() and step.read_bytes()==original.read_bytes()
    d.destroy()
    panel.close()
    ui.view()
    print("版本变化、取消打开、页码越界、资料移动、重新关联、取消关联与原件字节保护通过")
    a.load(samples/"07-收纳盒.pdf")
    ui.idle()
    ui.button("资料问答")
    ui.wait(lambda:not a.manual_qa_window.busy())
    assert a.manual_qa_window.files==[samples/"07-收纳盒.pdf"]
    a.manual_qa_window.destroy()
    source=a.file
    logfile=ui.output/"温湿度.tsv"
    logfile.write_text("time\ttemp\n0\t22\n1\t23\n2\t24\n")
    assert drop_files(a,"{"+str(logfile)+"}")=="copy"
    ui.wait(lambda:hasattr(a,"signal_log_dialog") and not a.signal_log_dialog.job)
    assert a.file==source and a.signal_log_dialog.log is not None
    a.signal_log_dialog.destroy()
    print("PDF 工具栏本页问答、拖入 TSV 曲线并保留原图通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp,Driver(tmp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)
