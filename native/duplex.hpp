#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace mcpmo {

struct Config {
    std::string llm;       // Full GGUF path, sibling audio/, tts/, token2wav-gguf/ directories
    std::string voice;     // Reference WAV
    int context = 8192;
    int gpu_layers = 999;
    bool vision = false;
    std::string system;
    std::uint32_t seed = 42;
    int startup_listen = 3;
    std::optional<float> speak_threshold; // absent: sample the native decision token
};

struct Unit {
    bool speak = false;
    bool final = false;
    std::string text;
    std::vector<float> pcm; // Mono, 24000 Hz
    int generated_tokens = 0; // LLM single-token evaluations, including control tokens
    int prefill_tokens = 0;   // LLM multi-token evaluations, including embeddings
    int tts_input_tokens = 0; // Spoken tokens passed to the talker, including turn terminator
    int n_past = 0; // Live context position after this unit
    double prefill_ms = 0, decode_ms = 0; // Native llama_perf_context deltas
    double decision_ms = 0; // Frame submission through LLM result
    double total_ms = 0; // Wall time through voice output
};

// A runner may share weights across consecutive conversations. The KV cache,
// prompt, audio state and workers always belong to one Duplex instance.
class Model {
public:
    explicit Model(const Config &config);
private:
    friend class Duplex;
    struct Impl;
    std::shared_ptr<const Impl> impl_;
};

// One caller per conversation. Throws std::runtime_error on initialization or unit failure.
class Duplex {
public:
    explicit Duplex(const Config &config);
    explicit Duplex(const Model &model);
    ~Duplex();
    Unit step(const float *pcm, std::size_t count,
              const std::vector<std::uint8_t> &encoded_image = {}); // 16000 mono samples
    bool cut_reply();
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace mcpmo
