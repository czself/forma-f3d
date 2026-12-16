"""工作台和 MCP 只打开本程序的本地设计记录。"""

from datetime import datetime
import json
from math import isfinite

FILES = frozenset({
    "model.forma", "model.glb", "forma.png", "blueprint.svg", "model.fpart", "model.step",
    "model.stl", "source.step", "operations.json", "f3d.png", "dimensions.pdf", "outline.dxf",
})
MODES = frozenset({"step", "part", "script", "text", "image", "edit"})


def number(value):
    return type(value) in (int, float) and abs(value) < 1e100 and isfinite(value)


def vector(value):
    return isinstance(value, list) and len(value) == 3 and all(number(n) for n in value)


def _geometry(item):
    return (isinstance(item, dict) and vector(item.get("size")) and number(item.get("volume"))
            and all(vector(item[k]) for k in ("min", "max", "center") if k in item))


def _validate(data):
    if not isinstance(data, dict) or data.get("application") != "forma-f3d" or data.get("version") != 1:
        raise ValueError("不支持此设计记录。")
    if data.get("mode") not in MODES:
        raise ValueError("不支持此建模方式。")
    for key in ("created", "parent"):
        if key in data and data[key] is not None:
            datetime.strptime(data[key], "%Y-%m-%dT%H:%M:%S.%fZ")
    names = data.get("outputs")
    if (not isinstance(names, list) or not set(names) <= FILES or len(set(names)) != len(names)
            or not {"model.forma", "model.glb"}.issubset(names)):
        raise ValueError("设计记录中的文件清单有误。")
    metrics, parts = data.get("metrics"), data.get("parts")
    if not (_geometry(metrics) and isinstance(parts, dict) and parts and all(map(_geometry, parts.values()))):
        raise ValueError("缺少有效的几何检查记录。")
    if (not isinstance(metrics.get("unit"), str) or type(metrics.get("bodies")) is not int or metrics["bodies"] < 1
            or not number(metrics.get("surfaceArea")) or not number(metrics.get("stepVolume", 0))
            or type(metrics.get("watertight")) is not bool):
        raise ValueError("模型检查记录格式错误。")
    for key in ("warnings", "findings", "cylinders"):
        if not isinstance(metrics.get(key, []), list):
            raise ValueError("模型检查结果格式错误。")
    if not all(isinstance(msg, str) for msg in metrics.get("warnings", [])):
        raise ValueError("模型提示格式错误。")
    for item in metrics.get("findings", []):
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("code", "part", "severity")):
            raise ValueError("部件提示格式错误。")
    for cyl in metrics.get("cylinders", []):
        if (not isinstance(cyl, dict) or not vector(cyl.get("center")) or not number(cyl.get("diameter"))
                or not number(cyl.get("height")) or not number(cyl.get("arc", 360))
                or not isinstance(cyl.get("kind"), str) or not isinstance(cyl.get("axis"), str)):
            raise ValueError("圆柱面数据格式错误。")


def read_record(folder):
    for name in FILES | {"design.json"}:
        if (folder / name).is_symlink():
            raise ValueError("请使用同一设计目录内的原始文件，不能使用符号链接。")
    path = folder / "design.json"
    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("设计记录缺失或过大。")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        _validate(data)
    except (TypeError, AttributeError, KeyError, RecursionError, OverflowError) as exc:
        raise ValueError("无法读取本版设计的几何和文件清单。") from exc
    required = {"model.forma", "model.glb"}
    if data["mode"] == "step":
        required.add("model.step")
    required.update({"model.fpart", "source.step", "operations.json"}.intersection(data["outputs"]))
    for name in sorted(required):
        if name not in data["outputs"] or not (folder / name).is_file():
            raise ValueError(f"设计目录缺少 {name}。")
    return data
