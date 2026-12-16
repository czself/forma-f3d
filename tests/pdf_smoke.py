"""用合成混合页 PDF 验证翻页、匹配导航、缩放、取消和恢复。"""
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from ui_driver import Driver
from pdf_search import ReadFailure, extract


def fixture(folder):
    import cairo
    page=cairo.PDFSurface(str(folder/"练习图.pdf"),840,595)
    c=cairo.Context(page)
    def label(x,y,text,size=17):
        c.select_font_face("Noto Sans CJK SC")
        c.set_font_size(size)
        c.set_source_rgb(.09,.19,.3)
        c.move_to(x,y)
        c.show_text(text)
    for n,(w,h) in enumerate(((840,595),(840,595),(595,840),(840,595)),start=1):
        page.set_size(w,h)
        c.set_source_rgb(1,1,1)
        c.paint()
        c.set_source_rgb(.18,.28,.46)
        c.rectangle(20,20,w-40,h-40)
        c.stroke()
        if n==2:
            # 一页只有图像和线框，不含文字层。
            raster=cairo.ImageSurface(cairo.FORMAT_ARGB32,240,140)
            pencil=cairo.Context(raster)
            pencil.set_source_rgb(.25,.45,.74)
            pencil.rectangle(10,10,190,60)
            pencil.fill()
            c.set_source_surface(raster,170,140)
            c.paint()
        else:
            label(48,65,"图纸查找练习    ·    资料 %02d"%n,23)
            label(42,h-80,"收纳盒   参考图纸    /    第 %02d 页"%n)
            if n==1:
                label(70,182,"支架  PT-4    底座")
                label(88,284,"支架  PT-4    顶板")
            if n==3:
                label(245,570,"支架  PT-4    右侧板")
            if n==4:
                label(80,382,"支架  pt-4    左侧板")
        page.show_page()
    page.finish()
    page=cairo.PDFSurface(str(folder/"其他.pdf"),555,375)
    c=cairo.Context(page)
    label(45,45,"仅此一页  单页  100 mm")
    page.show_page()
    page.finish()


def rotated(path,degrees,damage=None):
    # 纯 PDF，不依赖另一个排版引擎。一个完整单词位于偏离中心的位置。
    data=b"BT /F1 18 Tf 130 160 Td (INDEX99) Tj ET"
    if damage:
        data=(data if damage=="partial" else b"")+b" INVALIDcommand"
    objects=[
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 870 560] /Rotate %d "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"%degrees,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n"%len(data)+data+b"\nendstream"
    ]
    pdf=b"%PDF-1.4\n"
    entries=b"0000000000 65535 f \n"
    for number,obj in enumerate(objects,1):
        entries+=b"%010d 00000 n \n"%len(pdf)
        pdf+=b"%d 0 obj\n"%number+obj+b"\nendobj\n"
    path.write_bytes(pdf+b"xref\n0 6\n"+entries+
            b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"%len(pdf))


def exercise(ui):
    app=ui.app
    src=ui.output/"练习图.pdf"
    other=ui.output/"其他.pdf"
    before=src.read_bytes()
    app.load(src)
    ui.idle()
    ui.pause(.2)
    app.focus_force()
    original_f3=app.bind("<F3>")
    app.event_generate("<Control-f>")
    ui.wait(lambda:app.finder)
    win=app.finder
    pic=app.picture
    paper=pic.paper
    assert app.drawing==(src,1,4)
    assert win.scope.get()=="全文"
    def run(term):
        win.var.set(term)
        win.find()
        ui.wait(lambda:win.complete or (not win.search and bool(win.note.get())),5)
        assert win.complete,win.note.get()
    def at(page,index):
        ui.wait(lambda: not app.task and win.position==index and app.drawing[1]==page
                         and not win.arrival and not pic.pending and pic.find_withtag("match"),8)
        assert app.finder==win and paper.page==page
        assert win.table.selection()==(str(index),)
        assert pic.factor>1 and len(paper.matches)==(2 if paper.path==src and page==1 else 1)
        ui.wait(lambda:paper.ready,4)
        x,y,r,b=paper.matches[paper.index][1]
        w,h=pic.source.size
        assert 0<=x<r<=w and 0<=y<b<=h
        # 矩形内确实存在文字像素，防止宽高或相对坐标错误。
        assert pic.source.crop((int(x),int(y),int(r),int(b))).convert("L").getextrema()[0]<150
    run("支架")
    assert len(win.rows)==4 and win.empty==1 and len(win.table.get_children())==4
    assert "1 页无文字层" in win.detail.get()
    at(1,0)
    app.focus_force()
    app.event_generate("<F3>")
    at(1,1)
    app.event_generate("<Shift-F3>")
    at(1,0)
    win.find()
    at(1,1)
    win.entry.focus_force()
    win.entry.event_generate("<Return>")
    at(3,2)
    ui.snap("117-PDF全文查找")
    win.table.selection_set("3")
    at(4,3)
    old_count=len(app.rendered_pages)
    win.find()
    at(1,0)
    win.find(-1)
    at(4,3)
    assert len(app.rendered_pages)==old_count
    app.turn_page(-2)
    ui.idle()
    ui.pause(.2)
    assert app.finder is win and app.drawing[1]==2
    assert not paper.matches and not pic.find_withtag("match")
    win.find()
    at(3,2)
    win.choices["本页"].invoke()
    ui.wait(lambda:win.complete)
    assert len(win.rows)==1
    win.var.set("PT-4")
    win.find()
    assert win.complete and len(win.rows)==1
    win.var.set("无此内容")
    win.find()
    assert "没有匹配" in win.note.get() and not paper.matches
    app.turn_page(-1)
    ui.idle()
    ui.pause(.2)
    run("支架")
    assert not win.rows and "无文字层" in win.detail.get()
    win.choices["全文"].invoke()
    ui.wait(lambda:win.complete)
    at(1,0)
    print("通过中文跨页、上下处、列表定位、前后回绕、手动翻页、混合页面、缩放重绘和本页切换")

    win.var.set("PT-4")
    win.find()
    assert win.search
    win.cancel_btn.invoke()
    assert not win.search and not win.rows and "取消" in win.note.get()
    run("pT-4")
    at(1,0)
    # 删除一份临时副本，确认失效时用原件重新渲染，且跳转可中止。
    win.previews[3][0].unlink()
    win.jump(2)
    assert app.task
    win.cancel_btn.invoke()
    ui.pause(.23)
    assert not app.task and app.drawing[1]==1 and win.position==0
    assert "取消" in win.note.get()
    print("通过长任务取消、预览复用与失效、跨页定位取消、重新查找，中止后保留原视图")
    def fail_page(path,first,last,stop):
        if first<=3<=last:
            raise ReadFailure("合成坏页")
        return extract(path,first,last,stop)
    with patch("pdf_search.extract",side_effect=fail_page):
        run("PT-4")
        assert win.failed==[(3,"合成坏页")] and len(win.rows)==3
        assert "第 3 页" in win.detail.get()
        win.jump(2)
        at(4,2)
    app.load(other)
    ui.idle()
    ui.pause(.3)
    assert not app.finder and not paper.matches and not pic.find_withtag("match")
    assert app.bind("<F3>")==original_f3
    ui.button("查找文字")
    win=app.finder
    assert win.scope.get()=="本页"
    run("单页")
    assert len(win.rows)==1
    other.touch()
    win.find()
    assert "文件已更改" in win.note.get() and not win.rows
    win.close()
    assert not app.finder
    app.load(src)
    ui.idle()
    ui.button("查找文字")
    win=app.finder
    win.var.set("支架")
    win.find()
    assert win.search
    win.close()
    ui.pause(.2)
    assert not app.finder and not pic.find_withtag("match")
    assert before==src.read_bytes()
    print("通过模拟坏页保留其他页结果、跨文件清理、文件变化、搜索中关闭、原 PDF 字节一致")
    for angle in (90,270):
        path=ui.output/f"旋转页{angle}.pdf"
        rotated(path,angle)
        app.load(path)
        ui.idle()
        ui.button("查找文字")
        win=app.finder
        run("index99")
        at(1,0)
        x,y,r,b=paper.matches[0][1]
        replies=[]
        assert paper.region((int(x)-2,int(y)-2,int(r)+3,int(b)+3),replies.append)
        ui.wait(lambda:replies)
        assert replies[0] and replies[0].convert("L").getextrema()[0]<100
        assert replies[0].height>replies[0].width
        win.close()
    print("通过 90° 与 270° PDF 匹配定位、局部高清重绘与原页裁剪")
    for damage in ("partial","broken"):
        path=ui.output/f"损坏-{damage}.pdf"
        rotated(path,0,damage)
        app.load(path)
        ui.idle()
        ui.button("查找文字")
        win=app.finder
        run("index99")
        if damage=="partial":
            assert win.partial==[1] and len(win.rows)==1 and "结果可能不全" in win.detail.get()
        else:
            assert win.failed==[(1,"页面内容异常")] and not win.rows
        win.close()
    print("通过真实损坏 PDF 显示异常提示及恢复可读文字，区分损坏页面与图片页")


if __name__=="__main__":
    if sys.argv[1:2]==["--fixture"]:
        fixture(Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["/usr/bin/python3",__file__,"--fixture",tmp],check=True,timeout=20)
            with Driver(tmp,sys.argv[1] if sys.argv[1:] else None) as ui:
                exercise(ui)

