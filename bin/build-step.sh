#!/bin/sh
# Normal OCCT development installation, or a temporary header-only extraction
# when Ubuntu has OCCT 7.9 runtime libraries but no development packages.
set -eu
root="$(cd "$(dirname "$0")/.." && pwd -P)"
if [ -n "$(printenv OCCT_INCLUDE || :)" ] || [ -r /usr/include/opencascade/HLRBRep_Algo.hxx ]; then
    exec make -C "$root/native" "$@"
fi
command -v dpkg-query >/dev/null && command -v apt-get >/dev/null || {
    echo "请安装 OCCT 开发包，或通过 OCCT_INCLUDE 指定头文件目录。" >&2
    exit 1
}
version="$(dpkg-query -W -f='${Version}' libocct-data-exchange-7.9)"
[ -n "$version" ] || { echo "缺少本机 OCCT 7.9 运行库。" >&2; exit 1; }
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
for part in foundation modeling-data modeling-algorithms visualization ocaf data-exchange; do
    package="libocct-$part-dev"
    apt-get download "$package=$version"
    dpkg-deb -x "$package"_*.deb .
done
make -C "$root/native" OCCT_INCLUDE="$tmp/usr/include/opencascade" OCCT_VERSION=7.9 "$@"
