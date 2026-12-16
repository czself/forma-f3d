#!/bin/sh
# Install a pinned, standalone sld2step command. No global Python changes.
set -eu
revision=54635259f05d89c889979410c15879ea721b646d
root="$HOME/.local/share/forma-f3d/sld2step"
mkdir -p "$root"
target="$root/$revision"
if [ -x "$target/venv/bin/python" ] && [ -f "$target/sldasm2step.py" ]; then
    printf 'SolidWorks 本地导入组件已安装。\n'
    exit 0
fi
command -v uv >/dev/null || { echo '请先安装 uv 和 Python 3.13。' >&2; exit 1; }
temp="$(mktemp -d "$root/.prepare-XXXXXX")"
trap 'rm -rf "$temp"' EXIT
export UV_CACHE_DIR="$temp/cache"
archive="$temp/reader.tar.gz"
curl --fail --location --retry 2 --max-time 120 \
    "https://codeload.github.com/dsandall/sld2step/tar.gz/$revision" -o "$archive"
echo "9997491b5fbe1d5ba44b29738a2ee117ceef36acebb8591fa9c3020fcae8c086  $archive" | sha256sum -c -
mkdir "$temp/app"
tar -xzf "$archive" --strip-components 1 --no-same-owner -C "$temp/app"
cd "$temp/app"
uv venv --python 3.13 --relocatable venv
uv pip install --python venv/bin/python --only-binary ':all:' \
    sldprt2xt==1.2.0 olefile==0.47 cadquery-ocp-novtk==7.9.3.1.1 cadquery-ocp-proxy==7.9.3.1.1
patch -p0 -d venv/lib/python3.13/site-packages < patches/sldprt2xt-1.2.0-legal_owners.patch
venv/bin/python -Es sld2step.py --help >/dev/null
venv/bin/python -Es sldasm2step.py --help >/dev/null
cd "$root"
mv -T "$temp/app" "$target"
printf '已安装本地导入组件和源代码  %s\n' "$target"
