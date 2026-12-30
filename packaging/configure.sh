#!/usr/bin/env bash
# Run in the Gufo 0.45 llama-cpp-reference development shell, from a scratch directory.
set -euo pipefail
cmake -S "${OMNI_SOURCE_DIR:-omni}" -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_STANDARD=17 \
  -DGGML_HIP=ON -DCMAKE_HIP_ARCHITECTURES=gfx1151 \
  -DCMAKE_HIP_COMPILER="$HIP_CLANG_PATH/clang++" \
  -DCMAKE_HIP_FLAGS="--rocm-path=$HIP_PATH -mllvm --amdgpu-unroll-threshold-local=600" \
  -DGUFO_SOURCE_DIR="${GUFO_SOURCE_DIR:-$PWD/gufo}" -DGGML_NATIVE=${GGML_NATIVE:-ON} -DGGML_BACKEND_DL=OFF -DGGML_CPU_ALL_VARIANTS=OFF \
  -DLLAMA_BUILD_COMMON=ON -DLLAMA_BUILD_TOOLS=ON -DLLAMA_BUILD_SERVER=OFF \
  -DLLAMA_BUILD_APP=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF \
  -DLLAMA_OPENSSL=OFF -DBUILD_SHARED_LIBS=ON -DLLAMA_BUILD_COMMIT=de250a94 \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
cmake --build build --parallel "${JOBS:-12}" --target omni
