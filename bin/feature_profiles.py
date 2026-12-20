"""实体特征的二维轮廓、尺寸检查与阵列坐标。输入均为毫米或度。"""
from __future__ import annotations

import math
import re


PROFILES = {
    "extrude": "轮廓拉伸",
    "extrude_cut": "拉伸切除",
    "revolve": "旋转凸台",
    "revolve_cut": "旋转切除",
    "loft": "放样凸台",
    "loft_cut": "放样切除",
    "sweep": "扫描凸台",
    "sweep_cut": "扫描切除",
}
EXTRA = {**PROFILES, "countersink": "锥形沉头孔", "rib": "加强筋"}
SIZES = {
    "rib": ("length", "thickness", "depth", "tip", "angle"),
    "extrude": ("depth", "angle"),
    "revolve": ("angle", "start"),
    "loft": ("depth", "angle"),
    "sweep": ("diameter", "corner", "angle"),
    "countersink": ("diameter", "sink_diameter", "sink_angle", "depth"),
}
TOL = 1e-6


def _regular(n, radius):
    return [[round(radius*math.cos(i*math.tau/n), 6), round(radius*math.sin(i*math.tau/n), 6)]
            for i in range(n)]


def template_names(mode):
    return {
        "extrude": ("六边形", "三角形", "L 形", "十字形", "五边形", "八边形", "矩形"),
        "loft": ("方锥台", "六角锥台", "三角锥台", "偏心过渡"),
        "revolve": ("台阶轴", "环形台", "锥台", "斜口环", "圆柱", "带槽轴"),
        "sweep": ("U 形", "直角弯", "S 形", "直线"),
    }[mode]


def template(mode, name=None):
    name = name or template_names(mode)[0]
    if mode == "loft":
        first = template("extrude", {"六角锥台": "六边形", "三角锥台": "三角形"}.get(name, "矩形"))["points"]
        shift = 4 if name == "偏心过渡" else 0
        return {"points": first, "top_points": [[x*.6+shift, y*.6] for x, y in first]}
    return {"points": {
        "六边形": _regular(6, 10),
        "三角形": [[-10, -6], [10, -6], [0, 8]],
        "L 形": [[-10, -8], [10, -8], [10, -3], [-5, -3], [-5, 8], [-10, 8]],
        "十字形": [[-3, -10], [3, -10], [3, -3], [10, -3], [10, 3], [3, 3],
                  [3, 10], [-3, 10], [-3, 3], [-10, 3], [-10, -3], [-3, -3]],
        "五边形": _regular(5, 10),
        "八边形": _regular(8, 10),
        "矩形": [[-10, -7], [10, -7], [10, 7], [-10, 7]],
        "台阶轴": [[0, 0], [9, 0], [9, 3], [5, 3], [5, 8], [0, 8]],
        "环形台": [[4, 0], [8, 0], [8, 5], [4, 5]],
        "锥台": [[0, 0], [10, 0], [5, 7], [0, 7]],
        "斜口环": [[4, 0], [10, 0], [8, 6], [4, 6]],
        "圆柱": [[0, 0], [8, 0], [8, 6], [0, 6]],
        "带槽轴": [[0, 0], [7, 0], [7, 4], [5, 4], [5, 6], [7, 6], [7, 9], [0, 9]],
        "U 形": [[0, 0], [0, 10], [22, 10], [22, 0]],
        "直角弯": [[0, 0], [0, 10], [14, 10]],
        "S 形": [[0, 0], [0, 8], [12, 8], [12, 16]],
        "直线": [[0, 0], [0, 10]],
    }[name]}


def valid_number(v):
    return type(v) in (int, float) and abs(v) <= 1e6 and math.isfinite(v)


def points_text(pts):
    return "\n".join(f"{x}  {y}" for x, y in pts)


def parse_points(text, mode):
    if len(text) > 4096:
        raise ValueError("坐标表过长。每行填写一对坐标。")
    pts = []
    for i, line in enumerate(re.split(r"[;；\n]", text), 1):
        if not line.strip():
            continue
        parts = re.split(r"[，,\s]+", line.strip())
        try:
            row = [float(p) for p in parts]
        except ValueError:
            row = []
        if len(row) != 2 or not all(valid_number(n) for n in row):
            raise ValueError(f"第 {i} 行请填写两个有效数字，用空格或逗号分隔。")
        pts.append(row)
    if mode != "sweep" and len(pts) >= 4 and pts[0] == pts[-1]:
        pts.pop()
    count_range(pts, mode)
    return pts


def count_range(points, mode):
    low, high = (2, 24) if mode == "sweep" else (3, 48)
    if not isinstance(points, list) or not low <= len(points) <= high:
        raise ValueError(f"{'扫描路径' if mode == 'sweep' else '闭合轮廓'}需要 {low} 至 {high} 个点。")


def sub(a, b):
    return a[0]-b[0], a[1]-b[1]


def dot(u, v):
    return u[0]*v[0]+u[1]*v[1]


def cross(u, v):
    return u[0]*v[1]-u[1]*v[0]


def signed_area(p):
    return sum(cross(sub(a, p[0]), sub(b, p[0])) for a, b in zip(p, p[1:]))/2


def segment_gap(a, b, c, d):
    u, v, delta = sub(b, a), sub(d, c), sub(c, a)
    det = cross(u, v)
    if abs(det) > 1.e-14 and 0 <= cross(delta, v)/det <= 1 and 0 <= cross(delta, u)/det <= 1:
        return 0.

    def distance(p, base, edge):
        w = sub(p, base)
        t = min(1, max(0, dot(w, edge)/dot(edge, edge)))
        return math.hypot(w[0]-t*edge[0], w[1]-t*edge[1])

    return min(distance(a, c, v), distance(b, c, v), distance(c, a, u), distance(d, a, u))


def check_path(pts, mode, diameter=0.):
    count_range(pts, mode)
    for i, point in enumerate(pts):
        if not isinstance(point, list) or len(point) != 2 or not all(valid_number(n) for n in point):
            raise ValueError(f"第 {i+1} 个点的坐标无效。")
        if any(math.dist(prev, point) <= TOL for prev in pts[:i]):
            raise ValueError(f"第 {i+1} 个点与已有点重合，请删除重复点。")
    closed = mode != "sweep"
    n = len(pts)
    edges = n if closed else n-1
    for i in range(edges):
        a, b = pts[i], pts[(i+1) % n]
        if closed or i:
            u, v = sub(a, pts[i-1]), sub(b, a)
            if abs(cross(u, v)) < 1e-8*math.hypot(*u)*math.hypot(*v):
                raise ValueError(f"第 {i+1} 点与相邻点共线或折返，请移动或删除这个点。")
        for j in range(i+2, edges):
            if closed and i == 0 and j == n-1:
                continue
            if segment_gap(a, b, pts[j], pts[(j+1) % n]) <= diameter+TOL:
                raise ValueError(f"第 {i+1}、{j+1} 段交叉或过近，请移开。")
    if closed and abs(signed_area(pts)) < TOL:
        raise ValueError("轮廓面积过小。")


def path_bends(pts, corner):
    """Return the incoming/outgoing tangent points, circular centre and turn per bend."""
    bends = []
    last = 0.
    for i in range(1, len(pts)):
        u = sub(pts[i], pts[i-1])
        length = math.hypot(*u)
        if i+1 == len(pts):
            if last+TOL >= length:
                raise ValueError("末段太短，请减小弯曲半径或加长末段。")
            break
        v = sub(pts[i+1], pts[i])
        turn = math.atan2(cross(u, v), dot(u, v))
        reach = corner*math.tan(abs(turn)/2)
        if last+reach+TOL >= length:
            raise ValueError(f"第 {i} 段太短，请减小弯曲半径或增大点间距。")
        last = reach
        u = [value/length for value in u]
        v = [value/math.hypot(*v) for value in v]
        tangent = [coord-dirn*reach for coord, dirn in zip(pts[i], u)]
        end = [coord+dirn*reach for coord, dirn in zip(pts[i], v)]
        sign = 1 if turn > 0 else -1
        centre = [tangent[0]-u[1]*corner*sign, tangent[1]+u[0]*corner*sign]
        bends.append((tangent, end, centre, turn))
    return bends


def sink_depth(diameter, sink_diameter, sink_angle):
    if not 10 <= sink_angle <= 170:
        raise ValueError("请填写 10° 到 170° 的锥面夹角。")
    if diameter <= TOL or sink_diameter <= diameter+2*TOL:
        raise ValueError("沉头大径必须大于直孔直径，且直孔直径为正数。")
    value = (sink_diameter-diameter)/(2*math.tan(math.radians(sink_angle/2)))
    if value <= TOL:
        raise ValueError("锥面深度过小。")
    return value


def validate(op):
    """Check every stored profile, including suppressed ones, before opening its editor."""
    kind = op["type"]
    mode = kind.split("_")[0]
    face = op.get("face", "+Z")
    if face not in ("+X", "-X", "+Y", "-Y", "+Z", "-Z"):
        raise ValueError("方向不正确。")
    coords = {"X": "yz", "Y": "xz", "Z": "xy"}[face[1]]
    optional = {"plane"}
    if mode == "revolve":
        optional.add("start")
    elif mode != "countersink":
        optional.add("angle")
    if mode == "sweep":
        optional.add("corner")
    dimensions = {*coords, *SIZES[mode], "plane"}
    if mode == "rib":
        optional.add("tip")
    sections = set() if mode in ("countersink", "rib") else {"points"}
    if mode == "loft":
        sections.add("top_points")
    if set(op)-dimensions-sections-{"type", "face", "suppressed"} or type(op.get("suppressed", False)) is not bool:
        raise ValueError("特征包含不支持的参数。")
    for key in dimensions:
        if key in op or key not in optional:
            if not valid_number(op.get(key)):
                raise ValueError("特征缺少必要尺寸或坐标超出范围。")
    depth = op.get("depth", 0)
    if depth < 0:
        raise ValueError("深度不能为负数。")
    if mode == "rib":
        if min(depth, op["length"], op["thickness"]) <= TOL:
            raise ValueError("筋板长度、厚度、起点高度必须为正数。")
        tip = op.get("tip", 0)
        if tip and not TOL < tip <= depth:
            raise ValueError("末端高度请填 0 或不高于起点的正数。")
        return
    if mode == "countersink":
        length = sink_depth(op["diameter"], op["sink_diameter"], op["sink_angle"])
        if depth and depth-length <= TOL:
            raise ValueError(f"锥面深 {length:g} mm，直孔深度必须更大，贯穿填 0。")
        return
    p = op.get("points")
    check_path(p, mode, op.get("diameter", 0))
    if mode == "sweep":
        if p[0] != [0, 0] or p[1][0] or p[1][1] <= TOL:
            raise ValueError("扫描起点为 (0,0)，第二点须沿法线，例如 (0,10)。")
        if any(y < 0 for x, y in p):
            raise ValueError("扫描路径的法向距离不能为负数。")
        r = op["diameter"]/2
        corner = op.get("corner", 0.)
        if r <= TOL/2 or corner < 0 or (len(p) > 2 and corner <= r+TOL):
            raise ValueError("截面直径须为正，弯曲半径需大于截面半径。")
        path_bends(p, corner)
    elif mode == "revolve":
        if not TOL < op["angle"] <= 360:
            raise ValueError("旋转量应大于零且最多 360°。")
        if any(x < 0 or y < 0 for x, y in p):
            raise ValueError("半径和轴向距离均不能小于零。")
        if not any(p[i-1][1] == y == 0 for i, (x, y) in enumerate(p)):
            raise ValueError("旋转截面需有一条边落在基准面上。")
    elif depth <= TOL and not (kind == "extrude_cut" and depth == 0):
        raise ValueError("拉伸凸台和放样距离须为正数。拉伸切除贯穿填 0。")
    if mode == "loft":
        top = op.get("top_points")
        check_path(top, mode)
        if len(p) != len(top) or signed_area(p)*signed_area(top) <= 0:
            raise ValueError("两个截面需要相同的顶点数量和绕行方向。")
        for i in range(len(p)):
            if dot(sub(p[i], p[i-1]), sub(top[i], top[i-1])) <= 0:
                raise ValueError("两个截面的对应边方向不一致，请调整起点或顶点次序。")


def summary(op):
    validate(op)
    mode = op["type"].split("_")[0]
    if mode == "rib":
        return f"长 {op['length']:g} · 厚 {op['thickness']:g}", f"{op['depth']:g} → {op.get('tip',0):g}"
    if mode == "countersink":
        size = f"Ø{op['diameter']:g} / Ø{op['sink_diameter']:g} × {op['sink_angle']:g}°"
        return size, op["depth"] or "贯穿"
    points = op["points"]
    if mode == "revolve":
        return f"R{max(p[0] for p in points):g} · {op['angle']:g}°", f"{max(p[1] for p in points):g}"
    if mode == "sweep":
        return f"Ø{op['diameter']:g} · {len(points)-1} 段", f"{max(p[1] for p in points):g}"
    if mode == "loft":
        return f"双截面 · {len(points)} 边", op["depth"]
    return f"{len(points)} 边 · {op.get('angle', 0):g}°", op["depth"] or "贯穿"


def transform_profile(item, rotation=0, mirror=None):
    """Apply the same in-plane change to the local geometry and its occurrence."""
    mode = item["type"].split("_")[0]
    if mode == "revolve":
        start = item.get("start", 0)
        if mirror:
            start = (180 if mirror == "mirror-u" else 0)-start-item["angle"]
        item["start"] = (start+rotation) % 360
    elif mode in ("extrude", "loft", "sweep", "rib"):
        angle = item.get("angle", 0)
        if mirror:
            angle = (180 if mirror == "mirror-u" else 0)-angle
            if mode != "sweep":
                for key in ("points", "top_points"):
                    if key in item:
                        item[key] = [[x, -y] for x, y in item[key]]
        item["angle"] = (angle+rotation) % 360
