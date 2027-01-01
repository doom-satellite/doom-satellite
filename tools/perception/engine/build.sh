#!/usr/bin/env bash
# Build the stock DOOM engine plus the labelling host as a shared library for Python.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${DOOMGENERIC_DIR:-$HERE/../../../lib/fprime-stress/Doom/DoomEngine/doomgeneric/doomgeneric}"
OUT="$HERE/build"
mkdir -p "$OUT"
cd "$SRC"
SOURCES=$(sed -n '/^SRC_DOOM/p' Makefile | sed 's/.*= //; s/doomgeneric_xlib.o//; s/\.o/.c/g')
# shellcheck disable=SC2086
"${CC:-gcc}" -O2 -w -fPIC -shared -DNORMALUNIX -DLINUX -D_DEFAULT_SOURCE -DDOOMGENERIC_RESX=320 -DDOOMGENERIC_RESY=200 \
    -I. $SOURCES "$HERE/doom_env.c" "$HERE/deh.c" -o "$OUT/libdoomenv.so" -lm
echo "$OUT/libdoomenv.so"
