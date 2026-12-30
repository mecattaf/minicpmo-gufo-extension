#!/usr/bin/env bash
set -euo pipefail
: "${OMNI_SOURCE_DIR:?set to pinned llama.cpp-omni checkout}"
: "${OMNI_RUNTIME_DIR:?set to matching native lib directory}"
src=$OMNI_SOURCE_DIR
here=$(dirname "$0")
native="$here/../../native"
build() {
    "${CXX:-c++}" -std=c++17 -O2 -pthread \
        -isystem "$src/tools/omni" -isystem "$src/common" -isystem "$src/include" \
        -isystem "$src/ggml/include" -isystem "$src/vendor" \
        "$@" -L"$OMNI_RUNTIME_DIR" -Wl,-rpath,"$OMNI_RUNTIME_DIR" \
        -lomni -lllama-common -lllama
}
if [[ ${1:-} == --adapter-test ]]; then
    build -I"$native" "$here/adapter_test.cpp" "$native/tools.cpp" -o fc-adapter-test
else
    build "$here/probe.cpp" -o fc-probe
fi
