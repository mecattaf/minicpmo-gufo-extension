# Choose a voice for MiniCPM-o 5.5

The reference WAV and the Token2Wav cache affect different parts of speech.

| Input | Where it goes | When to select it |
| --- | --- | --- |
| `--voice` in chat or `--minicpmo-voice` on the server | The audio encoder embeds the WAV in the model's initial conversation context. This can affect what the model says and how it speaks. | When starting Gufo |
| `token2wav-gguf/prompt_cache.gguf` | The speech renderer uses a speaker vector and precomputed Conformer and diffusion states to turn audio codes into samples. | When loading the model weights |

Changing the WAV alone leaves the renderer on the same speaker template.
For a matched pair, prepare a cache from the same recording you pass to
Gufo. The cache contains voice information. Use recordings you have
permission to use and keep both files private. A matching pair cannot
guarantee speaker similarity.

For the [stock setup](models/README.md), use the supplied cache and the
example reference WAV. The stock cache has 302 prompt frames. Its frame
count alone cannot identify its source recording.

## Prepare a pair

Skip conversion if you already have a compatible five-step cache and its
reference WAV. Set `cache` and `voice` to their absolute paths and continue
with [the separate model directory](#select-the-cache).

The commands below use the public example recording from the
[pinned model assets](https://huggingface.co/openbmb/MiniCPM-o-5_5/tree/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/assets).
Run in Bash from the extension root with FFmpeg, the Hugging Face CLI,
Python 3.12 and a private working directory.
Keep the official [GGUF files](https://huggingface.co/openbmb/MiniCPM-o-5_5-gguf/tree/002d2dcc2976b2a8619b6ee9d8fd6e9898a9557b)
in their original location.

```bash
set -euo pipefail
umask 077
weights="$HOME/models/MiniCPM-o-5_5-gguf"
(cd "$weights" && sha256sum --check -) < models/fixtures.sha256
work=$(mktemp -d "$HOME/models/o5-preparation.XXXXXXXX")
voice="$work/reference.wav"
ffmpeg -v error -nostdin -n -i "$weights/assets/ref_audio_en.wav" \
  -ac 1 -ar 16000 -c:a pcm_s16le "$voice"
hf download openbmb/MiniCPM-o-5_5 \
  --revision 360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be \
  --include 'assets/token2wav_causal_vocoder/*' --local-dir "$work/source"
assets="$work/source/assets/token2wav_causal_vocoder"
(
  cd "$assets"
  printf '%s  SHA256SUMS\n' 750e6dc4d06aa57edb13ec611f303150dfb3037a682d085b5ec838387e53ab01 |
    sha256sum --check -
  sha256sum --check SHA256SUMS
)
```

Conversion requires the original [causal vocoder assets](https://huggingface.co/openbmb/MiniCPM-o-5_5/tree/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/assets/token2wav_causal_vocoder).
The reference package checks for `speech_tokenizer_v2_25hz.onnx`,
`campplus.onnx`, `flow.yaml`, `flow.pt`, `config.yaml`, `hift.pt` and
`hift_original.pt`. Keep all seven files together. The
[upstream checksum list](https://huggingface.co/openbmb/MiniCPM-o-5_5/resolve/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/assets/token2wav_causal_vocoder/SHA256SUMS)
covers all seven. Check it before loading model or configuration files.

Point `omni` at a complete source tree of
[OpenBMB's pinned converter](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/convert/convert_o5_t2w.py),
including its `gguf-py` directory. This example unpacks
[minicpmo-utils 2.0.7](https://pypi.org/project/minicpmo-utils/2.0.7/#files)
and imports its `stepaudio2` and `s3tokenizer` sources directly. The
preparation run used Python 3.12 and matching CPU builds of PyTorch and
torchaudio 2.8.0. Keep this environment separate from Gufo. The version
limits on NumPy, setuptools and ruamel.yaml preserve compatibility with
the audio and YAML loaders. The commands pin the main packages without
locking every transitive dependency.

```bash
omni=/absolute/path/to/llama.cpp-omni-de250a94fbeb31711891e702b12963002bf676a7
ref="$work/reference"
utils="$ref/extras/minicpmo-utils"
mkdir -p "$utils"
curl -fL -o "$work/utils.tar.gz" \
  https://files.pythonhosted.org/packages/db/14/929b56f7a63feeec81465be82a721d90103589895dc901cd3643cf76cb89/minicpmo_utils-2.0.7.tar.gz
printf '%s  %s\n' 74034752c68c6d0b7c52166c72347cadcb7ec44d7291842b048b84c51eaa03c3 \
  "$work/utils.tar.gz" | sha256sum --check -
tar -xzf "$work/utils.tar.gz" --strip-components=1 -C "$utils"
python3.12 -m venv "$work/venv"
python="$work/venv/bin/python"
"$python" -m pip install --index-url https://download.pytorch.org/whl/cpu \
  torch==2.8.0 torchaudio==2.8.0
"$python" -m pip install 'numpy<2' 'setuptools<81' 'ruamel.yaml<0.19' \
  onnxruntime==1.21.0 onnx==1.24.0 hyperpyyaml==1.2.3 einops==0.8.1 \
  scipy==1.17.1 soundfile==0.14.0 librosa==0.9.0 transformers==5.27.1 \
  pyyaml requests tqdm
"$python" -m pip check
```

Use the converter's `write_prompt` helper to write only the cache. Set
**five steps** in both the reference model and the writer. Both default
to ten. The converter's full CLI also rewrites encoder, flow and vocoder
files. Keep the four verified GGUF companions from the release.

```bash
mkdir "$work/generated"
cache="$work/generated/prompt_cache.gguf"
"$python" -I - "$omni" "$utils" "$assets" "$voice" "$cache" <<'PY'
from pathlib import Path
import sys
import torch

omni, utils, assets, wav, output = map(Path, sys.argv[1:])
sys.path[:0] = [str(omni / "tools/omni/convert"), str(utils / "src")]
from convert_o5_t2w import write_prompt
from stepaudio2.token2wav import Token2wav

torch.manual_seed(42)
model = Token2wav(assets, float16=False, n_timesteps=5, device="cpu")
state, _ = model.set_stream_cache(wav)
_, _, speaker, _, _ = model.cache[str(wav)]
write_prompt(output, state, speaker, steps=5)
PY
test -s "$cache"
```

## Select the cache

Use an independent directory per voice. This example links the large
weights and copies only the private pair. The existing model directory and
its checksums stay intact. Set `weights`, `voice` and `cache` as above.
Choose `Q8_0` instead of `Q4_K_M` to use the other decoder.

```bash
set -euo pipefail
umask 077
quant=Q4_K_M
root=$(mktemp -d "$HOME/models/o5-voice.XXXXXXXX")
decoder="MiniCPM-o-5_5-$quant.gguf"
ln -s "$weights/$decoder" "$root/$decoder"
for dir in audio tts vision; do
  if test -d "$weights/$dir"; then ln -s "$weights/$dir" "$root/$dir"; fi
done
mkdir "$root/token2wav-gguf"
for file in encoder.gguf flow_extra.gguf flow_matching.gguf causal_hift.gguf; do
  ln -s "$weights/token2wav-gguf/$file" "$root/token2wav-gguf/$file"
done
install -m 600 "$cache" "$root/token2wav-gguf/prompt_cache.gguf"
install -m 600 "$voice" "$root/reference.wav"
(
  cd "$root"
  sha256sum reference.wav token2wav-gguf/prompt_cache.gguf > SHA256SUMS
  sha256sum --check SHA256SUMS
)
model="$root/$decoder"
voice="$root/reference.wav"
export OMNI_O5_REQUIRE_PROMPT_CACHE=1
```

The private `SHA256SUMS` records this particular pair. Keep it beside the
files and check it again before reusing them. It cannot certify who spoke
or whether the generated voice sounds similar.

Use the **linked model path**. Resolving the decoder link with `realpath`
would select the original directory. Strict cache mode disables fallback
to a local prompt bundle. Launch one of the following with the
[packaged Gufo](README.md#install).

```bash
gufo speak --mode chat --model "$model" --voice "$voice" --context 8192 \
  --audio "$weights/assets/user_audio.wav" --output "$root/answer.wav" --format json
```

```bash
gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --context 8192 --host 127.0.0.1 --port 19067
```

The server shares the loaded speaker template across connections. Start
a new process to change the pair. A client cannot switch voices in
`session.update`. For an external renderer, request text before sending
input and wait for `session.updated`.

```json
{"type":"session.update","session":{"output_modalities":["text"]}}
```

Consume `response.output_text.delta` and handle cancellation in your
player. Text mode skips native synthesis. The server still loads the voice
assets and conditions the model on the WAV. See [the realtime contract](REALTIME.md).

## Check cache compatibility

The [provider check](src/minicpmo_speak.cpp) requires architecture
`t2w_prompt_cache` and five F32 tensors. In GGUF dimension order, with
trailing singleton axes optional, the expected shapes are

| Tensor under `prompt_cache.` | Dimensions |
| --- | --- |
| `spk_cb` | 192 × 1 |
| `conformer_cnn_cache` | 512 × 6 × 1 |
| `conformer_att_cache` | 128 × F × 8 × 10 |
| `estimator_cnn_cache` | 1024 × 2 × 80 × 2 |
| `estimator_att_cache` | 128 × F × 640 × 2 |

Both attention tensors must have the same positive even frame count F.
These checks follow the [native O5 loader](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/token2wav/token2wav-impl.cpp#L8619-L8637).
Older extension builds required exactly 302 frames. The
[shared loader](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L6363-L6389)
loads the template alongside the weights. The
[initial audio prefill](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L14862-L14947)
reads the WAV separately. The [metadata regression](tests/prompt_cache.py)
checks provider acceptance and rejection without generating speech.

## Does changing the WAV change the speaker?

Treat the pair as the voice. We compared the stock setup with two
different references, one synthetic. Each alternate reference used
both the stock cache and a five-step cache generated from that WAV.
Two fixed sentences with tools on and off gave 20 Q4_K_M renders.
All 20 assistant transcripts matched. Tool proposals were recorded and
never executed. Two additional text controls produced no audio.

With the reference held fixed, the matching cache improved similarity
to the intended speaker in all eight paired comparisons on two speaker
encoders. A WAV alone left the renderer strongly influenced by the stock
template. This is a small, automated test on Q4. We have no listener
ratings and have not qualified custom identities on Q8. The private
recordings, caches and embeddings are excluded.

Use [voice_replay.py](bench/voice_replay.py) to repeat the comparison
on a dedicated server. Restart with each WAV and cache pair and choose
a fresh, private output directory. Compare matched words against a
separate reference clip. Listen blind as well as measuring embeddings.
