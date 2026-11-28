#!/bin/sh
# Builds the offline Metal replayer. Output: tools/metal_replay/build/metal_replay (or the folder given as $1).
set -e
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/build}"
mkdir -p "$out"
xcrun clang -O2 -fobjc-arc -Wall -Wno-deprecated-declarations -o "$out/metal_replay" "$here/replay.m" \
    -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics -framework CoreText \
    -framework Accelerate
echo "$out/metal_replay"
