#!/usr/bin/env bash
# SPDX-License-Identifier: MIT

set -euo pipefail

VYPER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# TODO: Pin UPSTREAM_REV="<commit-sha>" (and checkout that commit after cloning/fetching)
# once upstream changes stabilize so builds remain reproducible and insulated from
# breaking upstream commits.
RPCS3_REPO_URL="${RPCS3_REPO_URL:-https://github.com/InZane84/rpcs3.git}"

if [ -d "/run/media/inzane84/copley" ]; then
    CACHE_ROOT="${RPCS3_TMP_CACHE:-/run/media/inzane84/copley/rpcs3_build_deps}"
else
    CACHE_ROOT="${RPCS3_TMP_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/vyperdrive/rpcs3_build}"
fi
mkdir -p "$CACHE_ROOT/tmp"
export TMPDIR="$CACHE_ROOT/tmp"
RPCS3_DIR="${RPCS3_DIR:-$HOME/softdevel/rpcs3}"
BUILD_DIR="$RPCS3_DIR/build-vyper"
CORES_DIR="$HOME/.local/share/vyperdrive/cores"

PROXY_CMD=()
if [ "${TUNNEL:-false}" = "true" ] || [ "${TUNNEL:-0}" = "1" ]; then
    if command -v proxychains >/dev/null 2>&1; then
        PROXY_CMD=(proxychains -q)
    elif command -v proxychains4 >/dev/null 2>&1; then
        PROXY_CMD=(proxychains4 -q)
    fi
fi

if [ ! -d "$RPCS3_DIR/.git" ]; then
    echo "Cloning RPCS3 into $RPCS3_DIR..."
    mkdir -p "$(dirname "$RPCS3_DIR")"
    "${PROXY_CMD[@]}" git clone --depth 1 "$RPCS3_REPO_URL" "$RPCS3_DIR"
fi

if [ "${1:-}" != "--no-net" ] && [ "${1:-}" != "--offline" ]; then
    echo "Updating RPCS3 git submodules..."
    "${PROXY_CMD[@]}" git -C "$RPCS3_DIR" submodule update --init --recursive --depth 1
fi

if [ ! -L "$RPCS3_DIR/rpcs3-vyper" ]; then
    ln -s "$VYPER_ROOT/src/vyperdrive/bridges/rpcs3" "$RPCS3_DIR/rpcs3-vyper"
fi

if [ -d "$RPCS3_DIR/.git/info" ]; then
    grep -qxF "rpcs3-vyper" "$RPCS3_DIR/.git/info/exclude" 2>/dev/null || echo "rpcs3-vyper" >> "$RPCS3_DIR/.git/info/exclude"
    grep -qxF "build-vyper/" "$RPCS3_DIR/.git/info/exclude" 2>/dev/null || echo "build-vyper/" >> "$RPCS3_DIR/.git/info/exclude"
fi

if ! grep -qxF "add_subdirectory(rpcs3-vyper)" "$RPCS3_DIR/CMakeLists.txt"; then
    echo "" >> "$RPCS3_DIR/CMakeLists.txt"
    echo "add_subdirectory(rpcs3-vyper)" >> "$RPCS3_DIR/CMakeLists.txt"
fi

if [ ! -f "$BUILD_DIR/build.ninja" ]; then
    cmake -B "$BUILD_DIR" -S "$RPCS3_DIR" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=clang \
        -DCMAKE_CXX_COMPILER=clang++ \
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
        -DWITHOUT_QT=ON \
        -DUSE_SYSTEM_FFMPEG=ON \
        -DUSE_SYSTEM_CURL=ON \
        -DUSE_SYSTEM_LIBPNG=ON \
        -DUSE_SYSTEM_ZLIB=ON \
        -DVYPERDRIVE_INCLUDE_DIR="$VYPER_ROOT/src/vyperdrive/include"
fi

cmake --build "$BUILD_DIR" --target rpcs3_vyper -j"$(nproc)"

mkdir -p "$CORES_DIR"
cp "$BUILD_DIR/bin/rpcs3_vyper.so" "$CORES_DIR/"
echo "Installed $CORES_DIR/rpcs3_vyper.so"
