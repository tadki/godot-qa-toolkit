#!/usr/bin/env bash
# QA see1821 C-S5 content check (temp/SEE-1821-verify3 diagnostic only; NOT in shared/SEE-1821).
set -uo pipefail
TOKEN_STR="addons/godot_mcp/command_router.gd"
REPO_CACHE="$(bazel info repository_cache 2>/dev/null | tail -n 1)"
DISK_CACHE="$HOME/.cache/bazel-disk-cache"
echo "TOKEN_STR=$TOKEN_STR"
echo "REPO_CACHE=$REPO_CACHE"
echo "DISK_CACHE=$DISK_CACHE"
echo "ls repository_cache:"; ls -la "$REPO_CACHE" 2>&1 | head -10
echo "ls disk_cache:"; ls -la "$DISK_CACHE" 2>&1 | head -10
echo "du:"; du -sh "$REPO_CACHE" "$DISK_CACHE" 2>&1
POS_DIR="$(mktemp -d)"
printf '%s\n' "$TOKEN_STR" > "$POS_DIR/positive_marker.txt"
/usr/bin/grep -rl -- "$TOKEN_STR" "$POS_DIR"
pos_rc=$?
rm -rf "$POS_DIR"
echo "positive_control_rc=$pos_rc (expect 0 = grep works and finds marker)"
set +e
/usr/bin/grep -rl -- "$TOKEN_STR" "$REPO_CACHE" "$DISK_CACHE"
grep_rc=$?
set -e
echo "cache_grep_rc=$grep_rc (expect 1 = no hit)"
if [ "$pos_rc" -eq 0 ] && [ "$grep_rc" -eq 1 ]; then
  echo "C5_CONTENT_PASS"
  exit 0
fi
echo "C5_CONTENT_FAIL"
exit 1
