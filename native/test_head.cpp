// The O5 speech head is 6562 x 768. Exercise both GGUF layouts and a partial
// final tile, with the same compiler and flags as the packaged native library.
#include "tts-head.h"
#include <cstring>
#include <random>
#include <stdexcept>
#include <vector>

int main() {
    constexpr int rows = 6562, width = 768;
    std::mt19937 gen(42);
    std::uniform_real_distribution<float> next(-2.0f, 2.0f);
    std::vector<float> dense(rows * width), hidden(width), expected(rows), actual(rows);
    std::vector<ggml_fp16_t> half(dense.size()), src(dense.size());
    for (auto &x : dense) x = next(gen);
    ggml_fp32_to_fp16_row(dense.data(), half.data(), half.size());
    ggml_fp16_to_fp32_row(half.data(), dense.data(), half.size());
    for (bool transposed : {false, true}) {
        for (int r = 0; r < rows; ++r) {
            for (int k = 0; k < width; ++k) {
                src[transposed ? k * rows + r : r * width + k] = half[r * width + k];
            }
        }
        tts_output_head head;
        if (!head.pack_f16(src.data(), rows, width, transposed)) {
#ifdef OMNI_HEAD_AVX512
            if (__builtin_cpu_supports("avx512f") && !std::getenv("MCPMO_DISABLE_AVX512_HEAD"))
                throw std::runtime_error("expected AVX-512 head on this build");
#endif
            head.set_dense(dense);
        }
        for (int i = 0; i < 8; ++i) {
            for (auto &x : hidden) x = next(gen);
            tts_head_logits(dense.data(), hidden.data(), expected.data(), rows, width);
            head.project(hidden.data(), actual.data(), rows, width);
            if (std::memcmp(expected.data(), actual.data(), rows * sizeof(float)))
                throw std::runtime_error("speech logits differ from scalar reference");
        }
    }
}
