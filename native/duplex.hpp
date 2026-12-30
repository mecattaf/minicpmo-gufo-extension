#pragma once

#include "tools.hpp"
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
    bool text_output = false; // Spoken text only. Still needs the voice assets.
    std::string system;
    std::uint32_t seed = 42;
    int startup_listen = 3;
    std::optional<float> tts_temperature; // native O5 speech-code sampler only
    std::optional<float> speak_threshold; // absent: sample the native decision token
};

// One serial request per second of audio. The optional image is identified
// independently so a late picture can never be attached to a later question.
struct Input {
    std::int64_t seq = 0; // 1-based. Zero selects the next unit automatically.
    std::string text;
    bool listen_only = false;
    bool stream_text = false; // Return early unless an input receipt requires PCM completion.
    bool interrupt = false; // Discard pending speech before observing this unit.
    std::optional<std::int64_t> image_seq;
    std::vector<std::uint8_t> image;
    int max_slices = -1;
};

enum class Picture { none, accepted, missing, late, future, invalid, disabled };

struct SessionOptions {
    std::string instructions;
    std::vector<std::string> tools;
    bool text_output = false;
};

struct Unit {
    std::vector<ToolCall> calls;
    // Public IDs from the successfully committed input slot, including LISTEN.
    std::vector<std::string> consumed_events;
    std::vector<std::string> consumed_results;
    bool speak = false;
    bool final = false;
    bool audio_pending = false; // Call finish_audio before the next submission.
    std::string text;
    std::vector<float> pcm; // Mono, 24000 Hz
    std::int64_t seq = 0, frame_id = 0;
    Picture picture = Picture::none;
    bool turn_ended = false;
    int generated_tokens = 0; // LLM single-token evaluations, including control tokens
    int prefill_tokens = 0;   // LLM multi-token evaluations, including embeddings
    int tts_input_tokens = 0; // Spoken tokens passed to the talker, including turn terminator
    int n_past = 0; // Logical position after this unit
    int context_tokens = 0; // Occupied KV cells, accounting for vision and eviction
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
    Duplex(const Model &model, const SessionOptions &session);
    // Tool sessions only. FIFO of 8, one per unit without typed text or interruption.
    // UTF-8, no NUL. ID 1..64 bytes, text 1..1024 bytes. Accepted IDs cannot
    // be reused within the session (4096 distinct IDs). Rejection allows retry.
    bool queue_event(const std::string &id, const std::string &text, std::string &error);
    bool add_tool_output(const std::string &call_id, const std::string &output, std::string &error);
    ~Duplex();
    Unit step(const float *pcm, std::size_t count,
              const std::vector<std::uint8_t> &encoded_image = {}); // 16000 mono samples
    Unit submit(const float *pcm, std::size_t count, const Input &input);
    void finish_audio(Unit &unit);
    bool cut_reply();
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace mcpmo
