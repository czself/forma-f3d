"""Real PDF + Tk + node, fixed local answer unless --online-sample is given."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver
from manual_qa import open_dialog


QUESTION="图书馆的阅览室几点开放？"
QUOTE="阅览室每天上午 9 点开放"


def fixture(folder):
    import cairo
    for name,pages in [
        ("图书馆读者手册.pdf",[
            ["图书馆读者手册","借书请先到一楼办理读者卡。","内部练习编号 LIB-120"],
            ["开放时间",QUOTE+"，下午 5 点闭馆。","每周一下午整理图书，暂停外借。"],
            [],
        ]),
        ("读者须知.pdf",[
            ["读者须知","阅览室每周三下午举办分享会。","参与活动请提前预约。"],
            ["书目","技术图书编号 SZ-48，历史图书编号 WH-16。"],
        ])
    ]:
        paper=cairo.PDFSurface(str(folder/name),710,477)
        c=cairo.Context(paper)
        for lines in pages:
            c.set_source_rgb(.95,.97,1)
            c.paint()
            c.select_font_face("Noto Sans CJK SC")
            for i,text in enumerate(lines):
                c.set_font_size(26 if not i else 18)
                c.set_source_rgb(.03,.17,.36)
                c.move_to(54,72+54*i)
                c.show_text(text)
            paper.show_page()
        paper.finish()


def mock_answer():
    request=json.load(sys.stdin)
    assert request["image"] is None
    prompt=request["prompt"]
    data=json.loads(prompt.splitlines()[-1])
    assert set(data)=={"question","excerpts"} and data["question"]==QUESTION
    assert all(set(e)=={"id","text"} for e in data["excerpts"])
    assert len(data["excerpts"])==1
    assert "PDF 文件名" not in prompt and "读者手册.pdf" not in prompt and "LIB-120" not in prompt
    assert "读者须知" not in prompt and "周三" not in prompt
    assert QUOTE==data["excerpts"][0]["text"]
    print(json.dumps({"answers":[dict(source=1,quote=QUOTE,text="阅览室每天上午 9 点开放。")]}))


def exercise(ui,online):
    source=ui.output/"图书馆读者手册.pdf"
    other=ui.output/"读者须知.pdf"
    unchanged=[f.read_bytes() for f in (source,other)]
    app=ui.app
    if not online:
        with patch("tkinter.filedialog.askopenfilenames",return_value=(str(source),str(other))):
            d=open_dialog(app,[])
            assert d.submit.instate(["disabled"])
            assert open_dialog(app,[]) is d
            d.add_btn.invoke()
            assert d.files==[source,other]
            d.filebox.current(2)
            d.filter_changed()
            d.remove_btn.invoke()
            assert d.files==[source] and other.exists()
            d.add_btn.invoke()
            assert d.files==[source,other]
            d.destroy()
        print("导入、重复过滤、移出单份及空列表通过")
        app.load(source)
        ui.idle()
        ui.button("下一页")
        ui.idle()
        ui.button("资料问答")
        d=app.manual_qa_window
        ui.wait(lambda:not d.busy())
        assert len(d.hits)==1 and d.hits[0].path==source and d.hits[0].page==2
        d.destroy()
        app.ui.start()
        ui.pause(.15)
        print("从 PDF 工具栏进入“资料问答”，准确载入当前第 2 页通过")
    d=app.ask_manual([source,other],page=2)
    ui.wait(lambda:not d.busy())
    assert len(d.hits)==1 and d.hits[0].page==2 and QUOTE in d.hits[0].text
    assert d.filebox.current()==1
    d.question.set(QUESTION)
    d.filebox.current(0)
    d.filter_changed()
    d.go.invoke()
    ui.wait(lambda:not d.busy())
    assert len(d.hits)>=2 and d.choices=={0} and d.hits[0].page==2 and d.hits[0].path==source,d.hits
    other_index=next(i for i,hit in enumerate(d.hits) if hit.path==other)
    assert "没有可读" in d.note.get()
    if not online:
        d.table.selection_set(str(other_index))
        ui.pause(.1)
        d.tick_btn.invoke()
        assert d.choices=={0,other_index}
        d.submit.invoke()
        ui.pause(.1)
        assert not d.busy() and d.book.index("current")==1
        assert "读者须知.pdf" in d.preview_box.get("1.0","end")
        d.tick_btn.invoke()
        assert d.choices=={0}
        d.table.selection_set("0")
        ui.pause(.1)
        assert d.current()==0
        d.info_btn.invoke()
        assert "空白页" in d.excerpt.get("1.0","end")
        d.active()
        ui.snap("141-资料检索")
        d.trim_btn.invoke()
        assert not d.segments
        start=d.excerpt.search(QUOTE,"1.0")
        assert start
        d.excerpt.tag_add("sel",start,start+" + %d chars"%len(QUOTE))
        d.trim_btn.invoke()
        assert d.checked()[0].text==QUOTE
        d.reset_btn.invoke()
        assert "暂停外借" in d.checked()[0].text
        d.excerpt.tag_add("sel",start,start+" + %d chars"%len(QUOTE))
        d.trim_btn.invoke()
        assert d.checked()[0].text==QUOTE
        with patch.object(app,"open_document_page",create=True) as go:
            d.open_btn.invoke()
            go.assert_called_once_with(source,2)
        d.review.invoke()
        assert "读者须知.pdf" not in d.preview_box.get("1.0","end") and "暂停外借" not in d.preview_box.get("1.0","end")
        d.question.set("测试改动")
        assert "测试改动" in d.preview_box.get("1.0","end")
        d.question.set(QUESTION)
        print("指定页、本机查找、多文档勾选、扫描页提示及来源定位请求通过")
    d.submit.invoke()
    assert d.busy(),d.note.get()
    ui.wait(lambda:not d.busy(),timeout=215 if online else 15)
    content=d.answer.get("1.0","end")
    assert "第 2 页" in content and "9" in content and source.name in content, d.note.get()
    assert not d.copy_btn.instate(["disabled"])
    print(("实际模型" if online else "离线固定回答")+"仅发送合成阅览室文字，第 2 页及引文核验通过")
    ui.snap("142-资料问答")
    if online:
        d.destroy()
        return
    ranges=d.answer.tag_ranges("source1")
    assert ranges
    with patch.object(app,"open_document_page",create=True) as go:
        box=d.answer.bbox(ranges[0])
        assert box
        x,y,w,h=box
        d.answer.event_generate("<Motion>",x=x+1,y=y+1)
        d.answer.event_generate("<Button-1>",x=x+1,y=y+1)
        ui.pause(.2)
        go.assert_called_once_with(source,2)
    d.copy_btn.invoke()
    assert source.name in d.clipboard_get()
    d.geometry("790x500+5+4")
    ui.pause(.25)
    for item in (d.info_btn,d.submit,d.review,d.go,d.copy_btn,d.clear_btn,d.open_btn):
        assert item.winfo_ismapped() and item.winfo_width()>=item.winfo_reqwidth()-3,(item,item.winfo_width(),item.winfo_reqwidth())
    ui.snap("143-小窗资料问答")
    with patch.dict(os.environ,{"FORMA_AI_COMMAND":"printf '{}'" }):
        d.submit.invoke()
        ui.wait(lambda:not d.busy())
        assert "引文" in d.note.get() and d.copy_btn.instate(["disabled"])
    with patch.dict(os.environ,{"FORMA_AI_COMMAND":"sleep 30"}):
        d.submit.invoke()
        ui.pause(.3)
        child=d.job.proc
        d.cancel_btn.invoke()
        assert not d.busy() and child.poll() is not None
    assert [f.read_bytes() for f in (source,other)]==unchanged
    source.write_bytes(other.read_bytes())
    d.submit.invoke()
    assert "更改" in d.note.get() and not d.busy()
    d.go.invoke()
    d.cancel_btn.invoke()
    assert not d.busy() and not d.choices
    d.go.invoke()
    d.destroy()
    ui.pause(.2)
    assert d.cleaned and not app.manual_qa_window
    print("单击引文回跳、复制、小窗、坏引文、终止进程、文件变更、关闭和原件保护通过")


if __name__=="__main__":
    if sys.argv[1:2]==["--fixture"]:
        fixture(Path(sys.argv[2]))
    elif sys.argv[1:2]==["--local-answer"]:
        mock_answer()
    else:
        online=sys.argv[2:]==["--online-sample"]
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["/usr/bin/python3",__file__,"--fixture",tmp],check=True,timeout=15)
            command=shlex.join([sys.executable,str(Path(__file__).resolve()),"--local-answer"])
            with patch.dict(os.environ,{} if online else {"FORMA_AI_COMMAND":command}), \
                    Driver(tmp,sys.argv[1] if sys.argv[1:] else None) as ui:
                exercise(ui,online)
