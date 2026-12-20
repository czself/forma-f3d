"""单实体零件。尺寸单位为毫米，草图原点在底面中心，向 +Z 拉伸。"""

import json
import math
from dataclasses import asdict, dataclass, field, fields, replace
from sys import float_info


def _numbers(*values):
    for value in values:
        if type(value) not in (int, float) or not -float_info.max <= value <= float_info.max:
            raise ValueError("尺寸和坐标必须是有限数字。")


def _touches(distance, limit):
    # 旋转后的相切坐标会有舍入误差，零间隙会让布尔切除失效。
    return distance <= limit or math.isclose(distance, limit, abs_tol=1e-9)


@dataclass
class Hole:
    x: float
    y: float
    diameter: float
    depth: float = 0.0
    counterbore: float = 0.0
    counter_depth: float = 0.0
    length: float = 0.0
    angle: float = 0.0

    @property
    def radius(self):
        return (self.counterbore or self.diameter) / 2

    def endpoints(self):
        """长圆槽两端圆心；圆孔的两个端点重合。"""
        half = (self.length - self.diameter) / 2 if self.length else 0
        angle = math.radians(self.angle % 360)
        dx, dy = half * math.cos(angle), half * math.sin(angle)
        return (self.x - dx, self.y - dy), (self.x + dx, self.y + dy)

    def slot_outline(self):
        """以槽中心为原点的逆时针轮廓，两段半圆各用 32 条边。"""
        half = (self.length - self.diameter) / 2
        angle = math.radians(self.angle % 360)
        dx, dy = half * math.cos(angle), half * math.sin(angle)
        for x, y, start in ((dx, dy, angle - math.pi/2), (-dx, -dy, angle + math.pi/2)):
            for i in range(33):
                a = start + i * math.pi / 32
                yield x + self.radius * math.cos(a), y + self.radius * math.sin(a)

    def distance(self, x, y):
        """测量点到孔心或槽中心线段的最近距离。"""
        if not self.length:
            return math.hypot(x - self.x, y - self.y)
        angle = math.radians(self.angle % 360)
        dx, dy = x - self.x, y - self.y
        along = dx * math.cos(angle) + dy * math.sin(angle)
        across = dy * math.cos(angle) - dx * math.sin(angle)
        return math.hypot(max(0, abs(along) - (self.length - self.diameter) / 2), across)

    def overlaps(self, other):
        reach = self.radius + other.radius
        if not self.length:
            return _touches(other.distance(self.x, self.y), reach)
        if not other.length:
            return _touches(self.distance(other.x, other.y), reach)
        a, b = self.endpoints()
        c, d = other.endpoints()

        def side(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

        # 两条中心线交叉时，四个端点均可能远离对方。
        if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
            return True
        closest = min(other.distance(*a), other.distance(*b), self.distance(*c), self.distance(*d))
        return _touches(closest, reach)

    def cutter(self, thickness):
        """刀具原点位于板顶面，所有深度共用这一基准。"""
        extra = thickness * 0.1
        bottom = -self.depth if self.depth else -thickness - extra
        if self.length:
            points = ", ".join(f"({x:.14g},{y:.14g})" for x, y in self.slot_outline())
            return f"extrude2d([{points}], z0={bottom}, z1={extra})"
        radius = self.diameter / 2
        if self.counterbore:
            shoulder = -self.counter_depth
            return (
                f"revolve([(0,{bottom}), ({radius},{bottom}), ({radius},{shoulder}), "
                f"({self.radius},{shoulder}), ({self.radius},{extra}), (0,{extra})], segs=96)"
            )
        return f"cyl({radius}, {extra - bottom}, segs=96, z0={bottom})"


@dataclass
class Part:
    profile: str = "rectangle"
    width: float = 120.0
    height: float = 80.0
    depth: float = 12.0
    corner: float = 8.0
    edge: float = 1.0
    holes: list[Hole] = field(default_factory=list)
    constraints: list[dict] = field(default_factory=list)
    active: str = "默认"
    configurations: list[dict] = field(default_factory=list)

    def configuration(self):
        return dict(name=self.active,width=self.width,height=self.height,depth=self.depth,
                    corner=self.corner,edge=self.edge)

    def select_config(self,name):
        if name==self.active:
            return self
        for i,row in enumerate(self.configurations):
            if row["name"]==name:
                others=self.configurations.copy()
                others[i]=self.configuration()
                return self.changed(active=name,configurations=others,**{k:v for k,v in row.items() if k!="name"})
        raise ValueError("未找到指定的尺寸配置。")

    def changed(self,**fields):
        from sketch_relations import solve
        updated=replace(self,**fields)
        _numbers(updated.width,updated.height)
        return solve(updated,self)

    def constrain(self,indices,kind,value=None):
        from sketch_relations import bind
        return bind(self,kind,indices,value)

    def _clearance(self, x: float, y: float) -> float:
        """孔中心至外轮廓的有符号距离，轮廓内为正。"""
        if self.profile == "circle":
            return self.width / 2 - math.hypot(x, y)
        dx = abs(x) - self.width / 2 + self.corner
        dy = abs(y) - self.height / 2 + self.corner
        if dx > 0 and dy > 0:
            return self.corner - math.hypot(dx, dy)
        return self.corner - max(dx, dy)

    def _indices(self, selection):
        """保留点选顺序，首个特征为基准。"""
        try:
            indices = (selection,) if type(selection) is int else tuple(selection)
        except TypeError as exc:
            raise ValueError("请选择有效的孔或槽。") from exc
        if not indices or any(type(i) is not int or not 0 <= i < len(self.holes) for i in indices):
            raise ValueError("请选择有效的孔或槽。")
        if len(set(indices)) != len(indices):
            raise ValueError("同一孔槽不能重复选择。")
        return indices

    def _with_holes(self, holes):
        result = self.changed(holes=holes)
        result.validate()
        return result

    def translate(self, indices, dx, dy, *, copy=False):
        """同时移动或复制一组孔槽，全部就位后再校验。"""
        indices = self._indices(indices)
        _numbers(dx, dy)
        holes = self.holes.copy()
        for i in indices:
            source = self.holes[i]
            target = replace(source, x=source.x + dx, y=source.y + dy)
            if copy:
                holes.append(target)
            else:
                holes[i] = target
        return self._with_holes(holes)

    def relate(self, indices, relation):
        """一次性调整参数。对齐以首选为准，均布固定两端的中心。"""
        indices = self._indices(indices)
        if len(indices) < 2:
            raise ValueError("请至少选择两个孔槽。")
        holes = self.holes.copy()
        if relation in ("distribute_x", "distribute_y"):
            axis = "x" if relation == "distribute_x" else "y"
            order = sorted(indices, key=lambda i: getattr(holes[i], axis))
            low = getattr(holes[order[0]], axis)
            high = getattr(holes[order[-1]], axis)
            if len(order) < 3 or low == high:
                raise ValueError("均布至少需要三个孔槽，且所选方向的两端不能重合。")
            pitch = (high - low) / (len(order) - 1)
            for n, i in enumerate(order[1:-1], 1):
                holes[i] = replace(holes[i], **{axis: low + pitch * n})
        else:
            field = {"horizontal": "y", "vertical": "x", "diameter": "diameter",
                     "parallel": "angle"}.get(relation)
            if field is None:
                raise ValueError("未知的几何关系。")
            if field == "angle" and not all(holes[i].length for i in indices):
                raise ValueError("平行操作仅适用于长圆槽。")
            value = getattr(holes[indices[0]], field)
            for i in indices[1:]:
                holes[i] = replace(holes[i], **{field: value})
        return self._with_holes(holes)

    def pattern(self, indices, count, dx=0, dy=0, *, circular=False):
        """将选中组作为一个阵列单元，整圆阵列同时转动槽轴。"""
        indices = self._indices(indices)
        if type(count) is not int or not 2 <= count <= 64:
            raise ValueError("阵列总数须为 2 到 64 的整数。")
        _numbers(dx, dy)
        holes = self.holes.copy()
        for n in range(1, count):
            angle = n * math.tau / count
            for i in indices:
                source = self.holes[i]
                orientation = source.angle
                if circular:
                    x = source.x * math.cos(angle) - source.y * math.sin(angle)
                    y = source.x * math.sin(angle) + source.y * math.cos(angle)
                    if source.length:
                        orientation = (orientation + n * 360 / count) % 360
                else:
                    x, y = source.x + n * dx, source.y + n * dy
                holes.append(replace(source, x=round(x, 8), y=round(y, 8), angle=orientation))
        return self._with_holes(holes)

    def mirror(self, index, direction):
        """以草图中心线为基准生成独立副本，拒绝重叠和相切。"""
        axes = {"左右": [(-1,1)], "上下": [(1,-1)], "四角": [(-1,1),(1,-1),(-1,-1)]}
        if direction not in axes:
            raise ValueError("请选择要镜像的孔或槽和镜像方向。")
        indices = self._indices(index)
        holes = self.holes.copy()
        for sx, sy in axes[direction]:
            for i in indices:
                source = self.holes[i]
                other = replace(source, x=source.x*sx, y=source.y*sy)
                if source.length and sx != sy:
                    # A straight slot is unchanged by a 180-degree rotation.
                    other.angle = (-source.angle) % 180
                if other.x == source.x and other.y == source.y:
                    raise ValueError("选中的孔槽位于镜像中心线上，请先移动它或换一个方向。")
                holes.append(other)
        return self._with_holes(holes)

    def validate(self) -> None:
        if self.profile not in ("rectangle", "circle"):
            raise ValueError("草图轮廓必须是矩形或圆形。")
        _numbers(self.width, self.height, self.depth, self.corner, self.edge)
        if self.depth <= 0 or self.width <= 0:
            raise ValueError("宽度或直径以及拉伸厚度必须大于零。")
        if self.edge < 0 or self.edge >= self.depth:
            raise ValueError("顶边倒角须大于等于零且小于拉伸厚度。")
        if self.profile == "circle":
            if self.edge >= self.width / 2:
                raise ValueError("顶边倒角必须小于圆盘半径。")
        else:
            if self.height <= 0:
                raise ValueError("矩形高度必须大于零。")
            short = min(self.width, self.height)
            # Forma 会缩小过大的倒角。先按八段圆角的有效范围校验。
            if not 0 <= self.corner <= short * 0.45:
                raise ValueError(f"圆角半径须在 0 至 {short * 0.45:g} 毫米之间。")
            limit = 0.9 * min(self.depth, short / 2)
            if self.corner:
                limit = min(limit, 0.9 * self.corner * math.cos(math.pi / 32), short / 3)
            if self.edge > limit:
                raise ValueError(f"顶边倒角过大，按当前圆角和厚度最多可取 {limit:g} 毫米。")

        if not isinstance(self.holes, list):
            raise ValueError("孔特征必须是列表。")
        for index, hole in enumerate(self.holes, 1):
            if not isinstance(hole, Hole):
                raise ValueError(f"孔 {index} 数据格式错误。")
            _numbers(hole.x, hole.y, hole.diameter, hole.depth, hole.counterbore,
                     hole.counter_depth, hole.length, hole.angle)
            if hole.diameter <= 0:
                raise ValueError(f"特征 {index} 的孔径或槽宽必须大于零。")
            if not 0 <= hole.depth < self.depth:
                raise ValueError(f"特征 {index} 的深度须大于等于零且小于板厚，贯穿请填 0。")
            if hole.length and hole.length <= hole.diameter:
                raise ValueError(f"特征 {index} 的槽总长必须大于槽宽。")
            if hole.counterbore or hole.counter_depth:
                if hole.length:
                    raise ValueError(f"特征 {index} 的长圆槽不能叠加沉孔。")
                if hole.counterbore <= hole.diameter:
                    raise ValueError(f"特征 {index} 的沉孔外径必须大于直孔直径。")
                if not 0 < hole.counter_depth < (hole.depth or self.depth):
                    raise ValueError(f"特征 {index} 的沉孔深度须大于零且小于直孔深度。")
            if any(_touches(self._clearance(*p), self.edge + hole.radius) for p in hole.endpoints()):
                raise ValueError(f"特征 {index} 触及或超出顶面边界，请检查位置、尺寸和倒角。")
            for previous in range(index - 1):
                if hole.overlaps(self.holes[previous]):
                    raise ValueError(f"特征 {index} 与特征 {previous + 1} 重叠或相切。")

        from sketch_relations import validate
        validate(self)
        if not isinstance(self.configurations,list) or len(self.configurations)>63:
            raise ValueError("每个零件最多保存 64 种尺寸配置。")
        names=set()
        for row in [self.configuration(),*self.configurations]:
            if not isinstance(row,dict) or row.keys()!=self.configuration().keys():
                raise ValueError("请检查尺寸配置的名称和字段。")
            name=row["name"]
            if (not isinstance(name,str) or not name.strip() or name!=name.strip()
                    or not name.isprintable() or len(name)>48 or name.casefold() in names):
                raise ValueError("配置名请用不重复的 1 至 48 个可见字符。")
            names.add(name.casefold())
            _numbers(*(v for k,v in row.items() if k!="name"))
        for row in self.configurations:
            try:
                # Share the sketch, re-solve driven dimensions against every size.
                replace(self.select_config(row["name"]),configurations=[]).validate()
            except ValueError as e:
                raise ValueError(f"尺寸配置「{row['name']}」无法重建。{e}") from e

    def script(self) -> str:
        self.validate()
        lines = ['units("mm")']
        if self.profile == "rectangle":
            lines.append(f"part = box({self.width}, {self.height}, {self.depth}, z0=0)")
            if self.corner:
                lines.append(f"  | bevel(vertical, {self.corner}, segs=8)")
            if self.edge:
                lines.append(f"  | bevel(top_rim, {self.edge})")
        elif self.edge:
            # 旋转剖面可保证大倒角也保持指定的斜面宽度和高度。
            radius = self.width / 2
            lines.append(
                f"part = revolve([(0,0), ({radius},0), ({radius},{self.depth-self.edge}), "
                f"({radius-self.edge},{self.depth}), (0,{self.depth})], segs=128)"
            )
        else:
            lines.append(f"part = cyl({self.width / 2}, {self.depth}, segs=128, z0=0)")

        groups = {}
        for hole in self.holes:
            groups.setdefault(hole.cutter(self.depth), []).append(f"({hole.x}, {hole.y}, {self.depth})")
        for cutter, points in groups.items():
            lines.append(f"  | cut({cutter}, at=[{', '.join(points)}])")
        lines.append('  | mat("steel", color=(0.55, 0.68, 0.82), metallic=0.2, roughness=0.4)')
        return "\n".join(lines) + "\n"

    def dumps(self) -> str:
        self.validate()
        data=asdict(self)
        if not self.constraints:
            del data["constraints"]
        if not self.configurations and self.active=="默认":
            del data["configurations"],data["active"]
        return json.dumps(data, indent=2, allow_nan=False) + "\n"

    @classmethod
    def loads(cls, text: str) -> "Part":
        try:
            data = json.loads(text)
            if isinstance(data,dict):
                data.setdefault("constraints",[])
                data.setdefault("active","默认")
                data.setdefault("configurations",[])
            if not isinstance(data, dict) or set(data) != {f.name for f in fields(cls)}:
                raise ValueError
            if not isinstance(data["holes"], list):
                raise ValueError
            data["holes"] = [Hole(**row) for row in data["holes"]]
            part = cls(**data)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("零件文件格式错误，无法读取草图或孔特征。") from exc
        part.validate()
        return part


def demo() -> Part:
    return Part(holes=[Hole(x, y, 10) for y in (-20, 20) for x in (-40, 40)])


def linked_demo() -> Part:
    """联动示例由本机草图生成，无需外部文件。"""
    from sketch_relations import bind
    p=demo()
    for kind,ids in (("left",[0]),("bottom",[0]),("mirror_x",[0,1]),("mirror_y",[0,2]),
                     ("mirror_x",[2,3]),("diameter",[0,1,2,3])):
        p=bind(p,kind,ids)
    return p.changed(configurations=[dict(p.configuration(),name="长板",width=160),
                                     dict(p.configuration(),name="短板",width=100,depth=6)])
