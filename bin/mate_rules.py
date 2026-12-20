"""面配合的数据边界与原件保护。面编号总是指向工程内未变换的 STEP。"""

import copy

LIMIT = 6
MAX_FACES = 8000
TYPES = {"plane": "平面贴合", "axis": "同轴", "center": "中心对齐", "parallel": "平行"}
LABELS = {v: k for k, v in TYPES.items()}
FIELDS = {"type", "index", "own", "other", "distance", "flip"}


def scalar(value):
    return type(value) in (int, float) and -1e6 <= value <= 1e6


def checked(part, order):
    if "mates" not in part:
        return
    rules = part["mates"]
    if (not isinstance(rules, list) or not 1 <= len(rules) <= LIMIT or not scalar(part["spin"])
            or part["align"] != [None, None, None]):
        raise ValueError("每件可设 1 至 6 项面配合。请先解除该件原有的外形对齐。")
    seen = set()
    for rule in rules:
        if (not isinstance(rule, dict) or set(rule) != FIELDS
                or not isinstance(rule["type"], str) or rule["type"] not in TYPES
                or type(rule["index"]) is not int or not 1 <= rule["index"] <= order
                or type(rule["flip"]) is not bool or not scalar(rule["distance"])
                or any(type(rule[k]) is not int or not 1 <= rule[k] <= MAX_FACES for k in ("own", "other"))):
            raise ValueError("配合面编号或参数无效，只能参照前面的零件。")
        if rule["type"] in ("axis", "parallel") and rule["distance"]:
            raise ValueError("同轴、平行不设距离。要控制轴向间距，请再加一项平面贴合。")
        identity = (rule["index"], rule["own"], rule["other"], rule["type"])
        if identity in seen:
            raise ValueError("已添加相同的配合，请调整原有条件。")
        seen.add(identity)


def protect_replacement(parts, changed):
    """A replacement may reuse the same face numbers on unrelated surfaces."""
    for n, part in enumerate(parts, 1):
        if part.get("mates") and (n in changed or any(rule["index"] in changed for rule in part["mates"])):
            raise ValueError(f"第 {n} 件仍有面配合。请在该件点“解除配合”后再替换，避免错配。")


def adjust(part, change):
    """Small AI/MCP update surface. Never accept a generated face or file path here."""
    fields = set(change)
    if fields == {"index", "spin"}:
        if not scalar(change["spin"]):
            raise ValueError("绕轴角需要在 ±1000000° 以内。")
        part["spin"] = change["spin"]
        return
    if fields != {"index", "mate", "distance"} or not scalar(change["distance"]):
        raise ValueError("已配合的零件只可调整配合距离或绕轴角。如需自由移动，请先解除配合。")
    n = change["mate"]
    if type(n) is not int or not 1 <= n <= len(part["mates"]):
        raise ValueError("配合编号不存在。")
    rule = part["mates"][n - 1]
    if rule["type"] not in ("plane", "center"):
        raise ValueError("只有平面贴合和中心对齐支持改间距。")
    rule["distance"] = change["distance"]


def check_report(parts, report):
    """Do not accept an old native tool silently ignoring geometric constraints."""
    if len(parts) != len(report["components"]):
        raise ValueError("装配回读数量不符，请重新检查。")
    for part, info in zip(parts, report["components"]):
        if "mates" not in part:
            continue
        constraints = info.get("constraints", {})
        errors = constraints.get("errors", [])
        if (len(errors) != len(part["mates"]) or any(not scalar(e) or not 0 <= e <= 1.e-5 for e in errors)
                or "matrix" not in info or "origin" not in info):
            raise ValueError("未核验全部面配合。请确认几何组件已更新，原装配未改动。")


def context(part):
    return {"spin": part["spin"], "mates": [
        {"mate": i, "index": m["index"], "type": m["type"], "distance": m["distance"]}
        for i, m in enumerate(part["mates"], 1)
    ]}


def assemble_requests(raw):
    """Normalize only documented defaults in direct local assemble requests."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= LIMIT:
        raise ValueError("每件可设 1 到 6 项面配合。")
    rules = []
    for value in raw:
        if not isinstance(value, dict):
            raise ValueError("请指定配合类型和面编号。")
        rules.append({"flip": False, "distance": 0, **copy.deepcopy(value)})
    return rules
