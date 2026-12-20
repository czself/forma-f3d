"""同一草图的尺寸配置，独立生成 STEP、DXF、PDF 和零件副本。"""
import csv
from dataclasses import replace
import json
from pathlib import Path
import re
import subprocess
import sys

from part import Part

FIELDS={"width":"板长 / 直径","height":"板宽","depth":"厚度","corner":"圆角","edge":"顶边倒角"}


def variants(part):
    return [part.configuration(),*part.configurations]


def update(part,row,*,add=False):
    data=dict(row)
    name=data.pop("name")
    others=variants(part) if add else part.configurations
    if part.profile=="circle":
        data.update(height=data["width"],corner=0)
    p=part.changed(**data,active=name,configurations=others)
    p.validate()
    return p


def remove(part):
    if not part.configurations:
        raise ValueError("需要保留一个尺寸配置。")
    candidate=part.select_config(part.configurations[0]["name"])
    return replace(candidate,configurations=candidate.configurations[1:])


def export(folder,part):
    from step_design import native
    from drawing import dxf_profile,pdf_sheet
    from mesh_scene import text_field
    part.validate()
    if not folder.is_dir() or folder.is_symlink() or any(folder.iterdir()):
        raise ValueError("请使用新的导出目录。")
    table=[["序号","配置","板长或直径 mm","板宽 mm","厚度 mm","圆角 mm","顶边倒角 mm","体积 mm³","文件名"]]
    for i,row in enumerate(variants(part),1):
        label=row["name"]
        p=replace(part.select_config(label),configurations=[],active="默认")
        stem=f"{i:02d}-"+re.sub(r'[/\\:*?"<>|]',"_",label)[:40]
        step=folder/(stem+".step")
        try:
            data=p.dumps()
            native("part",step,data)
            m=native("inspect",step)["metrics"]
            expect=[p.width,p.width if p.profile=="circle" else p.height,p.depth]
            if (not m["valid"] or m["bodies"]!=1 or any(abs(a-b)>.001 for a,b in zip(m["size"],expect))):
                raise ValueError("STEP 回读校验失败。")
            dxf_profile(p,folder/(stem+".dxf"))
            pdf_sheet(p,folder/(stem+".pdf"))
            (folder/(stem+".fpart")).write_text(data,encoding="utf-8")
            table.append([i,text_field(label),p.width,p.height if p.profile!="circle" else "",
                          p.depth,p.corner,p.edge,m["volume"],stem])
        except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
            raise ValueError(f"配置「{label}」未能生成。{exc}") from exc
    with (folder/"尺寸表.csv").open("x",encoding="utf-8-sig",newline="") as f:
        csv.writer(f).writerows(table)
    return {"count":len(table)-1,"files":len(list(folder.iterdir()))}


if __name__=="__main__":
    try:
        print(json.dumps(export(Path(sys.argv[1]),Part.loads(sys.stdin.read()))))
    except ImportError:
        sys.exit("缺少 STEP 或图纸组件，请检查安装。")
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,OverflowError) as exc:
        sys.exit(str(exc)[:190] or "生成配置失败。")
