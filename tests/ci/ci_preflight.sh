#!/bin/sh
# SEE-1695 §SPEC-017：CI 实验档预检——缺引擎或缺 GUT 来源时显式失败，
# 不静默绿（fail fast 在烧时长之前）。用法：
#   ci_preflight.sh [GODOT_BIN] [GUT_DIR]   # 缺省取 GQT_GODOT_BIN / GQT_FORMS_GUT_DIR
set -u

GODOT_BIN="${1:-${GQT_GODOT_BIN:-}}"
GUT_DIR="${2:-${GQT_FORMS_GUT_DIR:-}}"

if [ -z "$GODOT_BIN" ] || [ ! -x "$GODOT_BIN" ]; then
  echo "REFUSAL: real Godot binary missing (GODOT_BIN='$GODOT_BIN')" >&2
  exit 1
fi
ver="$("$GODOT_BIN" --version 2>&1 | head -1)"
case "$ver" in
  4.6*) echo "preflight: engine ok ($ver)" ;;
  *) echo "REFUSAL: unexpected engine version '$ver' (expect 4.6.x)" >&2
     exit 1 ;;
esac

if [ -z "$GUT_DIR" ] || [ ! -f "$GUT_DIR/gut_cmdln.gd" ]; then
  echo "REFUSAL: GUT source missing (GUT_DIR='$GUT_DIR' — gut_cmdln.gd not found)" >&2
  exit 1
fi
echo "preflight: GUT ok ($GUT_DIR)"
