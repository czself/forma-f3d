#!/bin/sh
# Ubuntu 26.04 amd64. Extract solver binaries privately, without system package changes.
set -eu
dest="$(cd "$(dirname "$0")/.." && pwd -P)/../fea"
if command -v ccx >/dev/null && command -v gmsh >/dev/null; then
    printf '已找到 Gmsh 和 CalculiX。\n'
    exit 0
fi
if [ -x "$dest/usr/bin/gmsh" ] && [ -x "$dest/usr/bin/ccx" ]; then
    printf '已安装本机静力求解组件。\n'
    exit 0
fi
if [ -e "$dest" ] || [ -L "$dest" ]; then
    printf '已有不完整的 fea 目录，请先核对它的内容。\n' >&2
    exit 1
fi
tmp="$(mktemp -d "$(dirname "$dest")/.solver-XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
apt-get download gmsh libgmsh4.14 libspooles2.2t64 calculix-ccx libalglib4.7 libann0 libcgns4.5 \
    libfltk1.3t64 libfltk-gl1.3t64 libfltk-images1.3t64 libmetis5 libvoro++1
for f in ./*.deb; do dpkg-deb -x "$f" app; done
export LD_LIBRARY_PATH="$tmp/app/usr/lib/x86_64-linux-gnu"
app/usr/bin/gmsh -version
app/usr/bin/ccx -v 2>&1 | grep 'Version'
mv app "$dest"
printf '静力分析已就绪。\n'
