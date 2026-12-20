"""AI 和命令行共用零件设计器的尺寸校验与 Forma 脚本生成。"""

import json
import math
import sys

from part import Hole, Part


def expand_pattern(row):
    if not isinstance(row, dict):
        raise ValueError("孔特征必须包含 x、y 和 diameter。")
    feature = row.copy()
    pattern = feature.pop("pattern", None)
    if pattern is None:
        return [feature]
    if not isinstance(pattern, dict):
        raise ValueError("阵列格式错误。")
    count = pattern.get("count")
    kind = pattern.get("type")
    if type(count) is not int or not 2 <= count <= 128:
        raise ValueError("阵列总数须为 2 到 128 的整数，包含起始孔。")
    if kind == "circular" and set(pattern) == {"type", "count"}:
        dx = dy = 0
    elif kind == "linear" and set(pattern) == {"type", "count", "dx", "dy"}:
        dx, dy = pattern["dx"], pattern["dy"]
    else:
        raise ValueError("请使用圆周阵列或指定 dx 和 dy 的直线阵列。")
    hole = Hole(**feature)
    if any(type(n) not in (int, float) for n in (hole.x, hole.y, dx, dy)):
        raise ValueError("阵列坐标和间距必须为数字。")
    items = [feature]
    for i in range(1, count):
        row = feature.copy()
        if kind == "circular":
            a = i * math.tau / count
            row["x"] = round(hole.x * math.cos(a) - hole.y * math.sin(a), 8)
            row["y"] = round(hole.x * math.sin(a) + hole.y * math.cos(a), 8)
            if feature.get("length"):
                row["angle"] = (hole.angle + 360 * i / count) % 360
        else:
            row["x"] = hole.x + i * dx
            row["y"] = hole.y + i * dy
        items.append(row)
    return items


def normalize(data,previous=None):
    if not isinstance(data, dict) or not isinstance(data.get("holes", []), list):
        raise ValueError("需要完整的矩形板或圆盘参数。")
    if data.get("profile") == "circle" and "width" in data:
        data.setdefault("height", data["width"])
    data.setdefault("corner", 0)
    data.setdefault("edge", 0)
    holes = []
    for row in data.get("holes", []):
        holes.extend(expand_pattern(row))
        if len(holes) > 256:
            raise ValueError("一次生成最多支持 256 个孔或槽。")
    data["holes"] = holes
    if previous is not None:
        for k in ("active","configurations"):
            if k in data and data[k]!=getattr(previous,k):
                raise ValueError("AI 只能改当前配置的尺寸，请在“尺寸配置”里调整其他配置。")
            data[k]=getattr(previous,k)
    if previous is not None and previous.constraints:
        if len(holes)<len(previous.holes) or data.get("constraints",previous.constraints)!=previous.constraints:
            raise ValueError("模型更改了已约束的孔或关系，请在草图约束中先解除对应关系。")
        data.pop("constraints",None)
        if not {"width","height","depth","profile"}<=set(data):
            raise ValueError("请保留板件轮廓和基本尺寸。")
        try:
            data["holes"]=[Hole(**row) for row in holes]
            part=previous.changed(**data)
        except (TypeError,KeyError,OverflowError) as exc:
            raise ValueError("约束孔槽的数据格式无效。") from exc
        part.validate()
        return part
    return Part.loads(json.dumps(data))


if __name__ == "__main__":
    try:
        data=json.load(sys.stdin)
        if sys.argv[1:]==["--edit"]:
            previous=Part.loads(json.dumps(data["previous"]))
            part=normalize(data["edit"],previous)
        else:
            part=normalize(data)
        print(json.dumps({"script": part.script(), "part": json.loads(part.dumps())}, allow_nan=False))
    except (TypeError, KeyError, RecursionError, OverflowError, json.JSONDecodeError):
        sys.exit("零件参数格式有误，请检查各字段和数值。")
    except ValueError as error:
        sys.exit(str(error))
