#include "duplex.hpp"
#include "common.h"
#include "omni.h"
#include "token2wav/token2wav-impl.h"
#include "unicode.h"
#include "vision.h"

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
        // Some native dumps are enabled even by an empty environment string.
        if (std::getenv("TTS_SAVE_HIDDEN_STATES_DIR"))
            throw std::runtime_error("Unset TTS_SAVE_HIDDEN_STATES_DIR for live duplex");
        if (config.vision && std::getenv("Omni_DEBUG_GRAPH") && std::getenv("OMNI_VISION_DUMP_DIR"))
            throw std::runtime_error("Unset OMNI_VISION_DUMP_DIR for live vision");
        for (const char *key : {"OMNI_DUPLEX_TRACE_DIR", "OMNI_T2W_DUMP_DIR", "OMNI_TRACE_FILE"}) {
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
    Clock::time_point submitted{};
    std::int64_t pending_id = 0;
    std::int64_t next_seq = 1;
    bool failed = false;
    bool final = false;
    std::vector<float> audio;
    std::string partial_utf8;
    Tools tools;
    // Destroy the context first. omni_free joins workers that reference the fields above.
    std::unique_ptr<omni_context, decltype(&omni_free)> ctx{nullptr, &omni_free};

    Impl(const Model::Impl &model, const SessionOptions &session) : params(model.params) {
        const Config &config = model.config;
        // The pinned O5 shared loader resolves token2wav-gguf beside tts/
        // and defaults to the five steps used by the official prompt cache.
        ctx.reset(omni_init_from_models(model.weights, &params, config.vision ? 2 : 1,
                                        true, model.tts_dir, -1, "gpu:0", true, "", !session.tools.empty()));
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
        // O5 reads this at the start of each talker unit. Configure it
        // once before the first audio submission, as in the native server.
        if (config.tts_temperature) ctx->tts_temperature = *config.tts_temperature;
        ctx->force_listen_count = config.startup_listen;
        if (config.speak_threshold) {
            ctx->ls_binary = true;
            ctx->ls_speak_threshold = *config.speak_threshold;
        }
        ctx->live_system_prompt = config.system;
        if (!session.instructions.empty()) {
            if (!ctx->live_system_prompt.empty()) ctx->live_system_prompt += "\n";
            ctx->live_system_prompt += session.instructions;
        }
        ctx->live_text_output = config.text_output || session.text_output;
        if (!session.tools.empty()) {
            tools.setup(ctx.get(), session.tools, ctx->live_system_prompt,
                        config.voice, !ctx->live_text_output);
        }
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

    // Between synchronous units only. libomni's cut_reply also restores the
    // entire pre-reply KV snapshot, losing intervening microphone frames.
    // Abort just the pending speech here and retain the input history.
    void interrupt() {
        partial_utf8.clear();
        if (!ctx->live_text_output) {
            if (!ctx->t2w_thread_info)
                throw std::runtime_error("speech worker unavailable");
            auto &info = *ctx->t2w_thread_info;
            std::unique_lock<std::mutex> lock(info.mtx);
            omni_abort_audio(ctx.get());
            if (!info.cv.wait_for(lock, std::chrono::seconds(2),
                                  [this] { return !ctx->break_event.load(); }) ||
                ctx->audio_failed.load())
                throw std::runtime_error("failed to discard pending speech");
        }
        ctx->current_turn_ended = true;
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
Duplex::Duplex(const Model &model) : Duplex(model, {}) {}
Duplex::Duplex(const Model &model, const SessionOptions &session)
    : impl_(std::make_unique<Impl>(*model.impl_, session)) {}
Duplex::~Duplex() = default;

Unit Duplex::step(const float *pcm, std::size_t count,
                  const std::vector<std::uint8_t> &encoded_image) {
    Input input;
    if (!encoded_image.empty()) {
        input.image_seq = impl_->next_seq;
        input.image = encoded_image;
    }
    return submit(pcm, count, input);
}

Unit Duplex::submit(const float *pcm, std::size_t count, const Input &input) {
    auto &s = *impl_;
    auto *ctx = s.ctx.get();
    if (s.pending_id) throw std::logic_error("finish pending audio first");
    if (s.failed) throw std::runtime_error("reopen failed duplex session");
    if (count != 16000 || !finite_pcm(pcm, count))
        throw std::invalid_argument("Duplex input requires one second of finite 16 kHz mono PCM");
    if (input.seq != 0 && input.seq != s.next_seq)
        throw std::invalid_argument("unexpected duplex sequence");
    if (input.max_slices != -1 && (input.max_slices < 1 || input.max_slices > 9))
        throw std::invalid_argument("expected 1 to 9 image slices");
    if (!input.text.empty()) {
        if (input.text.size() > 2048 || ctx->input_event_start < 0 || ctx->input_event_end < 0 ||
            ctx->standalone_start < 0 || ctx->standalone_end < 0)
            throw std::invalid_argument("typed input too long or event tokens unavailable");
        if (!valid_input_text(input.text))
            throw std::invalid_argument("invalid UTF-8 or NUL in typed input");
    }

    const auto start = Clock::now();
    const auto before = performance(ctx->ctx_llama);
    OmniDuplexFrame frame;
    frame.user_seq = s.next_seq;
    frame.pcm = std::make_shared<std::vector<float>>(pcm, pcm + count);
    Unit out;
    if (!input.image_seq && !input.image.empty())
        throw std::invalid_argument("picture requires a target sequence");
    if (input.image_seq) {
        if (*input.image_seq < frame.user_seq) out.picture = Picture::late;
        else if (*input.image_seq > frame.user_seq) out.picture = Picture::future;
        else if (input.image.empty()) out.picture = Picture::missing;
        else if (!ctx->ctx_vision) out.picture = Picture::disabled;
        else {
            auto picture = std::shared_ptr<vision_image_u8>(vision_image_u8_init(), vision_image_u8_free);
            if (!picture || input.image.size() > 32*1024*1024 ||
                !vision_image_load_from_bytes(input.image.data(), input.image.size(), picture.get()) ||
                picture->nx <= 0 || picture->ny <= 0 ||
                picture->buf.size() != 3ULL * picture->nx * picture->ny) {
                out.picture = Picture::invalid;
            } else {
                frame.decoded_image = std::move(picture);
                frame.max_slice_nums = input.max_slices;
                out.picture = Picture::accepted;
            }
        }
    }
    // Both flags live on the context. Mutate them only between completed
    // frames. A timeout may leave a worker running, so never reuse that context.
    const bool was_speaking = !ctx->current_turn_ended;
    s.failed = true;
    if (input.interrupt && was_speaking) s.interrupt();
    if (s.tools.enabled()) {
        s.tools.begin(frame.user_seq, input.text, input.interrupt);
    } else {
        ctx->live_user_text = input.text;
    }
    ctx->live_listen_only = input.listen_only || input.interrupt;
    const auto id = omni_duplex_push_frame(ctx, frame);
    OmniDuplexFrameResult result;
    if (id <= 0 || !omni_duplex_wait_next_frame(ctx, &result, wait_ms))
        throw std::runtime_error("MiniCPM-o inference timed out or submission failed");
    ctx->live_user_text.clear();
    if (!result.ok || result.frame_id != id || result.user_seq != frame.user_seq) {
        const auto *reason = context_full(ctx) ? "context_full" : ctx->llm_fail_reason.load();
        throw std::runtime_error("MiniCPM-o unit " + std::to_string(id) +
                                 " failed: " + (reason ? reason : "failed or mismatched result"));
    }
    if (s.tools.enabled()) s.tools.finish(id, out);
    ctx->live_listen_only = false;
    if ((input.listen_only || input.interrupt) && (result.is_speak || !out.calls.empty() || !result.text.empty()))
        throw std::runtime_error("unexpected output while observing");
    out.frame_id = id;
    out.seq = s.next_seq++;
    out.turn_ended = (result.is_speak || was_speaking) && ctx->current_turn_ended;
    const auto after = performance(ctx->ctx_llama);
    out.speak = result.is_speak;
    out.text = s.text_chunk(std::move(result.text));
    out.n_past = s.tools.enabled() ? ctx->n_past : result.n_past_after;
    out.context_tokens = out.n_past - ctx->kv_dropped_pos;
    for (const auto &entry : ctx->kv_extra_cells) out.context_tokens += entry.second;
    out.prefill_tokens = after.n_p_eval - before.n_p_eval;
    out.prefill_ms = after.t_p_eval_ms - before.t_p_eval_ms;
    out.generated_tokens = after.n_eval - before.n_eval;
    out.decode_ms = after.t_eval_ms - before.t_eval_ms;
    out.decision_ms = result.ms_total;
    out.tts_input_tokens = static_cast<int>(ctx->duplex_unit_gen_tokens.size());

    out.total_ms = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
    if (ctx->live_text_output) {
        out.final = out.turn_ended;
        s.failed = false;
    } else {
        out.audio_pending = true;
        s.pending_id = id;
        s.submitted = start;
        // A failed PCM completion must not leave the caller with a receipt.
        if (!input.stream_text || !out.speak || !out.consumed_events.empty() || !out.consumed_results.empty())
            finish_audio(out);
    }
    return out;
}

void Duplex::finish_audio(Unit &out) {
    auto &s = *impl_;
    if (!out.audio_pending || !s.pending_id || out.frame_id != s.pending_id)
        throw std::logic_error("expected matching pending speech");
    const auto id = s.pending_id;
    const auto start = s.submitted;
    s.pending_id = 0;
    std::unique_lock<std::mutex> lock(s.mutex);
    if (!s.ready.wait_until(lock, start + std::chrono::milliseconds(wait_ms),
                            [&s] { return s.audio_id != 0; }) ||
        s.audio_id != id || !finite_pcm(s.audio.data(), s.audio.size())) {
        throw std::runtime_error("MiniCPM-o audio worker failed for unit " + std::to_string(id));
    }
    out.pcm = std::move(s.audio);
    out.final = s.final;
    s.audio_id = 0;
    s.failed = false;
    out.audio_pending = false;
    out.total_ms = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

bool Duplex::queue_event(const std::string &id, const std::string &text, std::string &error) {
    if (impl_->failed || !impl_->tools.enabled()) {
        error = "no active tool session";
        return false;
    }
    return impl_->tools.queue_event(id, text, error);
}

bool Duplex::add_tool_output(const std::string &call_id, const std::string &output, std::string &error) {
    if (impl_->failed || !impl_->tools.enabled()) {
        error = "no active tool session";
        return false;
    }
    return impl_->tools.result(call_id, output, error);
}

bool Duplex::cut_reply() {
    if (impl_->failed || impl_->tools.enabled()) return false;
    impl_->partial_utf8.clear();
    return omni_duplex_cut_reply(impl_->ctx.get());
}

} // namespace mcpmo
