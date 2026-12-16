#!/bin/sh
# Optional, user-local sldkit reader. Keep all notices and licenses with the installed wheel.
set -eu
umask 077
version=0.3.3
root="$HOME/.local/share/forma-f3d/saved-mesh"
target="$root/$version"
wheel="sldkit-$version-cp310-abi3-manylinux_2_28_x86_64.whl"
source="https://files.pythonhosted.org/packages/00/f8/7780a8c3a6f3eeafc753c9cf8ab9d46c401fa22f38ae3ef64ab0e7c09e62/$wheel"
sha=ed7ebe0ca2c8d0cc024222ac1995b38f2d7406c4bf110ddce91abc7a3392c7ea
printf '%s\n' '快速看图使用 sldkit 0.3.3。新增部分采用非商业许可，商业使用请向 UnRobotics Inc. 单独取得许可。' \
    'https://pypi.org/project/sldkit/0.3.3/'
[ "$(uname -sm)" = "Linux x86_64" ] || { echo '这个安装包需要 Linux x86_64。' >&2; exit 1; }
/usr/bin/python3 -I -c 'import numpy,sys; sys.exit(sys.version_info<(3,10))' || {
    echo '请先为系统 Python 3.10 以上版本安装 NumPy。' >&2
    exit 1
}
check_reader() {
    /usr/bin/python3 -I - "$1" <<'PY'
import sys
from pathlib import Path
root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
import sldkit
assert Path(sldkit.__file__).resolve().is_relative_to(root)
assert callable(sldkit.decode_display_mesh_file)
assert (root/"sldkit-0.3.3.dist-info"/"licenses"/"LICENSE").is_file()
PY
}
if [ -d "$target" ]; then
    check_reader "$target"
    printf '快速三维预览已安装。\n'
    exit 0
fi
command -v uv >/dev/null || { echo '请先安装 uv。' >&2; exit 1; }
mkdir -p "$root"
temp="$(mktemp -d "$root/.prepare-XXXXXX")"
trap 'python3 -I -c "import shutil, sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$temp"' EXIT
if [ "$#" -gt 0 ]; then
    cp -- "$1" "$temp/$wheel"
else
    curl --fail --location --retry 2 --max-time 100 "$source" -o "$temp/$wheel"
fi
printf '%s  %s\n' "$sha" "$temp/$wheel" | sha256sum -c -
uv pip install --offline --no-cache --no-deps --python /usr/bin/python3 --target "$temp/lib" "$temp/$wheel"
check_reader "$temp/lib"
mv -T "$temp/lib" "$target"
printf '已安装，许可和声明保留在 %s\n' "$target/sldkit-$version.dist-info/licenses"
