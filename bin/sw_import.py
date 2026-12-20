#!/usr/bin/env python3
"""本地调用独立的 sld2step 命令。只让可核验的完整实体参与后续建模。"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

READER = Path.home()/".local/share/forma-f3d/sld2step/54635259f05d89c889979410c15879ea721b646d"
PYTHON = READER/"venv/bin/python"
STEP = Path(__file__).with_name("step-tool")
SW_MODEL = {".sldprt", ".sldasm"}
SW_DRAWING = ".slddrw"
MAX_FILE = 150*1024*1024


def package(root, folder):
    """只索引随装配提供的零件。避免第三方命令跟随链接或在带方括号的路径中误配。"""
    visited = count = 0
    seen = set()
    duplicated = False
    if root == Path.home() or root.parent == root:
        raise ValueError("请先把装配和引用的零件放进单独的文件夹。")
    folder.mkdir()
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(s for s in dirs if not s.startswith(".") and not (Path(d)/s).is_symlink())
        visited += 1 + len(names)
        if visited > 50000:
            raise ValueError("目录过大，请把装配和引用的零件放进单独的文件夹。")
        for name in sorted(names):
            p = Path(d)/name
            if name.startswith((".", "~$")) or p.suffix.lower() not in SW_MODEL:
                continue
            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE:
                continue
            count += 1
            if count > 3000:
                raise ValueError("装配目录超过 3000 个文件，请先整理本次使用的零件。")
            key = name.casefold()
            if key in seen:
                duplicated = True
                continue
            seen.add(key)
            (folder/name).symlink_to(p)
    return duplicated


def run(command, cwd, timeout=120):
    env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR") if key in os.environ}
    env.update(LC_ALL="C.UTF-8", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def reader_preview(src):
    """旧版本容器的预览沿用独立的本地读取器，两个格式都交给像素校验。"""
    if not PYTHON.is_file():
        return
    from sw_drawing_data import best_image
    program = """
import sys
from sldprt2xt.container import open_container
data = open_container(sys.argv[1], lambda n:n in ('PreviewPNG','Preview'))
for name in ('PreviewPNG','Preview'):
    picture = data.get(name)
    raw = picture.data if picture and picture.size <= 32 * 1024 * 1024 else b''
    sys.stdout.buffer.write(len(raw).to_bytes(4, 'little') + raw)
"""
    data = run([PYTHON, "-I", "-c", program, src], READER, 25).stdout
    streams = {}
    for name in ("PreviewPNG", "Preview"):
        n = int.from_bytes(data[:4], "little")
        if n > 32*1024*1024 or len(data) < 4+n:
            return
        streams[name] = data[4:4+n]
        data = data[4+n:]
    return best_image(streams, streams)


def thumbnail(src, out):
    from sw_drawing_data import best_image, stored_streams, write_png
    streams = stored_streams(src, drawing=False)
    image = best_image(streams, streams) or reader_preview(src)
    if image is None:
        return False
    write_png(out, image)
    return True


def remaining(deadline,limit):
    """A fast open shares one time allowance across conversion and validation."""
    if deadline is None:
        return limit
    left=deadline-time.monotonic()
    if left<=0:
        raise subprocess.TimeoutExpired("SolidWorks",limit)
    return min(left,limit)


def convert(src, target, work, deadline=None):
    if not PYTHON.is_file():
        raise ValueError("未安装本地转换组件，请运行 bin/install-sw-import.sh。")
    assembly = src.suffix.lower() == ".sldasm"
    args = [PYTHON, "-Es", READER/("sldasm2step.py" if assembly else "sld2step.py")]
    notices = []
    complete = True
    if assembly:
        folder = work/"parts"
        if package(src.parent, folder):
            notices.append("目录中有同名引用，无法保证装配引用一致。")
            complete = False
        args.extend(["--root", folder])
    else:
        args.append("--json")
    result = run([*args, src, "-o", work], work,timeout=remaining(deadline,120))
    data = result.stdout.decode("utf-8", "replace")
    output = work/(src.stem+".step")
    if result.returncode or not output.is_file() or not output.stat().st_size:
        raise ValueError("无法还原三维实体，请在 SolidWorks 中另存为 STEP。")
    if assembly:
        counts = re.search(r"(\d+) instances, (\d+) parts converted, (\d+) failed, (\d+) unresolved, (\d+) suppressed", data)
        if not counts:
            raise ValueError("未收到完整的装配转换记录。")
        instances, converted, failed, missing, suppressed = map(int, counts.groups())
        if not converted or not instances:
            raise ValueError("找不到实体，请把装配和引用的零件放在同一文件夹。")
        if missing or failed:
            notices.append(f"缺少 {missing} 个引用，{failed} 个零件转换失败。请补齐同目录的零件后重新打开。")
            complete = False
        if "config-mismatch:" in data:
            notices.append("装配与保存配置不一致。")
            complete = False
        if suppressed:
            notices.append(f"保存时已压缩 {suppressed} 个部件。")
    else:
        try:
            report = json.loads(data[data.index("\n{")+1:])
            if not report["bodies"] or not all(b["valid"] for b in report["bodies"]) or report.get("errors"):
                complete = False
                notices.append("部分几何未通过转换检查。")
            if report.get("warnings") or any(t.get("bad") for t in report.get("geom_checks",{}).values()):
                notices.append("存在近似重建的曲面，请复核尺寸。")
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ValueError("无法核对转换结果。") from e
    check = run([STEP, "inspect", output], work, timeout=remaining(deadline,65))
    if check.returncode:
        raise ValueError("转换结果未形成可检查的实体。")
    metrics = json.loads(check.stdout)["metrics"]
    if not metrics.get("valid"):
        notices.append("实体检查未通过。")
        complete = False
    if not assembly and sum(b["solids"] for b in report["bodies"]) != metrics["bodies"]:
        notices.append("转换前后的实体数量不同。")
        complete = False
    if not assembly:
        before = sum(b["volume_mm3"] for b in report["bodies"])
        if abs(metrics["volume"]-before) > max(.001, abs(before)*.001):
            notices.append("重建前后体积差异超过 0.1%。")
            complete = False
    if target.exists():
        raise ValueError("请使用新的转换目录。")
    output.rename(target)
    return {"type":"step", "complete":complete, "bodies":metrics["bodies"], "size":metrics["size"],
            "notices":notices, "assembly":assembly}


def read_sw(src, folder, mode="auto", *, deadline=None):
    src, folder = src.resolve(), folder.resolve()
    if not src.is_file() or src.stat().st_size > MAX_FILE or src.suffix.lower() not in SW_MODEL | {SW_DRAWING}:
        raise ValueError("请使用小于 150 MB 的 SolidWorks 零件、装配或工程图。")
    folder.mkdir(exist_ok=True, parents=True)
    if (folder/"preview.png").exists() or (folder/"model.step").exists():
        raise ValueError("请使用新的转换目录。")
    note = ""
    if src.suffix.lower() in SW_MODEL and mode != "preview":
        try:
            with tempfile.TemporaryDirectory(dir=folder) as work:
                return convert(src, folder/"model.step", Path(work),deadline)
        except (ValueError, OSError, subprocess.TimeoutExpired) as e:
            if mode in ("solid","open"):
                raise
            note = str(e) if isinstance(e, ValueError) else "三维转换未能完成。"
    if mode != "solid" and src.suffix.lower() == SW_DRAWING:
        from sw_drawing_data import prepare_drawing
        result = prepare_drawing(src, folder, lambda: reader_preview(src))
        if result:
            return result
    elif mode != "solid" and thumbnail(src,folder/"preview.png"):
        return {"type":"picture", "notices":[note] if note else [],"complete":False}
    raise ValueError(note or "文件没有可读的内嵌预览。请将图纸另存为 PDF，三维模型另存为 STEP。")


if __name__=="__main__":
    try:
        src, folder, mode = sys.argv[1:]
        if mode not in ("preview","solid","auto","open"):
            raise ValueError("导入方式有误。")
        info = read_sw(Path(src), Path(folder), mode,deadline=time.monotonic()+4 if mode=="open" else None)
        if mode=="solid" and not info["complete"]:
            raise ValueError(" ".join(info["notices"])+" 已停止建模。")
        print(json.dumps(info, ensure_ascii=False))
    except ValueError as exc:
        sys.exit(str(exc))
    except subprocess.TimeoutExpired:
        sys.exit("转换超时，请用较小的文件试试。")
    except (OSError,KeyError,TypeError,IndexError):
        sys.exit("无法完成本地导入。请将图纸另存为 PDF，或将三维模型另存为 STEP。")
