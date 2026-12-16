"""在本机渲染同一三维文件的四个角度，便于用作 AI 参考。"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image


def render(path, output):
    if not path.is_file():
        raise ValueError("找不到原模型。")
    # glTF uses Y up. Most CAD and STL files in this workflow use Z up.
    y_up = path.suffix.lower() in (".glb", ".gltf")
    directions = (["-0.55,-0.82,-1", "0,0,-1", "0,-1,0", "-1,0,0"] if y_up else
                  ["-0.55,1,-0.82", "0,1,0", "0,0,-1", "-1,0,0"])
    width, height = 700, 560
    canvas = Image.new("RGB", (width*2+4, height*2+4), "white")
    env = os.environ.copy()
    env.pop("OPENAI_API_KEY", None)
    env.pop("FORMA_AI_COMMAND", None)
    env.setdefault("LP_NUM_THREADS", "4")
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        if path.suffix.lower()==".3mf":
            target=Path(work)/"preview.stl"
            job=subprocess.run(["/usr/bin/python3",Path(__file__).with_name("three_mf.py"),path,target],
                               env=env,capture_output=True,timeout=55)
            if job.returncode:
                raise ValueError("无法展开 3MF。")
            path=target
        for i, direction in enumerate(directions):
            target = Path(work) / "view.png"
            print(f"正在准备模型参考图    {i+1} / 4", file=sys.stderr, flush=True)
            up = ("0,0,-1" if y_up else "0,1,0") if i == 2 else ("0,1,0" if y_up else "0,0,1")
            command = ["f3d-clip", "--rendering-backend=egl", f"--resolution={width},{height}",
                       "--camera-direction="+direction, "--camera-view-up="+up, "--camera-orthographic=true",
                       "--camera-zoom-factor=0.9", "--background-color=#e7edf5", "--filename=false",
                       "--grid=false", "--axis=false", "--ambient-occlusion", "--light-intensity=1.3",
                       "--output="+str(target), str(path)]
            target.unlink(missing_ok=True)
            job = subprocess.run(command, env=env, timeout=40, capture_output=True)
            if job.returncode or not target.is_file():
                raise ValueError("生成模型参考图失败，请确认 F3D 可以正常显示原件。")
            with Image.open(target) as view:
                canvas.paste(view, ((i%2)*(width+4), (i//2)*(height+4)))
    canvas.save(output, format="PNG")


if __name__ == "__main__":
    try:
        render(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        sys.exit("生成多角度参考图失败，请重新打开模型后重试。")
