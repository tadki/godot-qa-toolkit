#!/usr/bin/env bash
# SEE-1684 R1 返修：c3r13 两条用例在返修头上重跑（含 R1 分支探针）。
set -u
TAG="$1"; shift
FILES="$*"
RUN=/tmp/see1684-run
BHOME=/tmp/see1684-bhome-$TAG
USERSITE=/home/jerry/.local/lib/python3.12/site-packages
GUT_SRC=/home/jerry/multica_workspaces/seed-478690824e46/see-1684-fb5d26159615/workdir/KingOfLikes-Godot/addons/gut

rm -rf "$BHOME"
mkdir -p "$BHOME/home" "$BHOME/xdg/data" "$BHOME/xdg/config" "$BHOME/xdg/cache" "$BHOME/tmp"

cd "$RUN" || exit 9
env -i \
  PATH="$PATH" \
  HOME="$BHOME/home" \
  XDG_DATA_HOME="$BHOME/xdg/data" \
  XDG_CONFIG_HOME="$BHOME/xdg/config" \
  XDG_CACHE_HOME="$BHOME/xdg/cache" \
  TMPDIR="$BHOME/tmp" \
  PYTHONPATH="$RUN/src:$USERSITE:$RUN" \
  GQT_GODOT_BIN=/home/jerry/gqt-probe-bin/godot \
  GQT_FORMS_GUT_DIR="$GUT_SRC" \
  python3 -m pytest -m real_godot -p _r1probe -s -q -p no:cacheprovider $FILES
rc=$?
echo "BATCH[$TAG] exit=$rc"
exit $rc
