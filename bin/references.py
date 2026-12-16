"""按用户选择顺序管理照片与工程图页。用户点生成后才准备发送副本。"""

from dataclasses import dataclass
import json
from pathlib import Path
import sys
import time

from PIL import Image, ImageOps

LIMIT = 6
DRAWINGS = {".pdf", ".dxf", ".svg"}
PICTURES = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tiff", ".tif", ".gif", ".tga"}
MAX_PIXELS = 45_000_000


@dataclass(frozen=True)
class Reference:
    image: Path
    source: Path
    page: int = 0
    total: int = 0

    @property
    def label(self):
        return self.source.name + (f" 第 {self.page} 页" if self.page else "")

    @property
    def key(self):
        return self.source,self.page


class References:
    def __init__(self):
        self.clear()

    def clear(self):
        self.items = []
        self.position = 0

    @property
    def active(self):
        return self.items[self.position] if self.items else None

    @property
    def images(self):
        return tuple(item.image for item in self.items)

    def update(self, additions, *, append=False, reset=False):
        if not additions:
            raise ValueError("未找到可用的参考图。")
        entries = [] if reset else list(self.items)
        start = len(entries) if append or not entries else self.position
        if start < len(entries):
            entries.pop(start)
        entries[start:start] = additions
        if len(entries)>LIMIT:
            raise ValueError(f"最多可用 {LIMIT} 张参考图，请先移除不需要的图片。")
        if len({e.key for e in entries}) != len(entries):
            raise ValueError("这张图片或图纸页已经在列表中。")
        self.items, self.position = entries, start

    def remove(self):
        if self.items:
            self.items.pop(self.position)
            self.position = max(0,min(self.position,len(self.items)-1))

    def reorder(self, delta):
        i=self.position
        j=i+delta
        if 0<=j<len(self.items):
            self.items[i],self.items[j] = self.items[j],self.items[i]
            self.position = j

    def instructions(self, prompt, rendered, sw_files):
        notes = []
        for number,r in enumerate(self.items,1):
            note = ""
            if r.page:
                note = f"工程图第 {r.page} 页，按标注尺寸和坐标建模，核对孔槽截面和深度，忽略图框和标注线。"
            elif r.image==rendered:
                note = "四个视角显示同一物体，依次为轴测、正视、俯视、右视，缩放比例可能不同。"
            elif r.image in sw_files:
                note = "SolidWorks 内嵌图片，未知尺寸只能估计。"
            if note:
                notes.append(f"参考图 {number} 为"+note)
        if notes:
            notes.append("不同视图中的同一个零件只建一次，用户明确给出的要求优先。")
        return "\n".join([*notes, prompt]).strip()

    @staticmethod
    def prepare(paths, work):
        """部分相机文件含定位信息。重编码后只保留朝向修正后的像素。"""
        for number,path in enumerate(paths,1):
            target = work/f"input-{number}.png"
            with Image.open(path) as source:
                if source.width*source.height > MAX_PIXELS:
                    raise ValueError(f"参考图 {number} 像素过多，请先缩小。")
                source.draft("RGB",(2048,2048))
                photo = ImageOps.exif_transpose(source)
                photo.thumbnail((2048,2048))
                photo = photo.convert("RGBA")
                photo.info.clear()
                photo.save(target)
            yield target


def prepare_batch(batch, directory):
    """在独立进程中预览一次拖入的图片和图纸首页。"""
    if not isinstance(batch,list) or not 1<=len(batch)<=LIMIT:
        raise ValueError("一次最多可选择 6 张图片或图纸。")
    results = []
    for item in batch:
        path = Path(item).resolve()
        ext = path.suffix.lower()
        if ext in DRAWINGS:
            from drawing import preview
            picture = directory/f"图纸-{time.monotonic_ns()}-1.png"
            info = preview(path,picture,1)
            results.append([str(picture),str(path),1,info["pages"]])
        elif ext in PICTURES:
            with Image.open(path) as image:
                if image.width*image.height > MAX_PIXELS:
                    raise ValueError("图片过大，请缩小后再添加。")
                image.verify()
            results.append([str(path),str(path),0,0])
        else:
            raise ValueError("多选请使用图片、PDF、SVG 或 DXF。")
    return results


if __name__=="__main__":
    try:
        print(json.dumps(prepare_batch(json.loads(Path(sys.argv[1]).read_text()),Path(sys.argv[2]))))
    except ValueError as exc:
        sys.exit(str(exc))
    except (OSError, Image.DecompressionBombError, RuntimeError, ImportError):
        sys.exit("无法读取参考图片或图纸，请检查文件和图纸组件。")
