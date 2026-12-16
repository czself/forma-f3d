"""画面和 PNG 共享同一曲线绘制器，显示抽稀不影响读数或统计。"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image, ImageDraw

from file_actions import copy_original
from mark_data import font
from signal_log_data import Axis, Log, fmt, check, difference, span_label

INK = "#142e4c"
MUTED = "#546c87"
LIGHT = "#dce6f1"
PALE = "#f3f7fc"
AMBER = "#ac5307"
COLORS = ("#1367cd", "#068078", "#8654c1", "#be5426")


@dataclass(frozen=True)
class Stats:
    total: int
    missing: int
    low: float
    mean: float
    high: float


def summarize(y):
    good = y[np.isfinite(y)]
    if not len(good):
        return Stats(len(y), len(y), math.nan, math.nan, math.nan)
    return Stats(len(y), len(y)-len(good), float(good.min()), float(good.mean()), float(good.max()))


def samples(x, y, lo, hi, pixels):
    """First/min/max/last finite sample per horizontal pixel, in original order."""
    valid = np.flatnonzero(np.isfinite(y))
    if len(valid) <= 2*pixels:
        return valid
    bins = ((x[valid]-lo)/(hi-lo)*pixels).astype(np.int32)
    first = np.r_[0, np.flatnonzero(np.diff(bins))+1]
    end = np.r_[first[1:], len(valid)]
    ys = y[valid]
    offsets = np.arange(len(ys))
    def extreme(op):
        limit = op.reduceat(ys, first)
        matches = np.where(ys == np.repeat(limit, end-first), offsets, len(ys))
        return np.minimum.reduceat(matches, first)
    return valid[np.unique(np.concatenate((first, extreme(np.minimum), extreme(np.maximum), end-1)))]


def series_points(axis, y, i, j, lo, hi, pixels):
    """Split on omitted values and long sample intervals, even between pixel buckets."""
    segment = y[i:j]
    indices = samples(axis.x[i:j], segment, lo, hi, pixels)
    missing = ~np.isfinite(segment)
    gaps = axis.gaps[(axis.gaps > i) & (axis.gaps < j)]-i
    missing[gaps] = True
    breaks = np.diff(np.cumsum(missing)[indices]) > 0
    return indices+i, np.flatnonzero(breaks)+1


def span_stats(axis, i, j):
    gaps = axis.gaps[(axis.gaps > i) & (axis.gaps < j)]
    repeats = int(np.count_nonzero((axis.repeats > i) & (axis.repeats < j)))
    return gaps, repeats


@dataclass(frozen=True)
class Geometry:
    left: int
    right: int
    top: int
    bottom: int
    lo: float
    hi: float
    tracks: list

    def x_at(self, x):
        return self.lo + (self.hi-self.lo) * min(1., max(0., (x-self.left)/(self.right-self.left)))

    def pos(self, value):
        return self.left + (value-self.lo)/(self.hi-self.lo)*(self.right-self.left)


@dataclass(frozen=True)
class Track:
    index: int
    color: str
    top: int
    bottom: int
    low: float
    high: float
    stats: Stats

    def point(self, value):
        return self.bottom-(value-self.low)/(self.high-self.low)*(self.bottom-self.top)


def ellipsis(draw, value, face, width):
    if draw.textlength(value, font=face) <= width:
        return value
    i, j = 0, len(value)
    while i < j:
        k = (i+j+1)//2
        if draw.textlength(value[:k]+"…", font=face) > width:
            j = k-1
        else:
            i = k
    return value[:i]+"…"


def x_label(x, kind, precision):
    if kind == "rows":
        return f"{x:.0f}"
    if kind == "date":
        return f"{x:.6f}".rstrip("0").rstrip(".")
    return fmt(x, precision)


def render(log: Log, axis: Axis, selected, lo, hi, width, height, scale=1., title=False):
    """All coordinates in image pixels. Marker overlay on the Tk canvas uses Geometry."""
    if not selected or hi <= lo or width < 210 or height < 38+len(selected)*43:
        raise ValueError("请至少选择一列数值，并放大窗口。")
    i, j = axis.limits(lo, hi)
    if i >= j:
        raise ValueError("此范围没有数据，请重新选择。")
    s = max(.6, min(scale, width/390, height/(90*len(selected)+53)))
    def px(n):
        return max(1, round(s*n))

    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    small, regular, bold = font(px(12)), font(px(13)), font(px(14))
    def text(x, y, value, color=INK, face=regular, anchor="lm"):
        draw.text((round(x), round(y)), value, font=face, fill=color, anchor=anchor)

    def rule(x1, y1, x2, y2, color=LIGHT):
        draw.line((x1, y1, x2, y2), fill=color, width=px(.65))

    left, right = px(83), width-px(35)
    top, bottom = px(61 if title else 3), height-px(57)
    if title:
        text(left, px(24), ellipsis(draw, log.name, bold, width*.45), face=bold)
        text(right, px(24), f"第 {i+1} 至 {j} 行     ·     {j-i:,} 个采样点", MUTED, regular, "rm")
        rule(px(12), px(51), width-px(12), px(51))
    chart = Geometry(left, right, top, bottom, lo, hi, [])
    bins = max(2, min(8, (right-left)//px(115)))
    is_time = axis.index is not None and log.kinds[axis.index] != "number"
    kind = "rows" if axis.index is None else "date" if is_time else "number"
    if kind == "rows":
        ticks = np.unique(np.rint(np.linspace(axis.x[i], axis.x[j-1], min(j-i, bins+1))))
    else:
        ticks = np.linspace(lo, hi, bins+1)
    precision = max(5, min(14, 3+math.ceil(math.log10(max(1, abs(hi)/(hi-lo))))))
    previous = -1
    for tick in ticks:
        label = x_label(tick, kind, precision)
        size = draw.textlength(label, font=small)
        pos = max(size/2+2, min(width-size/2-2, chart.pos(tick)))
        if pos-size/2 > previous:
            text(pos, bottom+px(16), label, MUTED, small, "mm")
            previous = pos + size/2+px(8)
    axis_name = axis.name
    if is_time or axis.offset:
        axis_name += "    ·    起点 "+axis.label(log, 0)+"    ·    相对"+(axis.unit or "数值")
    text(left, height-px(14), ellipsis(draw, axis_name, small, width-left-px(170)), MUTED, small)
    gaps, repeats = span_stats(axis, i, j)
    notice = []
    if len(gaps):
        notice.append(f"断档 {len(gaps)} 处")
    if repeats:
        notice.append(f"重复 {repeats} 处")
    if notice:
        text(width-px(10), height-px(14), "    ".join(notice), AMBER, small, "rm")

    # For each curve keep an independent vertical scale and synchronize the x-coordinate.
    pitch = (bottom-top)/len(selected)
    for level, column in enumerate(selected):
        color = COLORS[level]
        y = log.values[column]
        stats = summarize(y[i:j])
        y1 = round(top + pitch*level)+px(34)
        y2 = round(top + pitch*(level+1))
        if not math.isfinite(stats.low):
            low, high = 0., 1.
        else:
            pad = (stats.high-stats.low)*.11 or max(abs(stats.low)*.05, .5)
            low, high = stats.low-pad, stats.high+pad
        track = Track(column, color, y1, y2, low, high, stats)
        chart.tracks.append(track)
        header = y1-px(17)
        draw.rounded_rectangle((px(10), header-px(6), px(23), header+px(6)), fill=color, radius=px(3))
        chunks = [("最小", stats.low), ("均值", stats.mean), ("最大", stats.high)]
        summary = "      ".join(k+"  "+fmt(v, 6) for k,v in chunks)
        missing = f"缺测 {stats.missing}" if stats.missing else ""
        if missing:
            summary += "      "+missing
        if draw.textlength(summary, font=small) > width*.68:
            summary = "   ".join(k+fmt(v, 4) for k,v in chunks[::2]) + "   "+missing
        summary = ellipsis(draw, summary, small, width*.68)
        available = width-px(55)-draw.textlength(summary, font=small)
        text(px(31), header, ellipsis(draw, log.names[column], bold, available), color, bold)
        text(width-px(10), header, summary, MUTED, small, "rm")
        draw.rectangle((left, y1, right, y2), fill="#f7faff")
        for tick in ticks:
            xp = round(chart.pos(tick))
            rule(xp, y1, xp, y2)
        if len(gaps):
            # Bounded by visible pixel count even for very irregular files.
            a = np.rint(chart.pos(axis.x[gaps-1])).astype(int)
            b = np.rint(chart.pos(axis.x[gaps])).astype(int)
            last = np.r_[np.flatnonzero(np.diff(a)), len(a)-1]
            for u, v in zip(a[last], b[last]):
                draw.rectangle((int(u), y1, max(int(u)+1, int(v)), y2), fill="#ffead1")
        for v in np.linspace(low, high, 5 if y2-y1 >= px(140) else 3):
            ypos = round(track.point(v))
            rule(left, ypos, right, ypos)
            label = fmt(v, 5)
            if draw.textlength(label, font=small) > left-px(8):
                label = fmt(v, 3)
            text(left-px(7), ypos, label, MUTED, small, "rm")
        if stats.total == stats.missing:
            text((left+right)//2, (y1+y2)//2, "此列在当前范围内没有有效读数", MUTED, regular, "mm")
            continue
        indices, breaks = series_points(axis, y, i, j, lo, hi, right-left)
        points = np.column_stack((chart.pos(axis.x[indices]), track.point(y[indices])))
        coords = np.rint(points).astype(int).tolist()
        radius = px(2.8)
        for start, end in zip([0, *breaks], [*breaks, len(coords)]):
            if end-start > 1:
                draw.line([tuple(pt) for pt in coords[start:end]], fill=color, width=px(1.9))
            if end-start == 1 or len(coords) <= (right-left)/px(22):
                for xx, yy in coords[start:end]:
                    draw.ellipse((xx-radius,yy-radius,xx+radius,yy+radius), fill=color)
    return image, chart


def mark_interval(image, chart, log, axis, pair):
    """Show both raw sample positions and a legible B−A table under the chart."""
    a, b = pair
    if not all(0 <= n < log.size and chart.lo <= axis.x[n] <= chart.hi for n in pair):
        raise ValueError("两点不在当前范围内，请重新选点。")
    height = image.height + 150 + 54*len(chart.tracks)
    out = Image.new("RGB", (image.width, height), "white")
    out.paste(image)
    draw = ImageDraw.Draw(out)
    title, normal = font(34), font(30)
    for n, letter, color in ((a, "A", "#1265cb"), (b, "B", "#c45212")):
        x = round(chart.pos(axis.x[n]))
        top = chart.tracks[0].top
        for y in range(top, chart.bottom, 21):
            draw.line((x, y, x, min(chart.bottom, y+11)), fill=color, width=3)
        y = top+24 if n == a else chart.bottom-24
        draw.rounded_rectangle((x-23, y-23, x+23, y+23), radius=7, fill=color)
        draw.text((x, y), letter, fill="white", font=title, anchor="mm")
        for track in chart.tracks:
            v = log.values[track.index][n]
            if math.isfinite(v):
                y = track.point(v)
                draw.ellipse((x-7, y-7, x+7, y+7), fill=color, outline="white", width=2)
    top = image.height + 10
    draw.rectangle((0, top, out.width, height), fill=PALE)
    label = f"两点差值    B − A     /     A 第 {a+1:,} 行     /     B 第 {b+1:,} 行     /     {span_label(log, axis, a, b)}"
    draw.text((55, top+40), label, font=title, fill=INK, anchor="lm")
    columns = ((55, 565), (660, 540), (1240, 540), (1820, 530))
    for (x, width), value in zip(columns, ("数据列", "A 原始读数", "B 原始读数", "差值    B − A")):
        draw.text((x, top+97), value, font=normal, fill=MUTED, anchor="lm")
    for i, track in enumerate(chart.tracks):
        k = track.index
        row = [log.names[k], log.readout(k, a, 14), log.readout(k, b, 14), difference(log, k, a, b)]
        for (x, width), value in zip(columns, row):
            draw.text((x, top+150+i*54), ellipsis(draw, value, normal, width),
                      font=normal, fill=track.color, anchor="lm")
    return out


def export_png(path, log, axis, selected, lo, hi, stop=None, *, pair=None):
    target = Path(path)
    if target.suffix.lower() != ".png":
        raise ValueError("请保留 .png 扩展名。")
    check(stop)
    log.verify()
    im, chart = render(log, axis, selected, lo, hi, 2400, 960 + 200*len(selected), scale=2.4, title=True)
    if pair is not None:
        im = mark_interval(im, chart, log, axis, pair)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".forma-log-") as folder:
        staged = Path(folder)/"曲线.png"
        im.save(staged, format="PNG")
        check(stop)
        log.verify()
        return copy_original(staged, target)
