"""工程批注的几何在原图坐标中只计算一次。窗口和导出使用同一组图元。"""
import math
import re

from dimensions import approximate

ENGINEERING = ("尺寸", "直径", "半径", "引线", "序号", "基准", "形位公差", "中心线", "圆心", "校准")
MEASURE = ("尺寸", "直径", "半径")
LABEL = ("文字", *MEASURE, "引线", "序号", "基准", "形位公差", "校准")
CHARACTERISTICS = ("位置度", "垂直度", "平行度", "直线度", "平面度", "圆度", "同心度", "对称度")
HINTS = {
    "尺寸": "输入尺寸（如 84 ±0.1），从第一点拖向第二点。反向拖动可换边。已校准可留空估算。",
    "直径": "输入直径（如 5.2），跨过圆心从一边拖到另一边。自动加直径符号，已校准可留空估算。",
    "半径": "输入半径（如 3），从圆心拖到圆弧。自动加 R，已校准可留空估算。",
    "引线": "填写说明，从需要说明的位置拖至文字放置处。",
    "序号": "从零件拖到圆圈放置处。序号会自动递增，也可以手动输入。",
    "基准": "输入基准字母（如 A），从基准面拖到方框放置处。",
    "形位公差": "点“填写公差”设置，或输入 位置度|Ø0.1|A|B。由被标注处拖向公差框。",
    "中心线": "拖动绘制点划线。按住 Shift 可锁定为水平、竖直或 45°。",
    "圆心": "从圆心拖到圆边，绘制十字中心标记。",
    "校准": "输入已知长度（毫米），沿同一视图的已知尺寸拖动。仅用于后续估算，先前批注保持原值。",
}


def check_label(kind, text):
    if kind == "序号" and not re.fullmatch(r"[A-Za-z0-9]{1,5}", text):
        raise ValueError("序号请填 1 至 5 个数字或英文字母。")
    if kind == "基准" and not re.fullmatch(r"[A-Z]{1,3}", text):
        raise ValueError("基准请填 1 至 3 个大写英文字母。")
    if kind == "形位公差":
        parts = text.split("|")
        if not (2 <= len(parts) <= 5 and parts[0] in CHARACTERISTICS and 0 < len(parts[1]) < 25
                and re.fullmatch(r"[⌀ØΦφø]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)",parts[1])
                and 0<float(parts[1].lstrip("⌀ØΦφø"))<=1e7
                and len(parts[2:])==len(set(parts[2:]))
                and all(re.fullmatch(r"[A-Z]{1,3}", d) for d in parts[2:])):
            raise ValueError("请点“填写公差”设置项目、数值与基准，或按 位置度|Ø0.1|A|B 格式填写。")
    if kind == "校准":
        try:
            length = float(text)
        except ValueError:
            length = 0.
        if not 1e-8 <= length <= 1e8:
            raise ValueError("请输入有效的已知长度，单位为毫米。")
    if kind in MEASURE and len(text) > 32:
        raise ValueError("尺寸文字最多 32 个字符，较长的说明请使用引线。")


def label(kind, text):
    """符号用几何画出，避免不同字体丢失直径符号。"""
    text = text.strip()
    if kind == "直径":
        return text.lstrip("⌀ØøΦφ").strip()
    if kind == "半径" and text.startswith(("R", "r")):
        return text[1:].strip()
    if kind == "基准":
        return text.upper()
    if kind == "形位公差":
        return "|".join(s.strip() for s in text.replace("｜","|").split("|"))
    return text


def span(coords, size):
    x,y,u,v = coords
    return math.hypot((u-x)*size[0], (v-y)*size[1])


def calibration(items, size):
    for item in items:
        if item["kind"] == "校准":
            length = span(item["xy"], size)
            if length >= 2:
                return float(item["text"]) / length


def estimated(kind, coords, size, scale):
    length = span(coords, size)
    if length < 2:
        raise ValueError("请拉开至少两个像素，放大后更容易对准端点。")
    if not scale:
        raise ValueError("请先填入尺寸数值，或用“校准”设置已知长度后再留空估算。")
    return f"≈{approximate(length*scale)} mm"


def constrained(start, end, size):
    """Shift 以图像像素为坐标系锁定方向，避免宽高比影响角度。"""
    w,h = size
    dx,dy = (end[0]-start[0])*w, (end[1]-start[1])*h
    if abs(dx) > 2.4142*abs(dy):
        return end[0],start[1]
    if abs(dy) > 2.4142*abs(dx):
        return start[0],end[1]
    d = min(abs(dx), abs(dy))
    return start[0]+math.copysign(d,dx)/w, start[1]+math.copysign(d,dy)/h


def geometry(mark, size, stroke, face):
    """生成线段、封闭图形和居中文字。所有尺寸文字均来自用户输入或带 ≈ 的已校准估算。"""
    w,h = size
    kind, text = mark["kind"], mark["text"]
    x,y,u,v = (min(size[i%2]-1,t*size[i%2]) for i,t in enumerate(mark["xy"]))
    length = math.hypot(u-x,v-y)
    if length < 1:
        return []
    dx,dy = (u-x)/length, (v-y)/length
    fs = max(9, round(stroke*5.8))
    pen = max(1, round(stroke*.62))
    output = []

    def line(*coords):
        output.append(("line", coords, pen))

    def oval(cx,cy,r,fill=False):
        output.append(("disc" if fill else "oval", (cx-r,cy-r,cx+r,cy+r), pen))

    def box(left,top,right,bottom):
        output.append(("box", (left,top,right,bottom), pen))

    def words(cx,cy,value):
        output.append(("text", (cx,cy), value))

    def width(value):
        left,_,right,_ = face.getbbox(value)
        return right-left

    def arrow(tip_x, tip_y, ax, ay):
        d = min(.82*fs, .33*length)
        base_x, base_y = tip_x+d*ax,tip_y+d*ay
        a,b = ay*d*.28, -ax*d*.28
        output.append(("arrow", (tip_x,tip_y,base_x+a,base_y+b,base_x-a,base_y-b), pen))

    def inside(cx,cy,span,height):
        return (max(span*.5+pen,min(w-pen-span*.5,cx)),
                max(height*.5+pen,min(h-pen-height*.5,cy)))

    def diameter(cx,cy):
        r = .35*fs
        oval(cx,cy,r)
        line(cx-r,cy+r*1.18,cx+r,cy-r*1.18)

    def tolerance_symbol(name,cx,cy):
        r = .46*fs
        if name in ("位置度","圆度","同心度"):
            oval(cx,cy,.8*r)
            if name == "位置度":
                line(cx-r*1.3,cy,cx+r*1.3,cy)
                line(cx,cy-r*1.3,cx,cy+r*1.3)
            if name == "同心度":
                oval(cx,cy,.44*r)
        elif name == "垂直度":
            line(cx-r,cy+r,cx+r,cy+r)
            line(cx,cy-r,cx,cy+r)
        elif name == "平行度":
            for a in (-.4,.4):
                line(cx+(a-.45)*r,cy+r,cx+(a+.45)*r,cy-r)
        elif name == "平面度":
            line(cx-r*1.25,cy+.6*r,cx-.7*r,cy-.6*r,cx+1.25*r,cy-.6*r,cx+.7*r,cy+.6*r,cx-r*1.25,cy+.6*r)
        elif name in ("对称度","直线度"):
            line(cx-r,cy,cx+r,cy)
            if name == "对称度":
                for a in (-.55,.55):
                    line(cx-r*.74,cy+a*r,cx+r*.74,cy+a*r)

    if kind in ("中心线","圆心"):
        if kind == "圆心":
            r = length+fs*.3
            line(x-r,y,x+r,y)
            line(x,y-r,x,y+r)
        else:
            step = max(fs*1.65,length/100)
            for i in range(math.ceil(length/step)):
                for a,b in ((0,.68),(.8,.88)):
                    begin, end = (i+a)*step,min(length,(i+b)*step)
                    if begin < end:
                        line(x+dx*begin,y+dy*begin,x+dx*end,y+dy*end)
        return output

    if kind in ("尺寸","直径","半径","校准"):
        if kind in ("尺寸","校准"):
            offset = fs*1.35 if kind == "尺寸" else 0
            if (min(x,u) - dy*offset < pen or max(x,u)-dy*offset > w-pen or
                    min(y,v)+dx*offset < pen or max(y,v)+dx*offset > h-pen):
                offset = 0
            for xx,yy in ((x,y),(u,v)):
                line(xx,yy,xx-dy*(offset+fs*.35),yy+dx*(offset+fs*.35))
            x,y,u,v = x-dy*offset,y+dx*offset,u-dy*offset,v+dx*offset
        line(x,y,u,v)
        if kind != "半径":
            arrow(x,y,dx,dy)
        arrow(u,v,-dx,-dy)
        value = ("R" if kind == "半径" else "") + text + (" mm · 校准" if kind == "校准" else "")
        symbol = fs if kind == "直径" else 0
        tw,th = width(value)+symbol+fs*.6,fs*1.38
        shift = 0 if length > tw+fs*2 else max(fs*1.18,abs(dy)*tw*.55+fs*.32)
        cx,cy = inside((x+u)/2-dy*shift,(y+v)/2+dx*shift,tw,th)
        output.append(("white", (cx-tw/2,cy-th/2,cx+tw/2,cy+th/2), 0))
        if symbol:
            diameter(cx-tw/2+fs*.7,cy)
        words(cx+symbol/2,cy,value)
        return output

    if kind == "形位公差":
        parts = text.split("|")
        symbol = parts[1].startswith(("Ø","⌀","Φ","φ","ø"))
        if symbol:
            parts[1] = parts[1][1:].strip()
        widths = [fs*1.7, width(parts[1])+fs*(1.64 if symbol else .64)]
        widths.extend(max(fs*1.45, width(p)+fs*.62) for p in parts[2:])
        tw,th = sum(widths),fs*1.62
    elif kind in ("基准","序号"):
        tw = th = max(fs*1.65,width(text)+fs*.66)
    else:
        tw,th = width(text)+fs*.72,fs*1.52
    cx,cy = inside(u,v,tw,th)
    line(x,y,cx,cy)
    d = max(.001,math.hypot(cx-x,cy-y))
    ax,ay = (cx-x)/d,(cy-y)/d
    if kind == "基准":
        r = min(fs*.48,d*.18)
        output.append(("arrow", (x+ay*r,y-ax*r,x-ay*r,y+ax*r,x+ax*r*1.65,y+ay*r*1.65), pen))
    else:
        arrow(x,y,ax,ay)
    if kind == "序号":
        oval(cx,cy,tw/2,True)
        words(cx,cy,text)
    elif kind == "形位公差":
        start = cx-tw/2
        box(start,cy-th/2,start+tw,cy+th/2)
        for index, cell in enumerate(widths):
            mid = start+cell/2
            if index:
                line(start,cy-th/2,start,cy+th/2)
                if index==1 and symbol:
                    diameter(start+fs*.74,cy)
                    mid += fs*.5
                words(mid,cy,parts[index])
            else:
                tolerance_symbol(parts[0],mid,cy)
            start += cell
    else:
        box(cx-tw/2,cy-th/2,cx+tw/2,cy+th/2)
        words(cx,cy,text)
    return output
