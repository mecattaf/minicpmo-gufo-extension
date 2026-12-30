# Reply rollback parity

Run on the model host with the native flake output built from this checkout.
Use the same model, reference WAV and library for both runs. The probe sends
only typed prompts over zero-valued 16 kHz PCM. It uses no microphone or socket.

```bash
# Set prefix to the built .#minicpmo-duplex output.
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -I"$prefix/include" \
  bench/cut/probe.cpp -L"$prefix/lib" -Wl,-rpath,"$prefix/lib" \
  -lminicpmo_duplex -o /tmp/cut-probe
python3 bench/cut/check.py /tmp/cut-pair --run /tmp/cut-probe "$model" "$voice"
```

The checker starts a fresh process for each setting of `MCPMO_DEVICE_SNAPSHOT`.
It verifies the profiler reports the selected path, including a smaller host
buffer for device snapshots. Rerun the comparison with just the directory
argument. Each trace records frame order, decisions, turn boundaries, KV
positions, token counts, text and unquantized float32 PCM. Host and device
must match byte for byte within each scenario.

The first conversation discards two replies before playback. The test rejects
an empty cut, a cut while audio is pending, a mismatched or duplicate audio
completion, stale sequence numbers, short PCM and double cuts. A second
conversation forces LISTEN through the same proposal frames and must reach
identical logical and occupied context positions at both checkpoints. Both
then receive the same math prompt. Inspect the reported words. “Mentions four”
is a content diagnostic separate from numerical parity.

Native rollback resets the microphone encoder and does not rewind the Talker’s
random generator. For this reason comparing rollback with forced listening
only checks positions and recovery, while host versus device compares exact
outputs. No assertion is made about rollback of partially played speech.

## CPU check for the Gufo cancellation callback

[response.cpp](response.cpp) drives the provider with a fake inference
engine. Its first speaking unit returns text and no samples. The next
contains a correction. Cancelling during that second unit must drain the
audio callback and preserve the correction. Cancelling the first unit of
a fresh reply can still use the snapshot.

Use a patched Gufo source checkout and its CPU test build with this
extension selected. Build the `minicpmo_duplex_test` target first for
the shared support libraries. These Linux commands run from the extension
root. Set `gufo` and `build` to the absolute source and build directories.

```bash
"${CXX:-c++}" -std=c++20 -O1 -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -Inative -I"$gufo" -I"$gufo/include" -I"$build/extensions/gufo" \
  -I"$build/src/ext/public-include" bench/cut/response.cpp \
  "$build/libgufo_core.a" "$build/src/platform/ffi/rust_bundle/cargo/checked/libgufo_rust.a" \
  -lopus -lpthread -ldl -lm -o /tmp/minicpmo-response-test
/tmp/minicpmo-response-test
```

The test uses Gufo's real resampler. The linker discards unused registration
code. It requires no weights, GPU, microphone or network.
