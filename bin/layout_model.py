"""本地装配工程。只引用工程内编号零件，原始文件不参与后续写操作。"""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from convert_model import publish
import mate_rules

MB = 1024 * 1024
MAX_INPUT = 100 * MB
MAX_TOTAL = 240 * MB
MAX_ITEMS = 128
SIDES = ("min", "center", "max")
KEYS = {"asset", "name", "rotation", "offset", "align"}
TOOL = Path(__file__).resolve().with_name("step-tool")


def empty_pose(asset, name):
    return {"asset": asset, "name": name, "rotation": [0, 0, 0], "offset": [0, 0, 0],
            "align": [None, None, None]}


def asset_path(folder, number):
    if type(number) is not int or not 1 <= number <= MAX_ITEMS:
        raise ValueError("无法识别零件编号。")
    return Path(folder) / f"source-{number}.step"


def triple(values):
    return isinstance(values, list) and len(values) == 3


def checked(parts):
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_ITEMS:
        raise ValueError("一个装配需要 1 至 128 个实例。")
    for order, part in enumerate(parts):
        if not isinstance(part, dict) or set(part) not in (KEYS, KEYS | {"mates", "spin"}):
            raise ValueError("装配位置记录不完整。")
        asset_path(".", part["asset"])
        mate_rules.checked(part, order)
        name = part["name"]
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or
                any(not c.isprintable() or c in "/\\" for c in name) or name in (".", "..")):
            raise ValueError("请输入 1 至 80 个字的零件名，不含路径。")
        for key in ("rotation", "offset"):
            if not triple(part[key]) or any(type(v) not in (float, int) or not -1e6 <= v <= 1e6
                                            or not math.isfinite(v) for v in part[key]):
                raise ValueError("请输入有效角度和位移，范围为 ±1000000。")
        if not triple(part["align"]):
            raise ValueError("每个零件需要三个方向的定位条件。")
        for rule in part["align"]:
            if rule is None:
                continue
            if (not isinstance(rule, dict) or set(rule) != {"index", "own", "other"}
                    or rule["own"] not in SIDES or rule["other"] not in SIDES
                    or type(rule["index"]) is not int or not 1 <= rule["index"] <= order):
                raise ValueError("只能用列表中排在前面的零件作为定位参照。")
    return parts


def remove(parts, which):
    result = copy.deepcopy(parts)
    if not 0 <= which < len(parts):
        raise ValueError("请先选一个零件。")
    result.pop(which)
    for part in result:
        for rule in part["align"] + part.get("mates", []):
            if rule and rule["index"] == which + 1:
                kind = "面配合" if "mates" in part else "对齐"
                raise ValueError(f"“{part['name']}”仍在参照它，请先解除对应的{kind}。")
            if rule and rule["index"] > which + 1:
                rule["index"] -= 1
    return result


def attach(parts, selected, reference, axis):
    """当前件沿选定正轴紧靠参照件，其余两轴居中。不改变旋转。"""
    proposed = copy.deepcopy(parts)
    if not 0 <= reference < selected < len(parts) or axis not in (0, 1, 2):
        raise ValueError("请选第二个或后面的零件。")
    part = proposed[selected]
    if "mates" in part:
        raise ValueError("请先解除该件的面配合，再使用外形对齐。")
    part["align"] = [{"index": reference + 1, "own": "min" if n == axis else "center",
                      "other": "max" if n == axis else "center"} for n in range(3)]
    part["offset"] = [0, 0, 0]
    return checked(proposed)


def ai_context(parts, metrics):
    # The assistant does not need filenames, full geometry, paths or user-defined labels.
    return [{"index": i, "size": b["size"], "min": b["min"], "max": b["max"],
             "offset": p["offset"], "rotation": p["rotation"], "align": p["align"],
             **(mate_rules.context(p) if "mates" in p else {})}
            for i, (p, b) in enumerate(zip(checked(parts), metrics["components"], strict=True), 1)]


def apply_plan(parts, plan):
    if not isinstance(plan, dict) or set(plan) != {"updates"}:
        raise ValueError("AI 应只返回定位修改。")
    updates = plan["updates"]
    if not isinstance(updates, list) or not 1 <= len(updates) <= len(parts):
        raise ValueError("没有可用的定位修改。请用编号说明移动哪个零件。")
    result = copy.deepcopy(parts)
    used = set()
    for change in updates:
        if (not isinstance(change, dict) or type(change.get("index")) is not int
                or not 1 <= change["index"] <= len(parts) or change["index"] in used
                or len(change) < 2):
            raise ValueError("AI 修改了不允许的字段，或零件编号重复。")
        used.add(change["index"])
        target = result[change["index"] - 1]
        if "mates" in target:
            mate_rules.adjust(target, change)
        elif set(change) - {"index", "offset", "rotation", "align"}:
            raise ValueError("该件没有面配合，或要求修改的字段不受支持。")
        else:
            target.update({k: copy.deepcopy(v) for k, v in change.items() if k != "index"})
    return checked(result)


def read_plan(text):
    if len(text) > MB:
        raise ValueError("AI 回复过长。")
    text = text.strip()
    match = re.fullmatch(r"\x60{3}(?:json)?\s*([\s\S]+)\x60{3}", text, re.IGNORECASE)
    return json.loads(match.group(1) if match else text)


def copy_source(folder, source, number):
    source = Path(source)
    if (source.suffix.lower() not in (".stp", ".step") or source.is_symlink()
            or not source.is_file() or not 20 <= source.stat().st_size <= MAX_INPUT):
        raise ValueError("只接受不超过 100 MB 的本地 STEP 或 STP 实体文件。")
    target = asset_path(folder, number)
    used = sum(p.stat().st_size for p in Path(folder).glob("source-*.step"))
    if used + source.stat().st_size > MAX_TOTAL:
        raise ValueError("当前会话的原件合计已超过 240 MB。可保存后重新打开。")
    with source.open("rb") as inp, target.open("xb") as out:
        try:
            copy_checked(inp, out, source.stat().st_size)
        except Exception:
            target.unlink(missing_ok=True)
            raise
    return target


def copy_checked(inp, out, size):
    digest = hashlib.sha256()
    count = 0
    header = b""
    while data := inp.read(MB):
        if not count:
            header = data[:4096]
        count += len(data)
        if count > min(size, MAX_INPUT):
            raise ValueError("原件大小发生变化。")
        out.write(data)
        digest.update(data)
    if count != size or b"ISO-10303-21;" not in header:
        raise ValueError("工程包含不完整的 STEP 文件。")
    return digest.hexdigest()


def output_ok(target, extensions):
    target = Path(target)
    if target.suffix.lower() not in extensions:
        raise ValueError(f"文件名需以 {extensions[0]} 结尾。")
    if os.path.lexists(target):
        raise ValueError("文件已存在，请换个名字。")
    return target


def ensure_space(folder, size):
    import shutil
    if shutil.disk_usage(folder).free < size + 1024 * 1024:
        raise ValueError("目标磁盘可用空间不足，请选择其他位置。")


def pack(folder, parts, target):
    target = output_ok(target, (".ffasm",))
    sources = sorted({asset_path(folder, p["asset"]) for p in checked(parts)})
    if any(s.is_symlink() or not s.is_file() or not 20 <= s.stat().st_size <= MAX_INPUT for s in sources):
        raise ValueError("找不到完整原件。")
    size = sum(s.stat().st_size for s in sources)
    if size > MAX_TOTAL:
        raise ValueError("原件总大小超过上限。")
    hashes = {}
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "assembly.ffasm"
        with zipfile.ZipFile(staged, "x", zipfile.ZIP_DEFLATED, compresslevel=3) as dest:
            for source in sources:
                with source.open("rb") as inp, dest.open(source.name, "w") as out:
                    hashes[source.name] = copy_checked(inp, out, source.stat().st_size)
            dest.writestr("layout.json", json.dumps(
                {"version": 2 if any("mates" in p for p in parts) else 1, "parts": parts, "sha256": hashes}, ensure_ascii=False, allow_nan=False))
        publish(staged, target)
    return target


def export(model, target):
    target = output_ok(target, (".step", ".stp"))
    ensure_space(target.parent, model.stat().st_size)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "assembly.step"
        with model.open("rb") as inp, staged.open("xb") as out:
            import shutil
            shutil.copyfileobj(inp, out)
        publish(staged, target)
    return target


def unpack(file, folder):
    """Read only the exact versioned entries into a new private directory."""
    source = Path(file)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > MAX_TOTAL + 2 * MB:
        raise ValueError("装配工程不存在或太大。")
    created = []
    try:
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
            if (not 2 <= len(names) <= MAX_ITEMS + 1 or len(set(names)) != len(names)
                    or "layout.json" not in names or archive.getinfo("layout.json").file_size > MB):
                raise ValueError("装配工程目录异常。")
            entries = archive.infolist()
            if (sum(i.file_size for i in entries) > MAX_TOTAL + MB or
                    any(i.flag_bits & 1 or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG)
                        or not 1 <= i.file_size <= MAX_INPUT for i in entries)):
                raise ValueError("装配工程内的文件无效。")
            data = json.loads(archive.read("layout.json"))
            if (not isinstance(data, dict) or set(data) != {"version", "sha256", "parts"}
                    or type(data["version"]) is not int or data["version"] not in (1, 2) or
                    not isinstance(data["sha256"], dict)):
                raise ValueError("不支持这个装配版本。")
            parts = checked(data["parts"])
            if data["version"] == 1 and any("mates" in p for p in parts):
                raise ValueError("旧版装配不能包含面配合，请重新导出工程。")
            targets = {asset_path(folder, part["asset"]) for part in parts}
            expected = {p.name for p in targets}
            if set(names) != expected | {"layout.json"} or set(data["sha256"]) != expected:
                raise ValueError("装配文件和零件清单不符。")
            if sum(archive.getinfo(n).file_size for n in expected) > MAX_TOTAL:
                raise ValueError("装配体积超过上限。")
            for target in targets:
                info = archive.getinfo(target.name)
                with archive.open(info) as inp, target.open("xb") as out:
                    created.append(target)
                    if copy_checked(inp, out, info.file_size) != data["sha256"][target.name]:
                        raise ValueError("校验不通过，零件可能已损坏。")
            return parts
    except Exception as exc:
        for target in created:
            target.unlink(missing_ok=True)
        if isinstance(exc, (ValueError, OSError)):
            raise
        raise ValueError("装配文件已损坏或版本不兼容。") from exc
