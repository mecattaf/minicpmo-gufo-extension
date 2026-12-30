# Third-party notices

This extension links to the [Gufo 0.45 extension SDK](https://github.com/gufo-org/gufo/tree/v0.45.0).
The separately built native adapter links to [OpenBMB/llama.cpp-omni](https://github.com/OpenBMB/llama.cpp-omni/tree/de250a94fbeb31711891e702b12963002bf676a7).
See its [dependency notices](https://github.com/OpenBMB/llama.cpp-omni/tree/de250a94fbeb31711891e702b12963002bf676a7/licenses) and license below.

[OpenBMB's MiniCPM-o 5.5](https://huggingface.co/openbmb/MiniCPM-o-5_5) and
[GGUF model repository](https://huggingface.co/openbmb/MiniCPM-o-5_5-gguf)
list Apache-2.0. Obtain the model and example recordings separately.
Use a voice you have permission to use.

## llama.cpp-omni

MIT License

Copyright (c) 2023-2026 The ggml authors
Copyright (c) 2026 tc-mb

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Gufo and its Qwen4 kernels

The [quantized HIP tier](https://github.com/gufo-org/gufo/tree/v0.45.0/src/families/qwen/qwen4exp_mmq)
incorporates llama.cpp / ggml at 5c0e9468378eba6bf3cc1989ff5d62fbbe4d9e3a.
The ggml authors' MIT notice above also covers these kernels.

MIT License

Copyright (c) 2026 gufo contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Optional graph experiment

[early-capture.patch](bench/early-capture.patch) adapts the graph warmup
change by Luna in [Amperthorpe/llama-omni-strix](https://github.com/Amperthorpe/llama-omni-strix/commit/7a1814bc291e00b3d37ab41293af5c2180f146f1).
It uses the same [MIT license](https://github.com/Amperthorpe/llama-omni-strix/blob/7a1814bc291e00b3d37ab41293af5c2180f146f1/LICENSE)
reproduced under llama.cpp-omni above. The package does not apply this experiment.
