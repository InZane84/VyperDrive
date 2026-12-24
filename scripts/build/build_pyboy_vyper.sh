#!/usr/bin/env bash
# SPDX-License-Identifier: MIT

set -euo pipefail

VYPER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PARENT_DIR="$(dirname "$VYPER_ROOT")"


# TODO: Pin UPSTREAM_REV="<commit-sha>" (and checkout that commit after cloning/fetching)
# once upstream changes stabilize so builds remain reproducible and insulated from
# breaking upstream commits.
PYBOY_FORK_URL="${PYBOY_FORK_URL:-https://github.com/InZane84/PyBoy.git}"
CACHE_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/vyperdrive/pyboy_build"
CORES_DIR="$HOME/.local/share/vyperdrive/cores"
RUNTIME_DIR="$HOME/.local/share/vyperdrive/system/pyboy/runtime"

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

# 1. Ensure cython and setuptools are installed in VyperDrive's uv dev environment
if command -v uv >/dev/null 2>&1; then
    if ! uv run --project "$VYPER_ROOT" python -c "import Cython" >/dev/null 2>&1; then
        echo "Adding cython to VyperDrive uv dev dependencies..."
        "${PROXY_CMD[@]}" uv add --project "$VYPER_ROOT" --dev cython
    fi
    if ! uv run --project "$VYPER_ROOT" python -c "import setuptools" >/dev/null 2>&1; then
        echo "Adding setuptools to VyperDrive uv dev dependencies..."
        "${PROXY_CMD[@]}" uv add --project "$VYPER_ROOT" --dev setuptools
    fi
fi

# 2. Resolve or clone your PyBoy fork
if [ -z "${PYBOY_DIR:-}" ]; then
    if [ -d "$HOME/softdevel/PyBoy" ]; then
        PYBOY_DIR="$HOME/softdevel/PyBoy"
    else
        PYBOY_DIR="$PARENT_DIR/PyBoy"
    fi
fi

if [ ! -d "$PYBOY_DIR/.git" ]; then
    echo "Cloning PyBoy fork into $PYBOY_DIR..."
    mkdir -p "$(dirname "$PYBOY_DIR")"
    "${PROXY_CMD[@]}" git clone --depth 1 "$PYBOY_FORK_URL" "$PYBOY_DIR"
fi

# 3. Resolve the exact Python interpreter (uv venv first, system python3 fallback)
if command -v uv >/dev/null 2>&1; then
    PY_EXE="$(uv run --project "$VYPER_ROOT" which python)"
else
    PY_EXE="$(command -v python3)"
fi

# 4. Compile PyBoy's Cython extensions into system/pyboy/runtime (keeps cores/ clean)
mkdir -p "$CACHE_ROOT" "$CORES_DIR" "$(dirname "$RUNTIME_DIR")"
rm -rf "$CORES_DIR/pyboy_runtime" "$RUNTIME_DIR" "$CACHE_ROOT/pyboy_ext" "$CACHE_ROOT/cmake-build"
mkdir -p "$RUNTIME_DIR" "$CACHE_ROOT/pyboy_ext"

(
    cd "$PYBOY_DIR"
    find pyboy -type f \( -name "*.c" -o -name "*.so" \) -delete && rm -rf build
    "$PY_EXE" setup.py build_py --build-lib "$CACHE_ROOT/pyboy_ext" build_ext --force --build-lib "$CACHE_ROOT/pyboy_ext"
)
cp -r "$CACHE_ROOT/pyboy_ext/pyboy" "$RUNTIME_DIR/pyboy"

# 5. Build pyboy_vyper.so matched to the exact same Python version
BUILD_DIR="$CACHE_ROOT/cmake-build"
cmake -B "$BUILD_DIR" -S "$VYPER_ROOT/src/vyperdrive/bridges/pyboy" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_COMPILER=clang++ \
    -DPython3_EXECUTABLE="$PY_EXE" \
    -DVYPERDRIVE_INCLUDE_DIR="$VYPER_ROOT/src/vyperdrive/include"

cmake --build "$BUILD_DIR" -j"$(nproc)"
cp "$BUILD_DIR/pyboy_vyper.so" "$CORES_DIR/pyboy_vyper.so"

echo "Installed $CORES_DIR/pyboy_vyper.so (Python: $("$PY_EXE" --version))"
