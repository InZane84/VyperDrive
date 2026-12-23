#!/usr/bin/env bash
# SPDX-License-Identifier: MIT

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

# TODO: Pin UPSTREAM_REV="<commit-sha>" (and checkout that commit after cloning/fetching)
# once upstream changes stabilize so builds remain reproducible and insulated from
# breaking upstream commits.
PCSX2_FORK_URL="${PCSX2_FORK_URL:-https://github.com/InZane84/pcsx2.git}"
DEFAULT_DEPS_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/vyperdrive/pcsx2_build_deps"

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

# Resolve PCSX2 source directory portably (env override -> $HOME/softdevel -> copley -> sibling dir)
if [ -z "${PCSX2_DIR:-}" ]; then
    if [ -d "$HOME/softdevel/pcsx2" ]; then
        PCSX2_DIR="$HOME/softdevel/pcsx2"

    else
        PCSX2_DIR="$PARENT_DIR/pcsx2"
    fi
fi

if [ ! -d "$PCSX2_DIR/.git" ]; then
    echo "Cloning PCSX2 fork into $PCSX2_DIR..."
    mkdir -p "$(dirname "$PCSX2_DIR")"
    "${PROXY_CMD[@]}" git clone --depth 1 "$PCSX2_FORK_URL" "$PCSX2_DIR"
fi

# Resolve portable persistent dependency cache (override with PCSX2_DEPS_CACHE)
DEPS_CACHE_ROOT="${PCSX2_DEPS_CACHE:-$DEFAULT_DEPS_CACHE}"

BUILD_DIR="$PCSX2_DIR/build-vyper"
DEPS_DIR="$DEPS_CACHE_ROOT/deps"
DEPS_STAMP="$DEPS_DIR/.built"
CORES_DIR="$HOME/.local/share/vyperdrive/cores"
RES_DIR="$HOME/.local/share/vyperdrive/system/pcsx2/resources"

# Keep compiler temp files (.s, .gch) off RAM-backed /tmp
mkdir -p "$DEPS_CACHE_ROOT/tmp"
export TMPDIR="$DEPS_CACHE_ROOT/tmp"

if [ -d "$PCSX2_DIR/.git" ]; then
    echo "Updating PCSX2 git submodules..."
    "${PROXY_CMD[@]}" git -C "$PCSX2_DIR" submodule update --init --recursive
fi

# Build PCSX2 dependencies only if not already completed
if [ "${1:-}" = "--rebuild-deps" ] || [ ! -f "$DEPS_STAMP" ] || [ ! -d "$DEPS_DIR/lib/cmake/KDDockWidgets-qt6" ]; then
    DEPS_SCRIPT=""
    for candidate in \
        "$PCSX2_DIR/.github/workflows/scripts/linux/build-dependencies.sh" \
        "$PCSX2_DIR/.github/workflows/scripts/linux/build-dependencies-qt.sh" \
        "$PCSX2_DIR/tools/build-dependencies.sh"; do
        if [ -f "$candidate" ]; then
            DEPS_SCRIPT="$candidate"
            break
        fi
    done

    if [ -z "$DEPS_SCRIPT" ]; then
        DEPS_SCRIPT="$(find "$PCSX2_DIR" -maxdepth 5 -name "*dependenc*.sh" | head -n 1 || true)"
    fi

    if [ -n "$DEPS_SCRIPT" ]; then
        echo "Building PCSX2 dependencies into $DEPS_DIR using $DEPS_SCRIPT..."
        mkdir -p "$DEPS_DIR"

                (
            # Running inside $DEPS_CACHE_ROOT reuses $DEPS_CACHE_ROOT/deps-build automatically
            cd "$DEPS_CACHE_ROOT"
            "${PROXY_CMD[@]}" bash "$DEPS_SCRIPT" "$DEPS_DIR"
        )
        touch "$DEPS_STAMP"
    else
        echo "Warning: Could not locate PCSX2 dependency build script; relying on system libraries." >&2
    fi
else
    echo "Dependencies already built ($DEPS_STAMP exists); skipping download and rebuild."
fi

# Ensure symlink and local git exclude exist
if [ ! -L "$PCSX2_DIR/pcsx2-vyper" ]; then
    ln -s "$VYPER_ROOT/src/vyperdrive/bridges/pcsx2" "$PCSX2_DIR/pcsx2-vyper"
fi
if [ -d "$PCSX2_DIR/.git/info" ]; then
    grep -qxF "pcsx2-vyper" "$PCSX2_DIR/.git/info/exclude" 2>/dev/null || echo "pcsx2-vyper" >> "$PCSX2_DIR/.git/info/exclude"
    grep -qxF "build-vyper/" "$PCSX2_DIR/.git/info/exclude" 2>/dev/null || echo "build-vyper/" >> "$PCSX2_DIR/.git/info/exclude"
    grep -qxF "deps/" "$PCSX2_DIR/.git/info/exclude" 2>/dev/null || echo "deps/" >> "$PCSX2_DIR/.git/info/exclude"
fi

# Configure if not already configured
if [ ! -f "$BUILD_DIR/build.ninja" ]; then
    CMAKE_PREFIX_ARG=()
    if [ -d "$DEPS_DIR" ]; then
        CMAKE_PREFIX_ARG=(-DCMAKE_PREFIX_PATH="$DEPS_DIR")
    fi

    cmake -B "$BUILD_DIR" -S "$PCSX2_DIR" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=clang \
        -DCMAKE_CXX_COMPILER=clang++ \
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
        -DENABLE_QT=OFF \
        -DENABLE_DISCORD_PRESENCE=OFF \
        -DUSE_SYSTEM_LIBS=ON \
        "${CMAKE_PREFIX_ARG[@]}" \
        -DVYPERDRIVE_INCLUDE_DIR="$VYPER_ROOT/src/vyperdrive/include"
fi

cmake --build "$BUILD_DIR" --target pcsx2_vyper -j"$(nproc)"

mkdir -p "$CORES_DIR" "$RES_DIR"
cp "$BUILD_DIR/bin/pcsx2_vyper.so" "$CORES_DIR/"
if [ -z "$(ls -A "$RES_DIR" 2>/dev/null)" ] && [ -d "$PCSX2_DIR/bin/resources" ]; then
    cp -r "$PCSX2_DIR/bin/resources/"* "$RES_DIR/"
fi

echo "Installed $CORES_DIR/pcsx2_vyper.so"
