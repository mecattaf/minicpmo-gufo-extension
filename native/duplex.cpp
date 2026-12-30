#include "duplex.hpp"
#include "common.h"
#include "omni.h"
#include "token2wav/token2wav-impl.h"
#include "unicode.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdlib>
#include <filesystem>
#include <mutex>
#include <stdexcept>
#include <utility>

namespace mcpmo {
namespace {
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
constexpr int wait_ms = 120000; // libomni live unit deadline

std::string required(const fs::path &path) {
    if (!fs::is_regular_file(path)) {
        throw std::runtime_error("Missing MiniCPM-o asset " + path.string());
    }
    return path.string();
}

// llama_perf_context floors both counts to one even before the first evaluation.
llama_perf_context_data performance(llama_context *llm) {
    llama_synchronize(llm);
    auto perf = llama_perf_context(llm);
    if (perf.t_eval_ms == 0) perf.n_eval = 0;
    if (perf.t_p_eval_ms == 0) perf.n_p_eval = 0;
    return perf;
}

bool finite_pcm(const float *samples, std::size_t n) {
    return n == 0 || (samples && std::all_of(samples, samples + n,
        [](float x) { return std::isfinite(x); }));
}
} // namespace

struct Model::Impl {
    Config config;
    common_params params;
    std::string tts_dir;
    std::shared_ptr<omni_models> weights;

    explicit Impl(const Config &cfg) : config(cfg) {
        if (config.startup_listen < 0 || config.startup_listen > 3) {
            throw std::invalid_argument("startup listening must be 0 to 3 seconds");
        }
        if (config.speak_threshold && !(*config.speak_threshold > 0 && *config.speak_threshold < 1)) {
            throw std::invalid_argument("speak threshold must be strictly between 0 and 1");
        }
        // Match libomni's live-session policy. Never dump a live microphone to disk.
        for (const char *key : {"OMNI_DUPLEX_TRACE_DIR", "OMNI_T2W_DUMP_DIR",
                                "TTS_SAVE_HIDDEN_STATES_DIR", "OMNI_TRACE_FILE"}) {
            if (const char *val = std::getenv(key); val && *val) {
                throw std::runtime_error(std::string("Disable ") + key + " for live duplex");
            }
        }
        const auto root = fs::absolute(required(config.llm)).parent_path();
        const auto tts = root / "tts";
        const auto t2w = root / "token2wav-gguf";
        params.model.path = config.llm;
        params.apm_model = required(root / "audio/MiniCPM-o-5_5-audio-F16.gguf");
        params.tts_model = required(tts / "MiniCPM-o-5_5-tts-F16.gguf");
        params.projector_model = required(tts / "MiniCPM-o-5_5-projector-F16.gguf");
        if (config.vision) {
            params.vpm_model = required(root / "vision/MiniCPM-o-5_5-vision-F16.gguf");
        }
        for (const char *file : {"encoder.gguf", "flow_extra.gguf", "flow_matching.gguf",
                                 "causal_hift.gguf", "prompt_cache.gguf"}) {
            required(t2w / file);
        }
        // The upstream prefill path only warns on a missing or invalid voice WAV.
        std::vector<float> ref;
        if (!omni_decode_audio_file_to_pcm(required(config.voice).c_str(), ref) ||
            ref.empty() || !finite_pcm(ref.data(), ref.size())) {
            throw std::runtime_error("Invalid MiniCPM-o voice reference " + config.voice);
        }

        params.n_ctx = config.context;
        params.n_gpu_layers = config.gpu_layers;
        params.no_perf = false;
        params.cpuparams.n_threads = 4;
        params.cpuparams_batch.n_threads = 4;
        // Keep OpenBMB's live sampling parameters consistent across transports.
        params.sampling.seed = config.seed;
        params.sampling.temp = 0.8f;
        params.sampling.top_k = 40;
        params.sampling.top_p = 0.95f;
        params.sampling.penalty_repeat = 1.08f;
        params.sampling.penalty_last_n = 64;
        common_init();
        tts_dir = tts.string();
        weights = omni_models_load(&params, true, -1, tts_dir);
        if (!weights || weights->version != omni::OmniVersion::O5 || !weights->t2w ||
            !weights->tts || !weights->apm || (config.vision && !weights->vpm)) {
            throw std::runtime_error("Incomplete MiniCPM-o 5.5 weights");
        }
    }
};

Model::Model(const Config &config) : impl_(std::make_shared<Impl>(config)) {}

struct Duplex::Impl {
    common_params params;
    std::mutex mutex;
    std::condition_variable ready;
    int audio_id = 0;
    bool final = false;
    std::vector<float> audio;
    std::string partial_utf8;
    // Destroy the context first. omni_free joins workers that reference the fields above.
    std::unique_ptr<omni_context, decltype(&omni_free)> ctx{nullptr, &omni_free};

    explicit Impl(const Model::Impl &model) : params(model.params) {
        const Config &config = model.config;
        // The pinned O5 shared loader resolves token2wav-gguf beside tts/
        // and defaults to the five steps used by the official prompt cache.
        ctx.reset(omni_init_from_models(model.weights, &params, config.vision ? 2 : 1,
                                        true, model.tts_dir, -1, "gpu:0", true, ""));
        if (!ctx || ctx->version != omni::OmniVersion::O5 || !ctx->ctx_audio ||
            !ctx->ctx_llama || !ctx->ctx_tts_llama || !ctx->token2wav_initialized ||
            ctx->t2w_config.n_timesteps != 5 ||
            !ctx->duplex_slot_protocol || (config.vision && !ctx->ctx_vision)) {
            throw std::runtime_error("Incomplete MiniCPM-o 5.5 duplex model");
        }
        // On gfx1151, capturing the steady Token2Wav graph stalls the
        // fifth audio chunk. Keep LLM graphs and Qwen4 dispatch unchanged.
        if (ctx->token2wav_session) {
            const char *graphs = std::getenv("MCPMO_T2W_GRAPHS");
            ctx->token2wav_session->t2w.set_cuda_graphs(graphs && std::string(graphs) == "1");
        }
        ctx->force_listen_count = config.startup_listen;
        if (config.speak_threshold) {
            ctx->ls_binary = true;
            ctx->ls_speak_threshold = *config.speak_threshold;
        }
        ctx->live_system_prompt = config.system;
        ctx->async = true;
        // Even LISTEN produces a callback. It may arrive before the LLM result.
        ctx->duplex_unit_cb = [this](int id, const std::vector<float> &pcm, bool done) {
            std::lock_guard<std::mutex> lock(mutex);
            audio_id = audio_id == 0 ? id : -1;
            audio = pcm;
            final = done;
            ready.notify_one();
        };
        if (!omni_duplex_session_begin(ctx.get(), config.voice)) {
            throw std::runtime_error("MiniCPM-o duplex session initialization failed");
        }
    }

    std::string text_chunk(std::string text) {
        text.insert(0, partial_utf8);
        partial_utf8.clear();
        // Token byte fallback can split the last character across two units.
        if (!text.empty() && !common_utf8_is_complete(text)) {
            auto pos = text.size() - 1;
            while (pos && (text[pos] & 0xc0) == 0x80) --pos;
            if (common_parse_utf8_codepoint(text, pos).status == utf8_parse_result::INCOMPLETE) {
                if (!ctx->current_turn_ended) partial_utf8 = text.substr(pos);
                text.resize(pos);
            }
        }
        return text;
    }
};

Duplex::Duplex(const Config &config) : Duplex(Model(config)) {}
Duplex::Duplex(const Model &model) : impl_(std::make_unique<Impl>(*model.impl_)) {}
Duplex::~Duplex() = default;

Unit Duplex::step(const float *pcm, std::size_t count,
                  const std::vector<std::uint8_t> &encoded_image) {
    auto &s = *impl_;
    auto *ctx = s.ctx.get();
    if (count != 16000 || !finite_pcm(pcm, count)) {
        throw std::runtime_error("Duplex input requires one second of finite 16 kHz mono PCM");
    }
    if (!encoded_image.empty() && (!ctx->ctx_vision || encoded_image.size() > 32 * 1024 * 1024)) {
        throw std::runtime_error("Duplex image requires vision and at most 32 MiB");
    }

    const auto start = Clock::now();
    const auto before = performance(ctx->ctx_llama);
    OmniDuplexFrame frame;
    frame.pcm = std::make_shared<std::vector<float>>(pcm, pcm + count);
    if (!encoded_image.empty()) {
        frame.image_bytes = std::make_shared<std::vector<std::uint8_t>>(encoded_image);
    }
    const auto id = omni_duplex_push_frame(ctx, frame);
    OmniDuplexFrameResult result;
    if (id <= 0 || !omni_duplex_wait_next_frame(ctx, &result, wait_ms) ||
        !result.ok || result.frame_id != id) {
        throw std::runtime_error("MiniCPM-o inference failed for unit " + std::to_string(id));
    }
    const auto after = performance(ctx->ctx_llama);
    Unit out;
    out.speak = result.is_speak;
    out.text = s.text_chunk(std::move(result.text));
    out.n_past = result.n_past_after;
    out.prefill_tokens = after.n_p_eval - before.n_p_eval;
    out.prefill_ms = after.t_p_eval_ms - before.t_p_eval_ms;
    out.generated_tokens = after.n_eval - before.n_eval;
    out.decode_ms = after.t_eval_ms - before.t_eval_ms;
    out.decision_ms = result.ms_total;
    out.tts_input_tokens = static_cast<int>(ctx->duplex_unit_gen_tokens.size());

    std::unique_lock<std::mutex> lock(s.mutex);
    if (!s.ready.wait_until(lock, start + std::chrono::milliseconds(wait_ms),
                            [&s] { return s.audio_id != 0; }) ||
        s.audio_id != id || !finite_pcm(s.audio.data(), s.audio.size())) {
        throw std::runtime_error("MiniCPM-o audio worker failed for unit " + std::to_string(id));
    }
    out.pcm = std::move(s.audio);
    out.final = s.final;
    s.audio_id = 0;
    out.total_ms = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
    return out;
}

bool Duplex::cut_reply() {
    impl_->partial_utf8.clear();
    return omni_duplex_cut_reply(impl_->ctx.get());
}

} // namespace mcpmo
