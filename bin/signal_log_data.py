"""CSV 日志的只读快照、时间轴检查与数值列筛选。仅处理本机普通文件。"""
from __future__ import annotations

from array import array
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
import codecs
import csv
import io
import itertools
import math
import os
import re
import stat
import tempfile

import numpy as np

from file_actions import copy_original
from mesh_scene import text_field

MAX_BYTES = 24 * 1024 * 1024
MAX_ROWS = 250_000
MAX_COLS = 128
MAX_CELLS = 2_000_000
MAX_CURVES = 4
MAX_VALUE = 1e120
MISSING = {"", "-", "--", "null", "none", "na", "n/a", "nan", "inf", "+inf", "-inf"}
UNITS = {"ns": "ns", "us": "µs", "µs": "µs", "μs": "µs", "ms": "ms", "s": "s",
         "秒": "秒", "毫秒": "毫秒", "微秒": "微秒", "纳秒": "纳秒"}
UNIT_RE = re.compile(r"(毫秒|微秒|纳秒|秒|ms|[µuμ]s|ns|s)\s*[\]）)]?$", re.I)
TIME_RE = re.compile(r"(?:^|[^a-z])(time(?:stamp)?|date(?:time)?|elapsed|sec(?:onds?)?|t)"
                     r"(?=$|[^a-z]|[mun]?s$)|时间|时刻|日期|采样时|毫秒|微秒|纳秒", re.I)


class Cancelled(Exception):
    pass


def check(stop):
    if stop is not None and stop.is_set():
        raise Cancelled()


def safe_name(name):
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[:100]


def fmt(x, digits=8):
    if not math.isfinite(x):
        return "缺测"
    if x == 0:
        return "0"
    return f"{x:.{digits}g}"


def unique_names(row):
    names = []
    used = set()
    for j, value in enumerate(row, 1):
        name = safe_name(value) or f"列 {j}"
        n, key = 1, name
        while key.casefold() in used or key == "按行号":
            n += 1
            key = f"{name} ({n})"
        used.add(key.casefold())
        names.append(key)
    return names


def as_time(s):
    """Accept ISO calendar time and HH:MM:SS. Offset datetimes are normalized to UTC."""
    if len(s) > 45:
        return None
    try:
        if re.match(r"^\d{2}:\d{2}:", s):
            value = datetime.fromisoformat("1970-01-01T" + s)
            kind = "clock"
        elif re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}", s):
            value = datetime.fromisoformat(s.replace("/", "-"))
            kind = "date"
        else:
            return None
        if value.tzinfo is not None:
            kind = "utc"
            value = value.astimezone(timezone.utc)
        else:
            value = value.replace(tzinfo=timezone.utc)
        stamp = value.timestamp()
        datetime.fromtimestamp(stamp, timezone.utc)
        return kind, stamp
    except (ValueError, OSError, OverflowError):
        return None


def time_text(value, kind):
    if not math.isfinite(value):
        return ""
    dt = datetime.fromtimestamp(value, timezone.utc)
    stamp = dt.strftime("%H:%M:%S" if kind == "clock" else "%Y-%m-%d %H:%M:%S")
    if dt.microsecond:
        stamp += f".{dt.microsecond:06d}".rstrip("0")
    return stamp + ("Z" if kind == "utc" else "")


@dataclass(frozen=True)
class Log:
    name: str
    encoding: str
    delimiter: str
    names: list[str]
    values: list[np.ndarray]
    kinds: list[str]
    malformed: int
    source: Path | None = None
    signature: tuple | None = None
    # Parallel slots are allocated only for columns with integers outside float64's
    # exact range. A zero here means the float64 value is sufficient.
    large_ints: dict[int, np.ndarray] = field(default_factory=dict)

    def value_at(self, col, i):
        exact = self.large_ints.get(col)
        if exact is not None and exact[i]:
            return int(exact[i])
        return float(self.values[col][i])

    def readout(self, col, i, digits=10):
        value = self.value_at(col, i)
        return str(value) if isinstance(value, int) else fmt(value, digits)

    @property
    def size(self):
        return len(self.values[0])

    @property
    def numeric(self):
        return [i for i, kind in enumerate(self.kinds) if kind == "number"]

    @property
    def suggested_axis(self):
        for j, kind in enumerate(self.kinds):
            if kind in ("date", "clock", "utc"):
                return j
        for j in self.numeric:
            if TIME_RE.search(self.names[j]) and len(self.numeric) > 1:
                return j
        return None

    def verify(self):
        if self.source is not None:
            try:
                if fingerprint(self.source.lstat()) == self.signature:
                    return
            except OSError:
                pass
            raise ValueError("原日志已移动或变化，请重新打开后再导出。")


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _number(s, decimal):
    try:
        v = float(s.replace(",", ".") if decimal else s)
        return v if math.isfinite(v) and (v == 0 or 1e-120 <= abs(v) <= MAX_VALUE) else math.nan
    except (ValueError, OverflowError):
        return math.nan


def _rows(lines, delimiter):
    try:
        for row in csv.reader(lines, delimiter=delimiter, strict=True):
            if len(row) > MAX_COLS:
                raise ValueError(f"列数超过 {MAX_COLS}，请先精简日志。")
            if any("\x00" in value for value in row):
                raise ValueError("文件中有空字节，请另存为 UTF-8 CSV。")
            if not row or (len(row) == 1 and not row[0].strip()):
                continue
            yield row
    except csv.Error as exc:
        raise ValueError("无法解析分隔符或引号，请检查 CSV 格式和字段长度。") from exc


def _delimiter(first):
    # Don't count separators inside quotes. Semicolon-separated decimal commas are common.
    possible = {}
    for delim in (",", "\t", ";"):
        try:
            fields = next(csv.reader([first], delimiter=delim, strict=True))
        except csv.Error:
            continue
        possible[delim] = len(fields)
    for delim in ("\t", ";"):
        if possible.get(delim, 0) > 1 and (possible.get(",", 0) <= 1 or
                all(math.isfinite(_number(c.strip(), True)) for c in first.split(delim))):
            return delim
    return max(possible, key=possible.get, default=",")


def _bounded_lines(lines, stop):
    # csv.reader allocates each record before yielding. Reject pathological rows up front.
    chars = 0
    for raw in lines:
        check(stop)
        if len(raw) > 131072:
            raise ValueError("某一行超过 13 万字符，请先拆分日志。")
        chars += len(raw)
        if chars > MAX_BYTES:
            raise ValueError("日志过大，请先拆分。")
        yield raw


def read_table(lines, name, encoding, stop=None):
    lines = _bounded_lines(lines, stop)
    first = ""
    for line in lines:
        line = line.strip("\r\n")
        if line.strip() and not line.lstrip().startswith(("# ", "// ")):
            first = line
            break
    if not first:
        raise ValueError("没有读到可用数据，请检查文件内容。")
    delimiter = _delimiter(first)
    decimal = delimiter != ","
    rows = _rows(itertools.chain([first], lines), delimiter)
    head = next(rows, None)
    if head is None:
        raise ValueError("没有读到表头。")
    fields = [v.strip() for v in head]
    if any(v.casefold() not in MISSING for v in fields) and all(
        v.casefold() in MISSING or math.isfinite(_number(v, decimal)) or as_time(v) for v in fields
    ):
        rows = itertools.chain([head], rows)
        head = [""] * len(head)
    names = unique_names(head)
    kinds = [""] * len(names)
    columns = [array("d") for _ in names]
    large_ints = {}
    malformed = count = 0
    for count, row in enumerate(rows, 1):
        if count > MAX_ROWS or count * len(columns) > MAX_CELLS:
            raise ValueError("日志超过 25 万行或 200 万格，请截取一段再打开。")
        if count % 256 == 0:
            check(stop)
        if len(row) != len(columns):
            malformed += 1
            # Never shift values into other signals after a malformed row.
            row = [""] * len(columns)
        for i, cell in enumerate(row):
            text = cell.strip()
            val = math.nan
            if text.casefold() not in MISSING and len(text) <= 128:
                if kinds[i] in ("", "number"):
                    val = _number(text, decimal)
                    if math.isfinite(val):
                        kinds[i] = "number"
                if kinds[i] != "number":
                    ts = as_time(text)
                    if ts and kinds[i] in ("", ts[0]):
                        kinds[i], val = ts
            columns[i].append(val)
            integer = 0
            if abs(val) >= 2**53 and text.lstrip("+-").isdecimal():
                n = int(text)
                if -(2**63) <= n < 2**63:
                    integer = n
                    if i not in large_ints:
                        large_ints[i] = array("q", [0]) * (count-1)
            if i in large_ints:
                large_ints[i].append(integer)
    check(stop)
    if count < 2:
        raise ValueError("至少需要两行数据，请检查表头、分隔符或空行。")
    if "number" not in kinds:
        raise ValueError("没有可用的数值列，请检查数据格式。")
    return Log(name, encoding, delimiter, names,
               [np.frombuffer(col, dtype=np.float64) for col in columns], kinds, malformed,
               large_ints={k: np.frombuffer(col, dtype=np.int64) for k,col in large_ints.items()})


def load(path, stop: Event | None = None):
    path = Path(path).expanduser().absolute()
    if path.suffix.lower() not in (".csv", ".tsv") or path.name.startswith("~$"):
        raise ValueError("请选择 CSV 或 TSV 日志。")
    check(stop)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("请选择普通文件，不支持目录或符号链接。")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as reader:
        before = os.fstat(reader.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            raise ValueError("请选择不超过 24 MiB 的普通日志文件。")
        content = reader.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES or fingerprint(os.fstat(reader.fileno())) != fingerprint(before):
            raise ValueError("日志在读取时发生变化，请稍后重新打开。")
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = (("utf-16", "UTF-16"),)
    elif content.startswith(codecs.BOM_UTF8):
        encodings = (("utf-8-sig", "UTF-8"),)
    else:
        encodings = (("utf-8", "UTF-8"), ("gb18030", "GB18030"))
    for codec, title in encodings:
        check(stop)
        try:
            with io.TextIOWrapper(io.BytesIO(content), encoding=codec, newline="") as text:
                data = read_table(iter(lambda: text.readline(131073), ""), safe_name(path.name), title, stop)
        except UnicodeError:
            continue
        log = replace(data, source=path, signature=fingerprint(before))
        log.verify()
        return log
    raise ValueError("无法解码，请另存为 UTF-8、GB18030 或带 BOM 的 UTF-16。")


def example():
    """Forty minutes of demonstration data from an imaginary greenhouse."""
    t = np.arange(2401, dtype=float)
    t[1360:] += 25
    temp = 24 + np.sin(t / 130) * 1.3 + np.sin(t / 30) * .15 + np.sin(t / 5) * .03
    temp[373] += 2.4
    wet = 59 + np.sin(t / 185 + .1) * 6 - np.cos(t / 40) + np.sin(t / 14) * .5
    wet[890:897] = np.nan
    voltage = 3.31 + .017 * np.cos(t / 38) + .005 * np.cos(t / 5)
    return Log("温室记录（合成示例）", "示例", ",", ["时间 (s)", "温度 (°C)", "湿度 (%)", "电压 (V)"],
               [t, temp, wet, voltage], ["number"] * 4, 0)


@dataclass(frozen=True)
class Axis:
    index: int | None
    name: str
    x: np.ndarray
    unit: str
    offset: float
    typical: float
    gaps: np.ndarray
    repeats: np.ndarray
    reason: str

    def limits(self, lo, hi):
        """Inclusive x limits, half-open sample range. Keep all coincident measurements."""
        i = int(self.x.searchsorted(lo, side="left"))
        j = int(self.x.searchsorted(hi, side="right"))
        return i, j

    def nearest(self, value):
        i = min(len(self.x) - 1, int(self.x.searchsorted(value)))
        if i and value - self.x[i - 1] < self.x[i] - value:
            return i - 1
        return i

    def label(self, log, i):
        if self.index is None:
            return f"第 {i + 1} 行"
        kind = log.kinds[self.index]
        return time_text(log.values[self.index][i], kind) if kind != "number" else (
            log.readout(self.index, i, 15) + (" " + self.unit if self.unit else ""))


def axis_for(log: Log, index: int | None):
    reason = ""
    empty = np.empty(0, dtype=np.int64)
    if index is not None:
        x = log.values[index]
        exact_origin = None
        if index in log.large_ints:
            # Subtract in integer space before converting elapsed ticks to float.
            # Epoch nanoseconds are a common example where adjacent samples alias.
            exact_origin = log.value_at(index, 0)
            if isinstance(exact_origin, float) and exact_origin.is_integer():
                exact_origin = int(exact_origin)
            if math.isfinite(exact_origin):
                x = np.fromiter((log.value_at(index, i)-exact_origin for i in range(log.size)),
                                dtype=np.float64, count=log.size)
        missing = len(x) - int(np.isfinite(x).sum())
        if missing:
            reason = f"横轴缺测 {missing} 行"
        elif not np.all(x[1:] >= x[:-1]):
            reason = f"横轴倒序 {np.count_nonzero(x[1:] < x[:-1])} 处"
        elif x[0] == x[-1]:
            reason = "横轴数值相同"
        elif log.numeric == [index]:
            reason = "没有其他数值列"
        if not reason:
            date = log.kinds[index] != "number"
            match = UNIT_RE.search(log.names[index])
            if match and match.start() and log.names[index][match.start()-1].isascii() and (
                    log.names[index][match.start()-1].isalpha() and not TIME_RE.search(log.names[index])):
                match = None
            unit = "s" if date else (UNITS.get(match[1].lower(), "") if match else "")
            offset = exact_origin
            if offset is None:
                offset = float(x[0]) if date or abs(x[0]) > (x[-1]-x[0])*10000 else 0.
                x = x - offset if offset else x
            diff = np.diff(x)
            typical = float(np.median(diff[diff > 0]))
            return Axis(index, log.names[index], x, unit, offset, typical, np.flatnonzero(diff > 3 * typical)+1,
                        np.flatnonzero(diff == 0)+1, "")
    return Axis(None, "按行号", np.arange(1., log.size+1), "行", 0., 1., empty, empty, reason)


def difference(log, column, start, end):
    """Signed B minus A from source data, ignoring display decimation and rounding."""
    a, b = (log.value_at(column, i) for i in (start, end))
    if not math.isfinite(a) or not math.isfinite(b):
        return "缺测"
    if (isinstance(a, int) or isinstance(b, int)) and int(a) == a and int(b) == b:
        return str(int(b) - int(a))
    return fmt(b-a, 9)


def span_label(log, axis, first, second):
    if axis.index is None:
        return f"相差 {second-first} 行"
    if log.kinds[axis.index] == "number":
        span = difference(log, axis.index, first, second)
    else:
        span = fmt(axis.x[second]-axis.x[first], 9)
    lo, hi = sorted((first, second))
    count = int(axis.gaps.searchsorted(hi, side="right") - axis.gaps.searchsorted(lo, side="right"))
    return ("横轴差  " + span + " " + axis.unit).strip() + (f"    ·    跨过 {count} 处断档" if count else "")


def export_table(path, log, axis, selected, lo, hi, stop: Event | None = None):
    """Write normalized values of plotted columns only. Duplicate timestamps are retained."""
    target = Path(path)
    if target.suffix.lower() != ".csv":
        raise ValueError("请保留 .csv 扩展名。")
    log.verify()
    i, j = axis.limits(lo, hi)
    if j <= i or not selected:
        raise ValueError("选区为空，请调整范围。")
    cols = [axis.index, *selected]
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".forma-log-") as folder:
        staged = Path(folder) / "选段.csv"
        with staged.open("x", encoding="utf-8-sig", newline="") as out:
            w = csv.writer(out)
            w.writerow([text_field("行号" if k is None else log.names[k]) for k in cols])
            for n in range(i, j):
                if (n-i) % 256 == 0:
                    check(stop)
                row = []
                for k in cols:
                    if k is None:
                        row.append(n+1)
                    elif log.kinds[k] != "number":
                        row.append(time_text(log.values[k][n], log.kinds[k]))
                    else:
                        value = log.value_at(k, n)
                        row.append(value if math.isfinite(value) else "")
                w.writerow(row)
        check(stop)
        log.verify()
        return copy_original(staged, target)
