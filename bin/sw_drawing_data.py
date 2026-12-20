"""在本地工作进程中只读提取 SolidWorks 保存的图页、文字和表。"""

from io import BytesIO
from math import isfinite
from pathlib import Path, PureWindowsPath
import re
import struct
import sys
from xml.etree import ElementTree
import zlib

from PIL import Image, ImageChops

MB = 1024 * 1024
MAX_SOURCE = 150 * MB
MAX_PAGES = 128
MAX_TOTAL = 96 * MB
LIMITS = {"Preview": 32 * MB, "PreviewPNG": 32 * MB, "SheetPreviews/SheetNames": 96 * 1024,
          "swXmlContents/KeyWords": 4 * MB, "swXmlContents/Tables": 8 * MB,
          "Contents/DisplayLists": 24 * MB}
PAGE = re.compile(r"Images/Sheet_(0|[1-9][0-9]{0,2})\Z")
SAVED_MESH = Path.home() / ".local/share/forma-f3d/saved-mesh/0.3.3"
PNG = b"\x89PNG\r\n\x1a\n"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
NIBBLES = bytes((v >> 4) | ((v & 15) << 4) for v in range(256))


def limit(name, drawing):
    if not drawing and name not in ("Preview", "PreviewPNG"):
        return 0
    match = PAGE.fullmatch(name)
    if match and int(match[1]) < MAX_PAGES:
        return 32 * MB
    return LIMITS.get(name, 0)


def modern(data, drawing):
    """只接受有文件名、数据长度和 CRC 的本地 DEFLATE 记录。目录占位记录没有有效载荷。"""
    streams, repeated = {}, set()
    total = inflating = retries = 0
    for i, match in enumerate(re.finditer(b"\x14\0\x06\0\x08\0", data)):
        if i > 50000 or retries > 1024 or inflating > 2 * MAX_TOTAL:
            break
        k = match.start()
        if k + 26 > len(data):
            break
        crc, compressed, size, n = struct.unpack_from("<4I", data, k+10)
        if not 0 < n <= 96 or not 0 < compressed <= 33*MB:
            continue
        start = k+26+n
        if start+compressed > len(data):
            continue
        name = data[k+26:start].translate(NIBBLES).decode("ascii", "replace")
        if not 0 < size <= limit(name, drawing) or total+size > MAX_TOTAL or name in repeated:
            continue
        retries += 1
        try:
            decoder = zlib.decompressobj(-15)
            raw = decoder.decompress(memoryview(data)[start:start+compressed], size+1)
            inflating += len(raw)
        except zlib.error:
            continue
        if (len(raw) != size or not decoder.eof or decoder.unused_data or
                decoder.unconsumed_tail or zlib.crc32(raw) != crc):
            continue
        total += size
        if name in streams and streams[name] != raw:
            # 无法确认重名记录的新旧版本，跳过这个流。
            repeated.add(name)
            del streams[name]
        else:
            streams[name] = raw
    return streams


def stored_streams(path, drawing=True):
    """新式文件只解开白名单里的流。旧式复合文档由现有 olefile 组件读取。"""
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_SOURCE:
        return {}
    with path.open("rb") as f:
        header = f.read(8)
        if header[4:] == b"\0\0\0\x04":
            f.seek(0)
            data = f.read(MAX_SOURCE+1)
            return modern(data, drawing) if len(data) <= MAX_SOURCE else {}
    streams = {}
    if header == OLE:
        try:
            import olefile
            with olefile.OleFileIO(str(path)) as ole:
                total = 0
                for parts in ole.listdir()[:50000]:
                    name = "/".join(parts)
                    cap = limit(name, drawing)
                    if not cap:
                        continue
                    n = ole.get_size(parts)
                    if 0 < n <= cap and total+n <= MAX_TOTAL:
                        value = ole.openstream(parts).read(n+1)
                        if len(value) == n:
                            streams[name] = value
                            total += n
        except (ImportError, OSError, ValueError, IndexError, TypeError, struct.error):
            pass
    return streams


def decode_image(data):
    """SW 的 DIB 通常带 4 字节前缀，PNG 通常没有。保持原始像素，绝不放大。"""
    if not data or len(data) > 32 * MB:
        return
    for offset in (0, 4):
        raw = data[offset:]
        if not (raw.startswith(PNG) or raw[:4] in (b"(\0\0\0", b"l\0\0\0", b"|\0\0\0", b"\x0c\0\0\0")):
            continue
        try:
            with Image.open(BytesIO(raw), formats=("PNG", "DIB")) as source:
                if max(source.size) > 16000 or source.width * source.height > 25_000_000:
                    continue
                source.load()
                image = source.convert("RGBA")
                if image.getchannel("A").getextrema() == (0, 0):
                    continue
                return image
        except (OSError, ValueError, SyntaxError, struct.error, IndexError, OverflowError,
                Image.DecompressionBombError):
            continue


def best_image(streams, keys):
    """优先内容非空的高分辨率位图。图片损坏时仍可回退到独立保存的其它预览。"""
    best, score = None, (False, 0)
    for key in keys:
        image = decode_image(streams.get(key))
        if image is None:
            continue
        rating = (any(a != b for a,b in image.getextrema()), image.width * image.height)
        if rating > score:
            best, score = image, rating
    return best


def write_png(path, image):
    # 只在工作目录新建，避免覆盖原件、已有文件或跟随链接。
    with path.open("xb") as stream:
        image.save(stream, format="PNG")


def safe_text(text, cap=160):
    if not text or not isinstance(text, str):
        return ""
    value = " ".join(text.split())
    if len(value) > cap or not value.isprintable():
        return ""
    if "\\" in value or re.search(r"(?:^|\s)(?:[a-zA-Z]:|file:|~|\.\.)?/(?!\s)\S+", value):
        return ""
    return value


def model_name(value):
    if not value:
        return ""
    path = PureWindowsPath(value)
    if path.suffix.lower() not in (".sldprt", ".sldasm", ".step", ".stp"):
        return ""
    name = safe_text(path.name, 255)
    return name if not name.startswith(("~$", ".")) and ":" not in name else ""


def number(value):
    try:
        n = float(value)
        return n if isfinite(n) and 0 < n < 1e6 else None
    except (ValueError, TypeError, OverflowError):
        return None


def add_specs(record, numerator, denominator, references, width=None, height=None):
    a, b, w, h = map(number, (numerator, denominator, width, height))
    if a and b:
        record["scale"] = f"{a:g} ∶ {b:g}"
    if w and h and w < 20 and h < 20:
        record["mm"] = [round(w*1000, 4), round(h*1000, 4)]
    refs = set(record.get("refs", []))
    for value in references:
        name = model_name(value)
        if name:
            refs.add(name)
        if len(refs) >= 128:
            break
    record["refs"] = sorted(refs, key=str.casefold)


def typed_sheets(path):
    """可选的本机 sldkit 元数据只用于纸张大小、比例和图页身份。"""
    if not SAVED_MESH.is_dir():
        return []
    try:
        sys.path.insert(0, str(SAVED_MESH))
        try:
            import sldkit
        finally:
            sys.path.pop(0)
        doc = sldkit.parse_file(path).document
        if not doc or doc.document_kind.value != "drawing" or len(doc.sheets) > MAX_PAGES:
            return []
        records = []
        for sheet in doc.sheets:
            def field(key):
                return getattr(getattr(sheet, key, None), "value", None)
            record = {"name": safe_text(field("name"))}
            add_specs(record, field("scale_numerator"), field("scale_denominator"),
                      (getattr(v.referenced_document, "value", None) for v in sheet.views),
                      field("width"), field("height"))
            preview = getattr(sheet, "preview", None)
            match = PAGE.fullmatch(getattr(preview, "stream_path", "") or "")
            record["index"] = int(match[1]) if match else None
            records.append(record)
        return records
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError, TypeError, IndexError):
        return []


def sheet_names(data):
    if not data or len(data) < 6:
        return []
    count = int.from_bytes(data[:2], "little")
    if not 0 < count <= MAX_PAGES:
        return []
    names = []
    for match in re.finditer(b"\xff\xfe\xff(.)", data[2:], re.S):
        n, off = match[1][0], match.end()+2
        if not 0 < n < 255 or off+2*n > len(data):
            return []
        try:
            names.append(safe_text(data[off:off+n*2].decode("utf-16-le")))
        except UnicodeError:
            return []
    return names if len(names) == count else []


def xml_root(data, expected):
    if (not data or len(data) > 8 * MB or b"<!DOCTYPE" in data.upper() or
            b"\0" in data or data.count(b"<") > 175000):
        return
    if data.startswith(b"\x86<?xml"):
        data = data[1:]
    try:
        root = ElementTree.fromstring(data.decode("utf-8-sig"))
        if root.tag == expected:
            return root
    except (UnicodeError, ValueError, ElementTree.ParseError):
        pass


def sheets(streams, typed=()):
    names = sheet_names(streams.get("SheetPreviews/SheetNames"))
    indexes = [int(match[1]) for name in streams if (match := PAGE.fullmatch(name))]
    count = max(len(typed), len(names), max(indexes, default=-1)+1)
    if count > MAX_PAGES:
        raise ValueError("图页太多，请先按图页另存 PDF。")
    # 不用 Keywords 中的图框模板数来推测图页数。
    items = []
    root = xml_root(streams.get("swXmlContents/KeyWords"), "Keywords")
    keyword_sheets = {safe_text(e.get("Name")): e for e in root.findall("Sheet")} if root is not None else {}
    for i in range(count):
        name = names[i] if i < len(names) else ""
        entry = next((s for s in typed if s.get("index") == i), None)
        if entry is None and name:
            entry = next((s for s in typed if s["name"] == name), None)
        if entry is None and len(typed) == count and not names:
            entry = typed[i]
        if name and entry and name != entry["name"]:
            entry = None
        record = dict(entry or {})
        record.pop("index", None)
        name = name or record.get("name", "")
        record["name"] = name or f"图页 {i+1}"
        if name and name in keyword_sheets:
            node = keyword_sheets[name]
            add_specs(record, node.findtext("ScaleNumerator"), node.findtext("ScaleDenominator"),
                      (v.text for v in node.iter("View")))
        items.append(record)
    if not items or (not indexes and count > 1):
        return [{"name":"文档预览（图页未确定）", "unassigned":True, "refs":[]}]
    return items


def page_image(streams, records, index):
    key = f"Images/Sheet_{index}"
    keys = [key]
    # 只有唯一页，或文档 PNG 与唯一一张图页逐字节相同时，才能确定更大 DIB 的归属。
    active = streams.get("PreviewPNG")
    if (len(records) == 1 or (active and active == streams.get(key) and
            sum(data == active for name,data in streams.items() if PAGE.fullmatch(name)) == 1)):
        keys.extend(("Preview", "PreviewPNG"))
    return best_image(streams, keys)


def page_box(image, page):
    """定位仅在纸张边界和已保存的纸张宽高比一致时启用，不能据此测量模型。"""
    if not page.get("mm") or not min(page["mm"]):
        return
    rgb = image.convert("RGB")
    bounds = ImageChops.difference(rgb, Image.new("RGB", image.size, "white")).getbbox()
    if bounds:
        left, top, right, bottom = bounds
        w, h = right - left, bottom - top
        if (w > image.width * .4 and h > image.height * .4 and
                abs(w / h * page["mm"][1] / page["mm"][0] - 1) <= .015):
            return bounds


def display_text(data, page=None, box=None):
    """仅识别样件已验证的 Unicode 文字记录。保留原文片段，不推测缺失的单位或符号。"""
    entries, seen = [], set()
    if not data or len(data) > LIMITS["Contents/DisplayLists"]:
        return entries
    for step,match in enumerate(re.finditer(b"\xff\xfe\xff(.)", data, re.S)):
        if step >= 150000:
            break
        i, n = match.start(), match[1][0]
        if i < 48 or not 0 < n < 255:
            continue
        size, code, x, y, z = struct.unpack_from("<II3d", data, i-48)
        if (code != 0x12 or size != 146 + 10*n or i-48+size > len(data) or
                any(not isfinite(v) or abs(v) > 100 for v in (x,y,z))):
            continue
        try:
            text = safe_text(data[i+4:i+4+2*n].decode("utf-16-le"), 254)
        except UnicodeError:
            continue
        identity = (text, round(x, 7), round(y, 7))
        if not text or identity in seen:
            continue
        seen.add(identity)
        entry = {"text": text}
        if page and box:
            u, v = x*1000/page["mm"][0], y*1000/page["mm"][1]
            if 0 <= u <= 1 and 0 <= v <= 1:
                x0, y0, x1, y1 = box
                entry["at"] = [round(x0+u*(x1-x0)), round(y1-v*(y1-y0))]
        entries.append(entry)
        if len(entries) >= 3000:
            break
    return entries


def saved_tables(data):
    root = xml_root(data, "Tables")
    if root is None:
        return []
    result = []
    budget = 30000
    for table in root.findall("Table"):
        try:
            rows, cols = int(table.get("Num_Rows", "")), int(table.get("Num_Cols", ""))
            if not (0 < rows <= 3000 and 0 < cols <= 48 and rows*cols <= budget):
                continue
            budget -= rows * cols
            cells = [[""]*cols for _ in range(rows)]
            seen = set()
            for row in table.iter("Row"):
                i = int(row.get("RowNum", ""))
                for col in row.iter("Column"):
                    j = int(col.get("ColNum", ""))
                    if not (0 <= i < rows and 0 <= j < cols) or (i, j) in seen:
                        raise ValueError
                    seen.add((i, j))
                    cells[i][j] = " ".join(filter(None, (
                        safe_text(el.get("Text"), 512) for el in col.iter("Text_Element"))))[:1024]
            if not seen or not any(any(row) for row in cells):
                continue
            result.append({"title":safe_text(table.get("Display_Name")) or f"表 {len(result)+1}",
                           "sheet":safe_text(table.get("SheetName")),
                           "kind":safe_text(table.get("Table_Type")), "rows":cells})
            if len(result) >= 32:
                break
        except (TypeError, ValueError):
            continue
    return result


def page_path(folder, index, default):
    return folder / ("preview.png" if index == default else f"sheet-{index+1}.png")


def source_stamp(source):
    now = source.stat()
    return [now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns, now.st_ctime_ns]


def prepare_drawing(source, folder, fallback=None):
    """新建页面文件。页面序号保留缺页，绝不将同一张文档缩略图填入其它图页。"""
    before = source_stamp(source)
    streams = stored_streams(source)
    records = sheets(streams, typed_sheets(source) if streams else ())
    default, box, total = None, None, 0
    for i, record in enumerate(records):
        if total >= 64_000_000:
            break
        image = page_image(streams, records, i)
        if image is None and len(records) == 1 and fallback:
            image = fallback()
        if image is None:
            continue
        if total + image.width * image.height > 64_000_000:
            break
        total += image.width * image.height
        if default is None:
            default = i
        record["pixels"] = list(image.size)
        if len(records) == 1:
            box = page_box(image, record)
        write_png(page_path(folder, i, default), image)
    if default is None:
        return
    if before != source_stamp(source):
        raise ValueError("源文件已更新，请重新打开。")
    return {"type":"picture", "complete":False, "notices":[], "sheets":records, "default":default,
            "current":default, "texts":display_text(streams.get("Contents/DisplayLists"), records[0], box),
            "tables":saved_tables(streams.get("swXmlContents/Tables")), "stamp":before}


def prepare_pair_sheet(path, page, target):
    if (path.suffix.lower() != ".slddrw" or not isinstance(page, int)
            or isinstance(page, bool) or page < 1 or path.stat().st_size > MAX_SOURCE):
        raise ValueError("请使用不超过 150 MB 的 SolidWorks 工程图和有效页码。")
    before = source_stamp(path)
    streams = stored_streams(path)
    records = sheets(streams, typed_sheets(path) if streams else ())
    image = page_image(streams, records, page-1) if page <= len(records) else None
    if image is None:
        raise ValueError("该图页没有可读取的内嵌图片，请打开已导出的 PDF。")
    if before != source_stamp(path):
        raise ValueError("原工程图有变动，请重新打开再对照。")
    write_png(target, image)
    return {"type":"SLDDRW · 内嵌图", "page":page, "pages":len(records), "flat":True}
