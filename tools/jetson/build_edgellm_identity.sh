#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# Build TensorRT Edge-LLM on the Jetson with edgellm_identity.cpp added as an
# example. Two layouts:
#
#   * v0.12.1 on JetPack 7.2.1 (3.385.D; CUDA 13.2, TensorRT 10.16): examples
#     live in examples/cpp, CuTe DSL is required (the tree carries the sm_87
#     prebuilt), no patch.
#   * v0.9.1 on JetPack 6.2.1 (3.78 amendment 3; CUDA 12.6, TensorRT 10.3):
#     examples/llm, patch_edgellm_trt103.py, CuTe DSL off (Blackwell-only
#     there, Edge-LLM issue #183).
#
#   bash tools/jetson/build_edgellm_identity.sh ~/bench-385D/ell121
#
# The tree is a clone of NVIDIA/TensorRT-Edge-LLM at its tag, with submodules.
# The layout is read from the tree (examples/cpp), not passed in.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)/edgellm_identity.cpp"
TREE="$(cd "${1:?usage: build_edgellm_identity.sh <edge-llm tree>}" && pwd)"   # absolute: used after the cd
cd "$TREE"
if [ -d examples/cpp ]; then
  cp "$SRC" examples/cpp/edgellm_identity.cpp
  # Linked as llm_stream is: Core plus the application support, with the
  # device symbols resolved at link (Core is built with separable compilation).
  if ! grep -q "edgellm_identity PROPERTIES CUDA_RESOLVE_DEVICE_SYMBOLS" examples/cpp/CMakeLists.txt; then
    sed -i '/vision-picar 3.385.D/,$d' examples/cpp/CMakeLists.txt
    printf '\n# vision-picar 3.385.D\nedgellm_add_cpp_application(edgellm_identity TensorRTEdgeLLM::Core edgellmApplicationSupport)\nset_target_properties(edgellm_identity PROPERTIES CUDA_RESOLVE_DEVICE_SYMBOLS ON)\ntarget_compile_definitions(edgellm_identity PRIVATE EDGELLM_OWN_SEVERITY=1)\n' \
      >> examples/cpp/CMakeLists.txt
  fi
  CUDA="${CUDA_CTK_VERSION:-13.2}"; CUTE=(-DENABLE_CUTE_DSL=ALL)
  # JetPack 7.2's CUDA lives under targets/sbsa-linux; the plugin's link names
  # -lcudart -lcudadevrt with no -L for it (3.385.D's first build stopped there).
  L=/usr/local/cuda/targets/sbsa-linux/lib
  [ -d "$L" ] && export LIBRARY_PATH="$L${LIBRARY_PATH:+:$LIBRARY_PATH}"
else
  cp "$SRC" examples/llm/edgellm_identity.cpp
  python3 "$(dirname "$SRC")/patch_edgellm_trt103.py" "$TREE"
  if ! grep -q edgellm_identity examples/llm/CMakeLists.txt; then
    cat >> examples/llm/CMakeLists.txt <<'CMAKE'

# vision-picar 3.78 amendment 3
add_executable(edgellm_identity edgellm_identity.cpp)
target_link_libraries(edgellm_identity PRIVATE edgellmCore exampleUtils commonLibraryExt)
target_include_directories(edgellm_identity PRIVATE ${COMMON_INCLUDE_DIRS} ${CMAKE_SOURCE_DIR}/examples/utils)
add_cross_build_link_options(edgellm_identity)
CMAKE
  fi
  CUDA="${CUDA_CTK_VERSION:-12.6}"; CUTE=()
fi
mkdir -p build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release -DTRT_PACKAGE_DIR=/usr \
  -DCMAKE_TOOLCHAIN_FILE=cmake/aarch64_linux_toolchain.cmake \
  -DEMBEDDED_TARGET=jetson-orin -DCUDA_CTK_VERSION="$CUDA" ${CUTE[@]+"${CUTE[@]}"}
make -j"${JOBS:-5}" NvInfer_edgellm_plugin llm_build visual_build edgellm_identity
# v0.12.1 puts the binaries elsewhere; link them where the service and the
# benches look (build/examples/llm/edgellm_identity, build/libNvInfer_edgellm_plugin.so).
if [ -d ../examples/cpp ]; then
  mkdir -p examples/llm
  for b in edgellm_identity llm_build visual_build; do
    f="$(find . -path ./examples/llm -prune -o -type f -name "$b" -perm -u+x -print | head -1)"
    [ -n "$f" ] && ln -sfn "$(readlink -f "$f")" "examples/llm/$b"
  done
  f="$(find . -path ./examples/llm -prune -o -type f -name "libNvInfer_edgellm_plugin.so*" -print | head -1)"
  [ -n "$f" ] && [ "$f" != ./libNvInfer_edgellm_plugin.so ] && ln -sfn "$(readlink -f "$f")" libNvInfer_edgellm_plugin.so
fi
find . -name libNvInfer_edgellm_plugin.so -o -type f \( -name llm_build -o -name visual_build -o -name edgellm_identity \) | xargs ls -la
