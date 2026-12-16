"""Compare local plates, a PDF and an assembly in real VTK windows, no uploads."""
import subprocess
import sys
import tempfile

from PIL import Image,ImageStat
from ui_driver import Driver,ROOT


def exercise(ui):
    a=ui.app
    samples=ROOT/"docs/示例"
    first=samples/"02-沉孔槽板.step"
    second=samples/"06-侧孔底座.step"
    before=[p.read_bytes() for p in (first,second)]
    a.receive_files([first,second])
    ui.view()
    ui.button("同窗对照")
    ui.pause(.14)
    picker=a.pair_choice
    assert picker.files[0]==second
    picker.go.invoke()

    def ready():
        ui.wait(lambda:a.pair and (a.pair.version or not a.pair.proc),50)
        p=a.pair
        assert p.proc and p.window and p.version,a.status.get()
        assert p.info and not a.task
        ui.pause(.15)
        return p

    p=ready()
    assert p.compatible and p.link.get()
    assert p.info[0]["size"]==[120,80,16] and p.info[1]["size"]==[100,70,24],p.info
    assert "体积差" in a.status.get(),a.status.get()
    ui.snap("120-同窗对照")

    def drag(fraction):
        x=int(p.canvas.winfo_width()*fraction)
        y=int(p.canvas.winfo_height()*.5)
        subprocess.run(["xdotool","mousemove","--window",str(p.window),str(x),str(y),"mousedown","1",
                        "mousemove_relative","--","70","-40","sleep",".16","mouseup","1"],timeout=5,check=True)
        ui.pause(.3)

    ui.button("正视")
    ui.pause(.2)
    old=p.state["cameras"][0]
    drag(.7)
    left,right=p.state["cameras"]
    assert left==right and old!=left,p.state
    ui.button("轴测")
    ui.pause(.2)
    p.syncbtn.invoke()
    ui.wait(lambda:not p.state["linked"])
    old=p.state["cameras"][0]
    drag(.2)
    left,right=p.state["cameras"]
    assert left!=right and right==old,p.state
    p.syncbtn.invoke()
    ui.wait(lambda:p.state["linked"])
    assert p.state["cameras"][0]==p.state["cameras"][1],p.state
    ui.button("轴测")
    p.mixbtn.invoke()
    ui.wait(lambda:p.state["overlay"])
    assert p.mixbox.winfo_ismapped()
    p.slider.set(41)
    p.edgebtn.invoke()
    ui.wait(lambda:p.state["edges"])
    ui.snap("121-叠加对照")
    ui.button("存图")
    ui.wait(lambda:list((ui.output/"截图").glob("*.png")))
    with Image.open(next((ui.output/"截图").glob("*.png"))) as im:
        assert max(ImageStat.Stat(im).stddev)>12
    p.mixbtn.invoke()
    ui.wait(lambda:not p.state["overlay"])
    ui.button("交换位置")
    ui.wait(lambda:p.state["swapped"])
    a.ui.assist()
    ui.wait(lambda:a.reader)
    r=a.reader
    assert len(r.images)==1 and r.snapshot==r.images[0] and not r.model and not r.busy and not a.task
    assert "左图为 B" in r.query.get("1.0","end")
    assert all(s.name not in r.prompt("比较") for s in (first,second))
    assert "体积立方毫米" not in r.prompt("比较")
    r.toggle.invoke()
    assert "体积立方毫米" in r.prompt("比较") and "[120.0,80.0,16.0]" in r.prompt("比较")
    assert all(s.name not in r.prompt("比较") for s in (first,second))
    r.toggle.invoke()
    assert "体积立方毫米" not in r.prompt("比较")
    r.close()
    ui.pause(.3)
    ui.button("批注")
    ui.wait(lambda:a.markup and a.markup.winfo_exists())
    a.markup.close()
    orig=p.root
    ui.button("返回原图")
    ui.view()
    assert a.pair is None and not orig.exists() and a.ui.current==first
    assert before==[p.read_bytes() for p in (first,second)]
    print("同窗对照、鼠标同步与独立旋转、叠加、截图、批注、只附对照截图提问和返回原图通过")
    guide=ROOT/"docs/快速上手.pdf"
    a.load(guide)
    ui.idle()
    a.start_pair()
    assert a.pair_choice.files[0]==guide
    a.pair_choice.go.invoke()
    p=ready()
    assert p.info[0]["page"]==1 and p.info[1]["page"]==1 and p.compatible
    p.numbers[1].set("9999")
    p.jump(1)
    assert p.numbers[1].get()=="1" and "页码" in a.status.get()
    p.numbers[1].set("2")
    p.jump(1)
    ui.wait(lambda:p.info[1]["page"]==2)
    assert p.info[0]["page"]==1
    ui.button("放大")
    ui.pause(.24)
    ui.snap("122-同份图纸")
    a.escape()
    ui.idle()
    assert not a.pair and a.drawing[0]==guide
    a.start_pair(samples/"08-收纳盒装配.ffasm")
    p=ready()
    assert not p.compatible and not p.link.get() and p.mixbtn.instate(["disabled"])
    assert p.info[1]["bodies"]==3,p.info
    a.geometry("900x618+0+0")
    ui.pause(.36)
    ui.snap("123-图模对照")
    a.load(first)
    ui.view()
    assert not a.pair and p.closed and not p.root.exists()
    print("PDF 同页与换页、图纸和装配对照、小窗口切换、临时文件回收通过")
    a.start_pair(samples/"04-木椅.ff3d")
    p=ready()
    assert p.info[1]["bodies"]==18
    invalid=ui.output/"坏件.step"
    invalid.write_bytes(b"ISO-10303-21;\nINVALID"*4)
    a.start_pair(invalid)
    ui.wait(lambda:a.pair and not a.pair.proc,40)
    assert "失败" in a.status.get() and not a.pair.window,a.status.get()
    a.pair.back()
    ui.view()
    assert not a.pair and before==[p.read_bytes() for p in (first,second)]
    print("对照工程解包、多件读取、坏文件恢复及原件保护通过")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder,Driver(folder,sys.argv[1] if sys.argv[1:] else None) as driver:
        exercise(driver)
