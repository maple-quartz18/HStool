#!/bin/bash
# 构建 cd_plugin.dylib（arm64，adhoc 签名；游戏本体是 arm64 thin）
set -euo pipefail
cd "$(dirname "$0")"

SRC=cd_plugin.m
OUT="${OUT:-cd_plugin.dylib}"
ARCH="${ARCH:-arm64}"
SDK="$(xcrun --sdk macosx --show-sdk-path)"
EXTRA_FLAGS=(-DCD_HUD_JITTER_TEST=0)
if [[ "${CD_HUD_JITTER_TEST:-0}" == "1" ]]; then EXTRA_FLAGS=(-DCD_HUD_JITTER_TEST=1); fi

clang -arch "$ARCH" -dynamiclib -O2 -fblocks -fno-objc-arc \
    -Wall -Wextra -Wno-unused-parameter \
    "${EXTRA_FLAGS[@]}" \
    -isysroot "$SDK" -mmacosx-version-min=14.0 \
    -lobjc \
    -framework CoreGraphics -framework CoreFoundation \
    -install_name "@rpath/$(basename "$OUT")" \
    -o "$OUT" "$SRC"

codesign --force --sign - "$OUT"

echo "built: $(pwd)/$OUT"
lipo -archs "$OUT"
otool -L "$OUT" | tail -n +2
