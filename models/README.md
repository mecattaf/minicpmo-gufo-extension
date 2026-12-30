# MiniCPM-o 5.5 duplex files

Use the standard [OpenBMB GGUF release](https://huggingface.co/openbmb/MiniCPM-o-5_5-gguf/tree/002d2dcc2976b2a8619b6ee9d8fd6e9898a9557b).
Q4_K_M needs 22.97 GiB on disk including the nine shared files. Q8_0 needs
37.63 GiB. Both together take 57.34 GiB. Leave the audio, vision, TTS and
`token2wav-gguf` directories beside the language model. The latter includes
the prompt cache for five-step synthesis.

The [Gufo model lock](../models.lock.json) covers the speech path. The
standalone manifest here also pins the optional 1.03 GiB vision encoder for
testing with images. Both use the same release and speech weights.

Run from this directory in Bash with the [Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/guides/cli#hf-download).
Choose a persistent directory outside the checkout with enough free space.
The example downloads the optional vision encoder along with the speech
components. The manifests contain the pinned repositories' LFS SHA-256 digests.

```bash
dest="$HOME/models/MiniCPM-o-5_5-gguf"
quant=Q4_K_M
model="MiniCPM-o-5_5-$quant.gguf"
mapfile -t shared < <(awk 'index($2, "/") {print $2}' weights.sha256)
hf download openbmb/MiniCPM-o-5_5-gguf "$model" "${shared[@]}" \
  --revision 002d2dcc2976b2a8619b6ee9d8fd6e9898a9557b --local-dir "$dest"
awk -v model="$model" '$2 == model || index($2, "/")' weights.sha256 |
  (cd "$dest" && sha256sum --check -)
```

For the comparison, repeat with `quant=Q8_0` and the same destination.
Check both sets together with `(cd "$dest" && sha256sum --check -) < weights.sha256`.

## Speech fixtures

[OpenBMB's example audio](https://huggingface.co/openbmb/MiniCPM-o-5_5/tree/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/assets)
includes a 6.016-second user utterance at 16 kHz and a separate English
reference voice at 48 kHz. Both are mono PCM16. For a 16 kHz input path,
resample the reference once and keep the original for verification.

```bash
hf download openbmb/MiniCPM-o-5_5 assets/ref_audio_en.wav assets/user_audio.wav \
  --revision 360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be --local-dir "$dest"
(cd "$dest" && sha256sum --check -) < fixtures.sha256
ffmpeg -v error -nostdin -n -i "$dest/assets/ref_audio_en.wav" \
  -ar 16000 -ac 1 -c:a pcm_s16le "$dest/assets/ref_audio_en_16k.wav"
```

Return to the extension root with `cd ..` and use the same path for
`weights` in the [launch examples](../README.md#install).

For a different speaker, [prepare a matching five-step template](../VOICE.md)
in a separate directory. Keep the vendor GGUFs unchanged.
