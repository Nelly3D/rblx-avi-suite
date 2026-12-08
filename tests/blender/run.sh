#!/usr/bin/env bash
# Usage: tests/blender/run.sh [file.blend] [-- --rig NAME --absent OP --present OP]
# Opens the .blend in a virtual window (never saves it), loads the add-on from src/,
# draws every add-on panel and prints OK/FAIL lines. Hard time limit 120 s.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../../src" && pwd)"
BLEND="${1:-}"; [ $# -gt 0 ] && shift
[ "${1:-}" = "--" ] && shift
TMP="$(mktemp -d)"
ln -s "$SRC" "$TMP/roblox_avatar_suite"
ARGS=(--factory-startup --gpu-backend opengl)
[ -n "$BLEND" ] && ARGS=("$BLEND" "${ARGS[@]}")
RBX_SUITE_SRC_PARENT="$TMP" timeout -k 5 120 xvfb-run -a -s "-screen 0 1280x800x24" \
  blender "${ARGS[@]}" --python "$HERE/ui_check.py" -- "$@" 2>&1 \
  | grep -E '^(OK|FAIL|SKIP|RESULT)|Traceback|Error:|^  File|^    ' | grep -v 'image.gpu'
CODE=${PIPESTATUS[0]}
rm -f "$TMP/roblox_avatar_suite"; rmdir "$TMP"
[ "$CODE" = 124 ] && echo "RESULT FAIL (timed out)"
exit "$CODE"
