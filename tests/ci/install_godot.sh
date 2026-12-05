#!/bin/sh
# SEE-1702 §SPEC-035：Godot 官方 zip 下载后**先校验再安装**（单一脚本，
# 工作流三个装 Godot 的作业段共用：分片、显式失败演示、定向循环）。
# 校验算法 sha512——Godot 官方发布页只提供 SHA512-SUMS.txt（SHA256-SUMS
# 不存在，4.6.2-stable 实测 404），钉值与该文件同条目同源。校验不过立即
# 非零退出、不安装——未校验的二进制不进缓存、不进 PATH。
# 用法：install_godot.sh <version> <sha512> <install-dir>
set -eu

ver="$1"
want="$2"
install_dir="$3"

url="https://github.com/godotengine/godot/releases/download/${ver}-stable/Godot_v${ver}-stable_linux.x86_64.zip"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/godot-verify-XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

echo "install_godot: downloading Godot ${ver}-stable"
wget -q "$url" -O "$tmp/godot.zip"

echo "install_godot: verifying sha512"
printf '%s  godot.zip\n' "$want" > "$tmp/check.txt"
(cd "$tmp" && sha512sum -c check.txt)

echo "install_godot: checksum OK, installing"
unzip -q "$tmp/godot.zip" -d "$tmp/unpacked"
src="$tmp/unpacked/Godot_v${ver}-stable_linux.x86_64"
if [ -w "$install_dir" ]; then
  mkdir -p "$install_dir"
  mv "$src" "$install_dir/godot"
  chmod +x "$install_dir/godot"
else
  sudo mkdir -p "$install_dir"
  sudo mv "$src" "$install_dir/godot"
  sudo chmod +x "$install_dir/godot"
fi
echo "install_godot: installed to $install_dir/godot"
