#!/bin/sh
# Install only this user's menu entries and the file type for our own projects.
set -eu
cd "$(dirname "$0")/.."
root="$(pwd -P)"
dest="$(printenv XDG_DATA_HOME || :)"
[ -n "$dest" ] || dest="$HOME/.local/share"
mkdir -p "$dest/applications" "$dest/mime/packages"
desktop="$dest/applications/forma-f3d-studio.desktop"
python3 - "$root" "$desktop" <<'PY'
from pathlib import Path
import subprocess
import sys
import tempfile

root,target=map(Path,sys.argv[1:])
exe=str(root/"bin/forma-f3d-studio")
if any(s in exe for s in ('"',"\n","\r","%","$",'\\',chr(96))):
    sys.exit("应用目录含桌面快捷方式不支持的字符。")
content=(root/target.name).read_text().replace(
    "Exec=forma-f3d-studio ", 'Exec="'+exe+'" ')
with tempfile.TemporaryDirectory(dir=target.parent) as folder:
    temp=Path(folder)/target.name
    temp.write_text(content)
    subprocess.run(["desktop-file-validate",str(temp)],check=True)
    temp.replace(target)
PY
install -Dm 0644 forma-f3d-studio.svg "$dest/icons/hicolor/scalable/apps/forma-f3d-studio.svg"
install -Dm 0644 forma-f3d-studio.png "$dest/icons/hicolor/128x128/apps/forma-f3d-studio.png"
install -m 0644 forma-f3d-project.xml "$dest/mime/packages/"
update-mime-database "$dest/mime"
update-desktop-database "$dest/applications"
printf '应用菜单已更新，可用「看图建模」打开 .ff3d、.ffasm、.ffsheet、.fpart 和 .ffmark 工程。\n'
