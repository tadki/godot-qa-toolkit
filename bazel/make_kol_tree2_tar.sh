#!/bin/bash
# SEE-1819 树 2（fork_cli 的 KOL 树）可复现制取脚本。
#
# 来源（全部钉死）：
#   KOL       commit ae05b3e52f3465530f09d0630949493a849586f5   （CI ci-pytest 的 KOL 检出锚）
#   godot-mcp commit db4270e9fb1dca13fa87fd24923968a28a6c3e8c   （KOL addons/godot_mcp.vendor.json 的 commit）
#
# 产物：third_party/kol-fork-cli-tree.tar.gz（未被 git 跟踪，.gitignore）
#   - 顶层目录 ./ = 树 2 根（KOL@ae05b3e5 的内容，但 addons/godot_mcp 换成
#     godot-mcp@db4270e9 的整棵目录）。
#   - 含预构建 server/dist/（fork_cli 的 build-fallback / 执行探针用；
#     缺它则需 node+npm 现场构建）。构建 server/dist 需 node/npm。
#   - 不含 node_modules（体积，且 fork_cli 二进宽松通过不需要）。
#
# 确定性：GNU tar 按名排序（--sort=name）、mtime/user/group 归零、gzip -n；
# 同一来源提交 + 同脚本 → 同一个 sha256。
#
# 用法：
#   KOL_DIR=<KingOfLikes-Godot 检出> GODOT_MCP_DIR=<godot-mcp 检出> \
#     bash bazel/make_kol_tree2_tar.sh
set -euo pipefail

KOL_SHA="ae05b3e52f3465530f09d0630949493a849586f5"
GMCP_SHA="db4270e9fb1dca13fa87fd24923968a28a6c3e8c"
OUT="${OUT:-third_party/kol-fork-cli-tree.tar.gz}"

KOL_DIR="${KOL_DIR:?set KOL_DIR}"
GODOT_MCP_DIR="${GODOT_MCP_DIR:?set GODOT_MCP_DIR}"

WORK="$(mktemp -d /tmp/see1819-tree2.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/tree"
git -C "$KOL_DIR" archive "$KOL_SHA" | tar -x -C "$WORK/tree"
rm -rf "$WORK/tree/addons/godot_mcp"
mkdir -p "$WORK/tree/addons/godot_mcp"
git -C "$GODOT_MCP_DIR" archive "$GMCP_SHA" | tar -x -C "$WORK/tree/addons/godot_mcp"

# 预构建 server/dist：必须 node+npm 都在场且构建成功（缺 node/npm 或构建失败
# → 明确报错退出，不静默产出缺 dist 的 tar）。
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "make_kol_tree2_tar: node/npm not found in PATH — cannot build server/dist" >&2
  exit 1
fi
(cd "$WORK/tree/addons/godot_mcp/server" && npm ci --prefer-offline >/dev/null 2>&1 && npm run build >/dev/null 2>&1) || {
  echo "make_kol_tree2_tar: npm ci / npm run build failed in addons/godot_mcp/server" >&2
  exit 1
}
rm -rf "$WORK/tree/addons/godot_mcp/server/node_modules"

mkdir -p "$(dirname "$OUT")"
tar --sort=name --mtime='UTC 2026-01-01' --owner=0 --group=0 --numeric-owner \
    -cf - -C "$WORK/tree" . | gzip -n > "$OUT"
sha256sum "$OUT"
