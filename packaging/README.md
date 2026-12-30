# Building with the Gufo SDK

The default Nix package follows Gufo's external module layout. It uses
the release SDK, the in-tree extension module store and a private
`GUFO_EXTENSIONS_DIR`. The two official models and their components are
declared in [extension.json](../extension.json) and pinned in
[models.lock.json](../models.lock.json). The provider probe validates
metadata and tensor layouts without loading the GPU. Use the SHA-256
manifest to validate contents on disk.

For a development build, start in a scratch directory with these siblings.

| Directory | Source | Revision |
| --- | --- | --- |
| ext | This repository | Current checkout |
| gufo | gufo-org/gufo | 3b440f2445c2901626220821dc0f0ebb7b6a52c1 |
| omni | OpenBMB/llama.cpp-omni | de250a94fbeb31711891e702b12963002bf676a7 |

Use a clean Gufo checkout for the kernels. The native adapter compiles
against libomni in C++17 and presents a small separate interface to the
Gufo module. Leave the build and prefix directories in place after install.

```bash
git -C omni apply ../ext/packaging/{igpu,gufo-qwen4,diagnostics,tts-head}.patch
nix develop --accept-flake-config ./gufo#llama-cpp-reference -c bash ext/packaging/configure.sh
nix develop --accept-flake-config ./gufo#llama-cpp-reference -c bash -ec '
  cmake -S ext/native -B native-build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DOMNI_SOURCE_DIR="$PWD/omni" -DOMNI_BUILD_DIR="$PWD/build" \
    -DCMAKE_INSTALL_PREFIX="$PWD/prefix" -DCMAKE_INSTALL_LIBDIR=lib
  cmake --build native-build
  cmake --install native-build
'
```

Set `sdk` to the host SDK. For v0.45.0 with WebSocket support, apply
`gufo-0.45-duplex.patch` to a separate checkout named `host`. For main
at a8c1d609d851319c1dbd41399612dcf8fe084685 use `gufo-main-duplex.patch`.
Build the SDK in that checkout.

```bash
git -C host apply ../ext/packaging/gufo-0.45-duplex.patch
nix build --accept-flake-config ./host#release-sdk -o sdk
export CMAKE_PREFIX_PATH="$PWD/prefix:$PWD/prefix/lib64/cmake/MiniCPMO"
export GUFO_EXTENSIONS_DIR="$PWD/modules"
sdk/bin/gufo extension install "$PWD/ext" --yes
sdk/bin/gufo diagnose --section extensions --json
```

To use an unmodified v0.45.0 SDK for CLI only, skip the host patch.
In a disposable copy of the extension run
`git -C ext apply -R packaging/enable-realtime.patch` before installation.
This removes the socket registration and its flag, excludes its translation
unit and uses API 0.3.138. Both transports use the native duplex engine.

## Kernel selection

OpenBMB reports the architecture as qwen35moe. The 256 experts, eight
active routes and 2048 × 512 matrices match specific Gufo Qwen4 kernels.
[gufo-qwen4.patch](gufo-qwen4.patch) links the pinned
`src/families/qwen/qwen4exp_mmq` HIP target into the GGML backend.
It selects the single-token fused SwiGLU gate/up and down paths only for
matching buffers, types, operations and dimensions on gfx1151. Other
operations, including wider prefills, keep GGML dispatch. The first use
of each path logs a marker. Set `MCPMO_DISABLE_GUFO_MMQ=1` before launch
to compare against ordinary GGML in the same build.

[igpu.patch](igpu.patch) lets the audio stack select ROCm integrated
devices. [diagnostics.patch](diagnostics.patch) keeps engine timestamps
on stderr for machine-readable Gufo output. Neither changes model weights.
The native session uses the upstream `Token2Wav::set_cuda_graphs(false)`
setting for speech on HIP. Set `MCPMO_T2W_GRAPHS=1` to restore the
upstream setting for a [comparison](../bench/README.md#fifth-speech-chunk).

## Tests

With Gufo testing enabled, include the extension via
`-DGUFO_EXTENSION_DIRS=/absolute/path/to/ext` and the CMake prefix above.
Build `minicpmo_duplex_test`, then run `ctest -R '^minicpmo[.]duplex$'`
from the build tree. Its deterministic transport fixture checks partial
input, listening, continuation, PCM and timing records without weights.
[GPU replay](../bench/README.md) exercises the actual models separately.

## Speech output projection

The O5 talker repeatedly maps 768 hidden values to 6,562 speech logits.
[tts-head.patch](tts-head.patch) uses the upstream packed F16 layout on
x86-64 with AVX-512F, processing 128 rows together. Each lane preserves
the scalar multiplication and addition order. The upstream cancellation
probe checks for unintended fusion. A CPU without the instructions, an
unsupported layout or a failed arithmetic probe keeps the dense path.

The Nix build runs `head_exact` and `head_scalar` on CPU, comparing all
rows of both weight layouts, including the final 34 rows. Look for
`AVX-512 speech output head active` in stderr on Strix. Set
`MCPMO_DISABLE_AVX512_HEAD=1` before loading the model to force the
scalar path. The Gufo HIP kernels still run in either case.

The server uses OpenBMB's [shared weight API](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.h).
It preloads the first conversation and creates each subsequent context
from the same weights. Per-conversation KV, audio caches, sampling state
and worker threads are destroyed on disconnect. Keep the configured
weights and voice files available for the lifetime of the server.
