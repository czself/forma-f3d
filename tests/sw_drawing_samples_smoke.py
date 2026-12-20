"""按下面的文件名和校验值核对可选的本地工程图样件。"""
from pathlib import Path
from hashlib import sha256
import json
import sys
import tempfile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"bin"))
from sw_drawing_data import decode_image, prepare_pair_sheet, stored_streams
from sw_import import read_sw


FIXTURES = {
    "cable_bracket": ("ad8124ec21f878bc4588ee1f0b99773c2ae435d5d1a530dc46e56f64ae9289bd", (1420,806), 56, []),
    "panels": ("8e352d7630a5c23841aea9c53f05b4dd72027dd4bf7bcdf32864af9aabe0af82", (1894,1057), 0, []),
    "sample_stage": ("776ce017b20c66daec75328bdcc39ae911d765999df7fc8ea65c2e215db345e7", (1420,806), 67, []),
    "架体": ("3f7d398d549a9580559199486697e89d626862fe589b984e5753d665e5f60626", (1894,1057), 26, []),
    "泵体": ("2dc6a8b89b1d944e6fa4b93e5816ce7d2ff49b5f399189d0b9a60ad552f67f45", (1894,1057), 152, [22]),
    "虎钳": ("2128fed0602c74dcb3d9a32fbfe222fc983a52eaccdd6302f8de695033d3acc7", (1894,1057), 85, [11]),
    "装配体3": ("c85951c423cdae9b1ca99a47362244580fd432df798de48cec5c0ee607a4aaf7", (1894,1057), 279, [11,32]),
}


def exercise(root):
    for name, (digest, size, texts, tables) in FIXTURES.items():
        source = root / (name+".SLDDRW")
        assert not source.is_symlink() and sha256(source.read_bytes()).hexdigest() == digest, name
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            original = stored_streams(source)
            assert decode_image(original["PreviewPNG"]).size == (640,480)
            info = read_sw(source, folder)
            assert len(info["sheets"]) == 1 and not info["complete"]
            sheet = info["sheets"][0]
            assert sheet["refs"] and sheet["scale"]
            assert tuple(sheet["pixels"]) == size, sheet
            assert len(info["texts"]) == texts
            located = sum("at" in item for item in info["texts"])
            if sheet.get("mm"):
                assert located == texts
            assert [len(t["rows"]) for t in info["tables"]] == tables
            assert all(len(row) == 7 for t in info["tables"] for row in t["rows"])
            assert str(root) not in json.dumps(info, ensure_ascii=False)
            with Image.open(folder/"preview.png") as result:
                assert result.size == size
                assert result.tobytes() == decode_image(original["Preview"]).tobytes()
            assert prepare_pair_sheet(source, 1, folder/"pair.png")["page"] == 1
            assert (folder/"pair.png").read_bytes() == (folder/"preview.png").read_bytes()
            assert sha256(source.read_bytes()).hexdigest() == digest
            print(f"{name}    640 × 480 → {size[0]} × {size[1]}    原文 {texts}    定位 {located}    表格行数 {tables}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("请指定包含 FIXTURES 所列工程图的本地样件目录")
    exercise(Path(sys.argv[1]))
