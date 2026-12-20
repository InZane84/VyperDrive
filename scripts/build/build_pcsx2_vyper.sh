#!/usr/bin/env bash
set -euo pipefail

VYPER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PARENT_DIR="$(dirname "$VYPER_ROOT")"
REPO_NAME="$(basename "$VYPER_ROOT")"

# Guard: normalize repo folder name to lowercase 'vyperdrive' if cloned as 'VyperDrive'
if [ "${REPO_NAME,,}" = "vyperdrive" ] && [ "$REPO_NAME" != "vyperdrive" ] && [ ! -e "$PARENT_DIR/vyperdrive" ]; then
    mv "$VYPER_ROOT" "$PARENT_DIR/vyperdrive"
    VYPER_ROOT="$PARENT_DIR/vyperdrive"
    echo "Renamed repository directory to $VYPER_ROOT"
fi

PCSX2_FORK_URL="${PCSX2_FORK_URL:-https://github.com/InZane84/pcsx2.git}"

PROXY_CMD=()
if [ "${TUNNEL:-${_TUNNEL:-false}}" = "true" ] || [ "${TUNNEL:-${_TUNNEL:-0}}" = "1" ]; then
    if command -v proxychains >/dev/null 2>&1; then
        PROXY_CMD=(proxychains -q)
    elif command -v proxychains4 >/dev/null 2>&1; then
        PROXY_CMD=(proxychains4 -q)
    else
        echo "Warning: TUNNEL=true set, but neither proxychains nor proxychains4 was found." >&2
    fi
fi

if [ -z "${PCSX2_DIR:-}" ]; then
    if [ -d "/home/inzane84/softdevel/pcsx2" ]; then
        PCSX2_DIR="/home/inzane84/softdevel/pcsx2"
    else
        PCSX2_DIR="$PARENT_DIR/pcsx2"
    fi
fi

if [ ! -d "$PCSX2_DIR/.git" ]; then
    echo "Cloning PCSX2 fork into $PCSX2_DIR..."
    "${PROXY_CMD[@]}" git clone --depth 1 "$PCSX2_FORK_URL" "$PCSX2_DIR"
fi

BUILD_DIR="$PCSX2_DIR/build-vyper"
CORES_DIR="$HOME/.local/share/vyperdrive/cores"
RES_DIR="$HOME/.local/share/vyperdrive/system/pcsx2/resources"

# Ensure symlink and local git exclude exist
if [ -d "$PCSX2_DIR/.git" ]; then
    echo "Updating PCSX2 git submodules..."
    git -C "$PCSX2_DIR" submodule update --init --recursive
fi

if [ ! -L "$PCSX2_DIR/pcsx2-vyper" ]; then
    ln -s "$VYPER_ROOT/src/vyperdrive/bridges/pcsx2" "$PCSX2_DIR/pcsx2-vyper"
fi
if [ -d "$PCSX2_DIR/.git/info" ]; then
    grep -qxF "pcsx2-vyper" "$PCSX2_DIR/.git/info/exclude" 2>/dev/null || echo "pcsx2-vyper" >> "$PCSX2_DIR/.git/info/exclude"
    grep -qxF "build-vyper/" "$PCSX2_DIR/.git/info/exclude" 2>/dev/null || echo "build-vyper/" >> "$PCSX2_DIR/.git/info/exclude"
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
        -DUSE_SYSTEM_LIBS=OFF \
        -DVYPERDRIVE_INCLUDE_DIR="$VYPER_ROOT/src/vyperdrive/include"
fi

cmake --build "$BUILD_DIR" --target pcsx2_vyper -j"$(nproc)"

mkdir -p "$CORES_DIR" "$RES_DIR"
cp "$BUILD_DIR/bin/pcsx2_vyper.so" "$CORES_DIR/"
if [ -z "$(ls -A "$RES_DIR" 2>/dev/null)" ] && [ -d "$PCSX2_DIR/bin/resources" ]; then
    cp -r "$PCSX2_DIR/bin/resources/"* "$RES_DIR/"
fi

echo "Installed $CORES_DIR/pcsx2_vyper.so"
