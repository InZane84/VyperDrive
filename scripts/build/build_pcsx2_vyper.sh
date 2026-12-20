#!/usr/bin/env bash
set -euo pipefail

PCSX2_DIR="${PCSX2_DIR:-/home/inzane84/softdevel/pcsx2}"
VYPER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD_DIR="$PCSX2_DIR/build-vyper"
CORES_DIR="$HOME/.local/share/vyperdrive/cores"
RES_DIR="$HOME/.local/share/vyperdrive/system/pcsx2/resources"

# Ensure symlink and CMakeLists.txt registration exist
if [ ! -L "$PCSX2_DIR/pcsx2-vyper" ]; then
    ln -s "$VYPER_ROOT/src/vyperdrive/bridges/pcsx2" "$PCSX2_DIR/pcsx2-vyper"
fi

# Configure if not already configured
if [ ! -f "$BUILD_DIR/build.ninja" ]; then
    cmake -B "$BUILD_DIR" -S "$PCSX2_DIR" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=clang \
        -DCMAKE_CXX_COMPILER=clang++ \
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
        -DENABLE_QT=OFF \
        -DENABLE_DISCORD_PRESENCE=OFF \
        -DUSE_SYSTEM_LIBS=ON \
        -DVYPERDRIVE_INCLUDE_DIR="$VYPER_ROOT/src/vyperdrive/include"
fi

cmake --build "$BUILD_DIR" --target pcsx2_vyper -j"$(nproc)"

mkdir -p "$CORES_DIR" "$RES_DIR"
cp "$BUILD_DIR/bin/pcsx2_vyper.so" "$CORES_DIR/"
if [ -z "$(ls -A "$RES_DIR" 2>/dev/null)" ] && [ -d "$PCSX2_DIR/bin/resources" ]; then
    cp -r "$PCSX2_DIR/bin/resources/"* "$RES_DIR/"
fi

echo "Installed $CORES_DIR/pcsx2_vyper.so"
