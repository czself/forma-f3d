"""Exercise the log dialog in Xvfb, using only a synthetic environment log."""
import csv
import os
import sys
import tempfile
from unittest.mock import patch

from PIL import Image, ImageGrab
from ui_driver import Driver
from signal_log import open_dialog


def capture(ui, window, name):
    if not ui.photos:
        return
    ui.photos.mkdir(exist_ok=True,parents=True)
    ui.pause(.28)
    x,y=window.winfo_rootx(),window.winfo_rooty()
    w,h=window.winfo_width(),window.winfo_height()
    ImageGrab.grab((x,y,x+w,y+h),xdisplay=os.environ["DISPLAY"]).save(ui.photos/(name+".png"))


def exercise(ui):
    a = ui.app
    a.focus_force()
    ui.pause(.12)
    a.event_generate("<Control-l>")
    ui.wait(lambda: getattr(a,"signal_log_dialog",None))
    d = a.signal_log_dialog
    assert open_dialog(a) is d
    ui.wait(lambda: d.intro.winfo_ismapped())
    assert not d.log
    capture(ui,d,"158-日志入门")
    d.buttons["试用示例"].invoke()
    ui.wait(lambda: d.chart)
    assert d.axis.index==0 and d.selected==[1,2]
    assert d.chart.tracks[1].stats.missing==7 and d.axis.gaps.tolist()==[1360]
    assert d.columns.get_children()==("1","2","3")
    d.filter.set("电")
    ui.pause(.1)
    assert d.columns.get_children()==("3",)
    x,y,w,h=d.columns.bbox("3")
    d.columns.event_generate("<ButtonPress-1>", x=x+w//2,y=y+h//2)
    d.columns.event_generate("<ButtonRelease-1>", x=x+w//2,y=y+h//2)
    d.filter.set("")
    ui.wait(lambda: d.chart and d.selected==[1,2,3])
    c = d.canvas
    x,y=round(d.chart.pos(1200)),round(d.chart.tracks[0].top+45)
    c.event_generate("<Motion>",x=x,y=y)
    ui.pause(.1)
    assert "距前一点" in d.readout.get()
    c.event_generate("<ButtonPress-1>",x=x,y=y)
    c.event_generate("<ButtonRelease-1>",x=x,y=y)
    ui.pause(.15)
    assert d.mark is not None and "固定" in d.readout.get()
    capture(ui,d,"159-日志曲线")
    d.escape()
    assert d.mark is None
    d.missing_button.invoke()
    ui.wait(lambda:d.chart and d.mark==890)
    assert "缺测" in d.boxes[1]["text"]
    d.buttons["上一步"].invoke()
    ui.wait(lambda:d.chart and d.hi==2425)
    d.gap_button.invoke()
    ui.wait(lambda:d.chart and d.mark is not None)
    assert "26 s" in d.readout.get() and d.hi-d.lo==74
    capture(ui,d,"160-定位断档")
    d.buttons["两点差值"].invoke()
    assert d.comparing and d.mark==1360
    x0=round(d.chart.pos(1359))
    c.event_generate("<Motion>",x=x0,y=y)
    ui.pause(.05)
    assert "-26 s" in d.readout.get(),d.readout.get()
    c.event_generate("<ButtonPress-1>",x=x0,y=y)
    c.event_generate("<ButtonRelease-1>",x=x0,y=y)
    ui.pause(.1)
    assert d.second==1359 and "跨过 1 处断档" in d.readout.get(),d.readout.get()
    d.escape()
    assert not d.comparing and d.mark is d.second is None
    d.buttons["两点差值"].invoke()
    for xx in (x0,round(d.chart.pos(1385))):
        c.event_generate("<ButtonPress-1>",x=xx,y=y)
        c.event_generate("<ButtonRelease-1>",x=xx,y=y)
        ui.pause(.16)
    assert d.mark==1359 and d.second==1360 and "26 s" in d.readout.get(),d.readout.get()
    capture(ui,d,"162-两点差值")
    output=ui.output/"两点差值.png"
    with ui.export_to(output):
        d.buttons["导出图片"].invoke()
    ui.wait(lambda:not d.job)
    assert "已另存" in d.status.get(),d.status.get()
    with Image.open(output) as im:
        assert im.size==(2400,960+600+150+54*3)
        if ui.photos:
            im.save(ui.photos/"163-导出差值.png")
    print("选择 A、B 点，正反向读数、跨断档提示和带差值表的 PNG 通过")
    d.buttons["上一步"].invoke()
    ui.wait(lambda:d.chart and d.hi==2425)
    print("日志示例、列筛选、勾选多条曲线、固定原始读数、定位断档和回退通过")
    def drag(button, start, end):
        px = lambda fraction:round(d.chart.left+(d.chart.right-d.chart.left)*fraction)
        c.event_generate(f"<ButtonPress-{button}>",x=px(start),y=y)
        c.event_generate(f"<B{button}-Motion>",x=px(end),y=y)
        c.event_generate(f"<ButtonRelease-{button}>",x=px(end),y=y)
        ui.wait(lambda:d.chart)
        ui.pause(.16)
    ui.pause(.4)
    drag(1,.34,.48)
    assert 300 < d.hi-d.lo < 380,(d.lo,d.hi)
    before=d.lo
    drag(3,.5,.25)
    assert d.lo>before
    before=d.hi-d.lo
    c.event_generate("<Button-4>",x=x,y=y)
    ui.wait(lambda:d.chart and d.hi-d.lo<before)
    d.buttons["缩小"].invoke()
    ui.wait(lambda:d.chart)
    d.buttons["完整范围"].invoke()
    ui.wait(lambda:d.chart and d.hi==2425)
    d.axis_box.current(0)
    d.axis_box.event_generate("<<ComboboxSelected>>")
    ui.wait(lambda:d.chart and d.axis.index is None)
    assert d.lo==1 and d.hi==2401 and d.gap_button.instate(["disabled"])
    d.geometry("865x575+0+0")
    ui.pause(.4)
    assert all(b.winfo_ismapped() for b in d.buttons.values())
    capture(ui,d,"161-日志小窗")
    print("鼠标框选、平移、滚轮缩放、行号横轴和小窗口通过")
    source = ui.output/"温度记录.tsv"
    rows = ["时间 (ms)\t温度\t湿度\t电压\t试验值\t校验值"] + [
        f"{50*n}\t{25+n/60}\t{60-n/60}\t3.31\t{n}\t{n+1}" for n in range(160)]
    source.write_text("\n".join(rows),encoding="gb18030")
    original=source.read_bytes()
    a.receive_files([source])
    assert a.signal_log_dialog is d
    ui.wait(lambda:not d.job and d.log.source==source and d.chart)
    assert d.axis.unit=="ms" and d.axis.typical==50
    assert d.log.encoding=="GB18030" and d.selected==[1,2]
    for k in (3,4,5):
        d.toggle(str(k))
    ui.wait(lambda:d.chart)
    assert d.selected==[1,2,3,4] and "最多" in d.status.get()
    d.set_view(200,550)
    ui.wait(lambda:d.chart)
    for kind,button in (("csv","导出选段"),("png","导出图片")):
        dest=ui.output/("记录."+kind)
        with ui.export_to(dest):
            d.buttons[button].invoke()
        ui.wait(lambda:not d.job)
        assert "已另存" in d.status.get(),d.status.get()
        if kind=="csv":
            with dest.open(encoding="utf-8-sig",newline="") as f:
                saved=list(csv.reader(f))
                assert saved[0]==rows[0].split("\t")[:5] and len(saved)==9
                assert float(saved[1][0])==200 and float(saved[-1][0])==550
        else:
            with Image.open(dest) as im:
                assert im.width==2400 and im.height>1000
                im.verify()
        content=dest.read_bytes()
        with ui.export_to(dest):
            d.buttons[button].invoke()
        ui.wait(lambda:not d.job)
        assert "已存在" in d.status.get() and content==dest.read_bytes(),d.status.get()
    assert original==source.read_bytes()
    print("重开 GB18030 日志、限制四列、选段 CSV 和 PNG 导出回读、防止覆盖通过")
    bad = ui.output/"空白.csv"
    bad.write_text("")
    previous=d.log
    with patch("signal_log.filedialog.askopenfilename",return_value=str(bad)):
        d.buttons["打开日志"].invoke()
    ui.wait(lambda:not d.job)
    assert d.log is previous and "保留" in d.status.get()
    source.write_bytes(b"time,a\n1,3\n2,4\n")
    new=ui.output/"不应创建.csv"
    with ui.export_to(new):
        d.buttons["导出选段"].invoke()
    ui.wait(lambda:not d.job)
    assert not new.exists() and "变化" in d.status.get()
    assert d.drop("file://invalid-host/test.csv")=="refuse_drop"
    assert d.drop(source.as_uri()+" "+source.as_uri())=="refuse_drop"
    assert d.drop(source.as_uri())=="copy"
    ui.wait(lambda:not d.job and d.chart and d.log.size==2)
    d.buttons["重读"].invoke()
    d.cancel_btn.invoke()
    ui.wait(lambda:not d.job)
    assert "取消" in d.status.get()
    d.buttons["重读"].invoke()
    d.destroy()
    ui.pause(.2)
    assert a.signal_log_dialog is None
    print("坏日志回退、输入变化拦截、重读、取消和加载时关闭通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp, Driver(temp,sys.argv[1] if sys.argv[1:] else None) as ui:
        exercise(ui)

