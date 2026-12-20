"""只在本机按装配保存时的引用、配置和包围盒补齐缺失的显示数据。"""

from pathlib import Path
import struct
import subprocess
import tempfile
import time

import numpy as np

MB = 1024 * 1024


def matches(arrays, box):
    if not box:
        return False
    points = arrays[0]
    if not len(points):
        return False
    corner = np.concatenate((points.min(axis=0), points.max(axis=0)))
    # Tessellations can be a little inside a cylinder, unlike exact face bounds.
    tolerance = np.clip(.003 * np.subtract(box[3:], box[:3]), .04, .45)
    return np.all(np.abs(corner - box) <= np.tile(tolerance, 2))


def read_tessellation(filename):
    """Read the bounded private STEP pick format. Positions and normals are per vertex."""
    if filename.stat().st_size > 64 * MB:
        raise ValueError("零件预览过大。")
    points, normals, faces = [], [], []
    offset = 0
    with filename.open("rb") as src:
        magic, count = struct.unpack("<4sI", src.read(8))
        if magic != b"FFP1" or not 1 <= count <= 2000:
            raise ValueError("零件预览格式无效。")
        for _ in range(count):
            nv, nt = struct.unpack("<II", src.read(8))
            if not (3 <= nv <= 2_800_000 and 1 <= nt <= 5_600_000):
                raise ValueError("零件三角网格过大。")
            points.append(np.fromfile(src, dtype="<f4", count=3*nv).reshape(nv, 3))
            normals.append(np.fromfile(src, dtype="<f4", count=3*nv).reshape(nv, 3))
            ids = np.fromfile(src, dtype="<u4", count=3*nt).reshape(nt, 3)
            if ids.max() >= nv:
                raise ValueError("零件三角网格索引无效。")
            faces.append(ids + np.uint32(offset))
            offset += nv
        if src.read(1):
            raise ValueError("零件三角网格长度不符。")
    return tuple(np.concatenate(items) for items in (points, normals, faces))


def from_solid(part,deadline):
    """Run the validated converter in a private folder, never write next to a source."""
    from sw_import import STEP, read_sw, remaining
    with tempfile.TemporaryDirectory(prefix="forma-sw-part-") as temp:
        folder = Path(temp)
        result = read_sw(part, folder, "solid",deadline=deadline)
        if not result["complete"]:
            return None
        dest = folder/"part.dat"
        p = subprocess.run([STEP, "pick-mesh", folder/"model.step", dest],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=remaining(deadline,15))
        if not p.returncode:
            return read_tessellation(dest)
    return None


class Recovery:
    def __init__(self, kit, files, display, placements, tree,fast=False):
        self.kit, self.files = kit, files
        self.display, self.placements, self.tree = display, placements, tree
        self.subfile = self.child = self.nested = None
        self.budget = 400 * MB
        self.tries, self.solids = 0, 0
        self.fast=fast
        self.deferred=False
        self.deadline = time.monotonic() + (5 if fast else 50)

    def allow(self, path):
        if path is None or self.tries >= 512:
            return False
        if time.monotonic() > self.deadline:
            self.deferred=self.fast
            return False
        if path.is_symlink() or not path.is_file():
            return False
        size = path.stat().st_size
        if size > self.budget:
            return False
        self.budget -= size
        self.tries += 1
        return True

    def lookup(self, path, spec, detail, known=None):
        _, name, parents, configuration = spec
        box = detail["box"]
        if detail["virtual"] or not box:
            return None
        # Never use an occurrence of the same name in an unrelated configuration.
        for index in reversed(range(len(parents))):
            f = self.files.get(parents[index])
            if not f or f.suffix.lower() != ".sldasm":
                continue
            try:
                if self.subfile != f:
                    if not self.allow(f):
                        continue
                    self.subfile, self.nested = f, None
                    self.child = self.placements(self.tree(self.kit, f))[0]
                    self.nested = self.display(self.kit.decode_display_mesh_file(f))
                local = path[index+1:]
                nested = self.nested
                if nested is None or local not in self.child:
                    continue
                _, other, _, config = self.child[local]
                if (other, config.casefold()) != (name, configuration.casefold()):
                    continue
                k = nested.owners.get(local)
                if k not in nested.ranges or k is None or not nested.complete(k):
                    continue
                if known is not None and nested.instances[k].declared_face_count != known.declared_face_count:
                    continue
                arrays = nested.arrays(k)
                if matches(arrays, box):
                    return arrays, "subassembly"
            except (ValueError, KeyError, IndexError, OSError, RuntimeError, TypeError):
                continue
        f = self.files.get(name)
        if not f or f.suffix.lower() != ".sldprt":
            return None
        try:
            if not self.allow(f):
                return None
            document = self.kit.parse_file(f).document
            configs = document.configurations if document else ()
            if len(configs) != 1:
                return None
            selected = configs[0].name
            if configuration and (not selected or selected.value.casefold() != configuration.casefold()):
                return None
            try:
                result = self.kit.decode_display_mesh_file(f)
                if result.mesh and str(result.status) == "decoded" and not result.mesh.instances:
                    arrays = self.display(result).arrays(None)
                    # A mismatch is evidence that the on-disk part has changed.
                    return (arrays, "part") if matches(arrays, box) else None
            except (ValueError, RuntimeError, KeyError, IndexError):
                pass
            if self.solids < 6 and f.stat().st_size < 5*MB:
                self.solids += 1
                try:
                    arrays = from_solid(f,self.deadline)
                except subprocess.TimeoutExpired:
                    self.deferred=self.fast
                    return None
                if arrays is not None and matches(arrays, box):
                    return arrays, "solid"
        except (ValueError, KeyError, IndexError, OSError, RuntimeError, TypeError, ImportError,
                AttributeError, struct.error, subprocess.TimeoutExpired):
            pass
        return None
