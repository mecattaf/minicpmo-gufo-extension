#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <duplex.hpp>
#include <filesystem>
#include <gufo/ext/asr.hpp>
#include <gufo/ext/audio.hpp>
#include <gufo/ext/generated/minicpmo_constants.hpp>
#include <gufo/ext/options.hpp>
#include <gufo/ext/registry.hpp>
#include <string_view>
#include <utility>

#include "microphone.hpp"
#include "minicpmo_speak.hpp"

namespace gufo::models::minicpmo {
namespace {

bool Fail(std::string* error, std::string message) {
  if (error)
    *error = std::move(message);
  return false;
}

const char* PictureStatus(mcpmo::Picture value) {
  using P = mcpmo::Picture;
  switch (value) {
    case P::none:
      return "none";
    case P::accepted:
      return "accepted";
    case P::missing:
      return "missing";
    case P::late:
      return "late";
    case P::future:
      return "future";
    case P::invalid:
      return "invalid";
    case P::disabled:
      return "disabled";
  }
  throw std::logic_error("unexpected picture disposition");
}

void ProfileUnit(const mcpmo::Unit& unit) {
  const char* flag = std::getenv("MCPMO_PROFILE_UNITS");
  if (!flag || std::string_view(flag) != "1")
    return;
  std::fprintf(stderr,
               "[mcpmo-unit] seq=%lld decision=%s image_status=%s "
               "prefill_tokens=%d prefill_ms=%.3f generated_tokens=%d "
               "decode_ms=%.3f total_ms=%.3f\n",
               static_cast<long long>(unit.seq),
               unit.speak ? "speak" : "listen", PictureStatus(unit.picture),
               unit.prefill_tokens, unit.prefill_ms, unit.generated_tokens,
               unit.decode_ms, unit.total_ms);
}

class Conversation final : public ext::VoiceConversation {
public:
  Conversation(mcpmo::Model model, std::unique_ptr<mcpmo::Duplex> session,
               std::shared_ptr<std::atomic_bool> busy, int slices,
               int slice_limit = 0)
      : model_(std::move(model)),
        engine_(std::move(session)),
        busy_(std::move(busy)),
        slices_(slices),
        slice_limit_(slice_limit) {}
  ~Conversation() override {
    engine_.reset();
    busy_->store(false);
  }

  DuplexState duplex_state() const noexcept override {
    return pending_ ? DuplexState::kReplyReady : DuplexState::kListening;
  }
  std::size_t duplex_unit_samples() const noexcept override {
    return Microphone::kRate;
  }
  bool Configure(const Settings& settings, std::string* error) override {
    if (settings.reasoning || !settings.voice.empty() ||
        settings.max_output_tokens != 4096 || settings.seed ||
        !settings.response_instructions.empty() || !settings.call_tools ||
        settings.out_of_band)
      return Fail(error, "unsupported MiniCPM-o session setting");
    mcpmo::SessionOptions next{settings.instructions, settings.tools,
                               !settings.audio_output};
    if (session_.instructions == next.instructions &&
        session_.tools == next.tools &&
        session_.text_output == next.text_output && engine_)
      return true;
    if (seq_ || mic_.open() || !text_.empty())
      return Fail(error, "configure the session before sending input");
    try {
      // Only one set of workers may use these weights. The previous
      // configuration has no input yet, so it is safe to recreate on error.
      engine_.reset();
      engine_ = std::make_unique<mcpmo::Duplex>(model_, next);
      session_ = std::move(next);
      return true;
    } catch (const std::exception& e) {
      return Fail(error, e.what());
    }
  }
  bool AppendAudio(std::span<const float> pcm, std::string* error) override {
    if (failed_)
      return Fail(error, "duplex inference failed, reopen the conversation");
    if (pcm.size() > Microphone::kRate)
      return Fail(error, "send at most one second per audio append");
    if (pending_)
      return Fail(error, "previous duplex result is still pending");
    try {
      if (!engine_)
        engine_ = std::make_unique<mcpmo::Duplex>(model_, session_);
      mcpmo::Input input;
      input.stream_text = stream_text_;
      input.text = text_;
      input.interrupt = interrupt_;
      auto result = mic_.append(*engine_, pcm, input);
      if (!result)
        return true;
      text_.clear();
      interrupt_ = false;
      auto& unit = *result;
      seq_ = unit.seq;
      if (!unit.audio_pending)
        ProfileUnit(unit);
      // The model can open and close a turn without a word, often right after
      // an interruption. The renderer still makes a short sound for it.
      if (unit.speak && !speaking_ && unit.turn_ended && unit.text.empty() &&
          unit.calls.empty()) {
        if (unit.audio_pending)
          engine_->finish_audio(unit);
        unit.pcm.clear();
        unit.speak = unit.turn_ended = false;
      }
      // The native engine closes every spoken turn with its own end token.
      // It reports no separate yield when the caller takes the floor.
      const bool closes = speaking_ && unit.turn_ended;
      speaking_ = (speaking_ || unit.speak) && !unit.turn_ended;
      if (unit.speak || closes || !unit.text.empty() || !unit.pcm.empty() ||
          !unit.calls.empty())
        pending_ = std::move(unit);
      return true;
    } catch (const std::exception& e) {
      failed_ = true;
      return Fail(error, e.what());
    }
  }
  bool Respond(const Settings&, const Callbacks& callbacks, Reply* reply,
               std::string* error) override {
    if (!pending_)
      return Fail(error, "no duplex output ready");
    auto unit = std::move(*pending_);
    pending_.reset();
    reply->total_ms = unit.total_ms;
    reply->input_tokens = std::max(0, unit.prefill_tokens);
    reply->output_tokens = std::max(0, unit.generated_tokens);
    reply->turn = speaking_ ? Turn::kContinues : Turn::kEnded;
    const auto cancelled = [&] {
      return callbacks.cancelled && callbacks.cancelled();
    };
    const auto cancel = [&] {
      reply->cancelled = true;
      interrupt_ = true;
      speaking_ = false;
      return Withdraw(unit.calls, error);
    };
    bool stopped = cancelled();
    if (!stopped && !unit.text.empty()) {
      stopped = !callbacks.on_text(unit.text);
      if (!stopped) {
        reply->text = std::move(unit.text);
        reply->first_text_ms = unit.total_ms;
      }
    }
    // Drain even on cancellation. Otherwise this callback could be mistaken
    // for the next unit. Keep the owner thread serialized across submissions.
    if (unit.audio_pending) {
      try {
        engine_->finish_audio(unit);
        reply->total_ms = unit.total_ms;
        ProfileUnit(unit);
      } catch (const std::exception& e) {
        failed_ = true;
        return Fail(error, e.what());
      }
    }
    if (stopped || cancelled())
      return cancel();
    if (!unit.pcm.empty()) {
      if (!callbacks.on_audio(unit.pcm))
        return cancel();
      reply->audio_samples = unit.pcm.size();
      reply->first_audio_ms = unit.total_ms;
    }
    // Sending PCM can block while the reader receives a cancellation.
    if (!unit.calls.empty() && cancelled())
      return cancel();
    for (auto& call : unit.calls)
      reply->calls.push_back({std::move(call.name), std::move(call.arguments),
                              std::move(call.call_id)});
    return true;
  }
  bool audio_open() const override { return mic_.open(); }
  bool ClearAudio(std::string*) override {
    mic_.clear();
    text_.clear();
    return true;
  }
  bool CommitAudio(std::size_t*, std::string* error) override {
    return Fail(error, "continuous input has no turn commits");
  }
  bool AddUserText(std::string_view text, std::string* error) override {
    if (failed_ || text.empty() || text.size() > 2048 || !text_.empty())
      return Fail(error, "one text message of up to 2048 bytes per unit");
    text_ = text;
    return true;
  }
  // Runs between AppendAudio and Respond, or while no reply is ready. The
  // next unit drops queued speech in the engine and only listens.
  bool Interrupt(std::string* error) override {
    if (failed_)
      return Fail(error, "duplex inference failed, reopen the conversation");
    interrupt_ = true;
    speaking_ = false;
    if (!pending_)
      return true;
    auto unit = std::move(*pending_);
    pending_.reset();
    try {
      if (unit.audio_pending)
        engine_->finish_audio(unit);
    } catch (const std::exception& e) {
      failed_ = true;
      return Fail(error, e.what());
    }
    return Withdraw(unit.calls, error);
  }
  bool AddToolOutput(std::string_view call_id, std::string_view output,
                     std::string* error) override {
    if (failed_ || !engine_ || session_.tools.empty())
      return Fail(error, "no active tool session");
    std::string problem;
    if (!engine_->add_tool_output(std::string(call_id), std::string(output),
                                  problem))
      return Fail(error, std::move(problem));
    return true;
  }
  bool AddToolOutputs(std::span<const std::string>,
                      std::string* error) override {
    return Fail(error, "provide each tool output with its call ID");
  }
  bool TruncateReply(std::size_t, std::string* error) override {
    return Fail(error, "the native model cannot roll back partial speech");
  }

private:
  // The engine already waits for these calls and the client never saw them.
  bool Withdraw(const std::vector<mcpmo::ToolCall>& calls, std::string* error) {
    for (const auto& call : calls) {
      std::string problem;
      if (!engine_->add_tool_output(call.call_id, R"({"error":"cancelled"})",
                                    problem)) {
        failed_ = true;
        return Fail(error, std::move(problem));
      }
    }
    return true;
  }

  mcpmo::Model model_;
  mcpmo::SessionOptions session_;
  std::unique_ptr<mcpmo::Duplex> engine_;
  std::shared_ptr<std::atomic_bool> busy_;
  int slices_, slice_limit_;
  Microphone mic_;
  std::string text_;
  std::optional<mcpmo::Unit> pending_;
  std::int64_t seq_ = 0;
  const bool stream_text_ = !std::getenv("MCPMO_WAIT_FOR_PCM");
  bool failed_ = false, speaking_ = false, interrupt_ = false;
};

// One native context at a time. Preload before the server reports ready.
// Only immutable model weights survive disconnect. Recreate all session state.
class Runner final : public ext::AsrRunner {
public:
  Runner(mcpmo::Config config, int slices, int slice_limit)
      : config_(std::move(config)),
        model_(config_),
        slices_(slices),
        slice_limit_(slice_limit),
        first_(std::make_unique<mcpmo::Duplex>(model_)) {}
  std::string ModelId() const override {
    return config_.llm.ends_with("-Q8_0.gguf") ? "minicpm-o-5.5-q8-0"
                                               : "minicpm-o-5.5-q4-k-m";
  }
  std::string BackendName() const override { return "llama.cpp-omni"; }
  bool SupportsVoiceConversation() const override { return true; }
  bool Transcribe(const ext::TranscriptionRequest&,
                  const ext::CancellationCheck&,
                  ext::TranscriptionResult* result,
                  std::string* error) override {
    if (result)
      result->invalid_request = true;
    return Fail(error,
                "MiniCPM-o serves voice conversations only, use /v1/realtime");
  }
  std::unique_ptr<ext::VoiceConversation> CreateVoiceConversation(
      std::uint32_t rate, std::string* error) override {
    if (rate != 24000 || busy_->exchange(true)) {
      Fail(error, rate != 24000 ? "expected 24 kHz mono audio"
                                : "MiniCPM-o conversation already active");
      return {};
    }
    try {
      return std::make_unique<Conversation>(model_, std::move(first_), busy_,
                                            slices_, slice_limit_);
    } catch (const std::exception& e) {
      busy_->store(false);
      Fail(error, e.what());
      return {};
    }
  }

private:
  mcpmo::Config config_;
  mcpmo::Model model_;
  int slices_, slice_limit_;
  std::unique_ptr<mcpmo::Duplex> first_;
  std::shared_ptr<std::atomic_bool> busy_ =
      std::make_shared<std::atomic_bool>(false);
};

std::unique_ptr<ext::AsrRunner> Create(const ext::AsrRunnerOptions& options,
                                       std::string* error) {
  const auto& opts = options.provider_options;
  const auto* voice = ext::FindOption<std::string>(opts, "--minicpmo-voice");
  if (!voice || !std::filesystem::is_regular_file(*voice)) {
    Fail(error, "use serve asr with --minicpmo-voice /path/to/reference.wav");
    return {};
  }
  if (options.maximum_context_tokens < 4096 ||
      options.maximum_context_tokens > 262144 ||
      !options.projector_path.empty()) {
    Fail(error,
         "use --context 4096 to 262144 and the bundled audio components");
    return {};
  }
  mcpmo::Config config;
  config.voice = *voice;
  if (const auto* vision = ext::FindOption<bool>(opts, "--minicpmo-vision"))
    config.vision = *vision;
  // Native libomni uses 1 when no explicit picture cap is provided.
  // Read the same process bound once so a requested detail is never
  // silently clamped to a value different from the receipt.
  int slices = config.vision ? 1 : -1;
  int slice_limit = config.vision ? 1 : 0;
  if (config.vision) {
    if (const char* cap = std::getenv("OMNI_SLICE_CAP")) {
      if (*cap < '1' || *cap > '9' || cap[1] != '\0') {
        Fail(error, "OMNI_SLICE_CAP must be a digit from 1 to 9");
        return {};
      }
      slice_limit = *cap - '0';
    }
  }
  if (const auto* n =
          ext::FindOption<std::int64_t>(opts, "--minicpmo-max-slices")) {
    if (!config.vision || *n < 1 || *n > slice_limit) {
      Fail(error,
           "--minicpmo-max-slices requires vision and must be within "
           "OMNI_SLICE_CAP");
      return {};
    }
    slices = slice_limit = static_cast<int>(*n);
  }
  config.context = static_cast<int>(options.maximum_context_tokens);
  if (const auto* n =
          ext::FindOption<std::int64_t>(opts, "--minicpmo-startup-listen")) {
    if (*n < 0 || *n > 3) {
      Fail(error, "--minicpmo-startup-listen expects 0 to 3 seconds");
      return {};
    }
    config.startup_listen = static_cast<int>(*n);
  }
  if (const auto* p =
          ext::FindOption<double>(opts, "--minicpmo-speak-threshold")) {
    const auto threshold = static_cast<float>(*p);
    if (!(threshold > 0 && threshold < 1)) {
      Fail(error,
           "--minicpmo-speak-threshold must be strictly between 0 and 1");
      return {};
    }
    config.speak_threshold = threshold;
  }
  if (const auto* t =
          ext::FindOption<double>(opts, "--minicpmo-tts-temperature")) {
    if (!(*t >= 0.1 && *t <= 2.0) || std::getenv("OMNI_TTS_GREEDY")) {
      Fail(error,
           "use a speech temperature from 0.1 to 2 with "
           "OMNI_TTS_GREEDY unset");
      return {};
    }
    config.tts_temperature = static_cast<float>(*t);
  }
  if (const auto* prompt =
          ext::FindOption<std::string>(opts, "--minicpmo-system"))
    config.system = *prompt;
  if (!Resolve(options.model_root, error))
    return {};
  config.llm = DecoderPath(options.model_root);
  return std::make_unique<Runner>(std::move(config), slices, slice_limit);
}
}  // namespace
}  // namespace gufo::models::minicpmo

void minicpmo_realtime_register(gufo::ext::Registry& registry) {
  namespace model = gufo::models::minicpmo;
  registry.AddProvider(
      gufo::ext::generated::extension_minicpmo::kProvider_minicpmo_realtime);
  registry.AddAsrProvider({.id = "minicpmo-realtime",
                           .probe = &model::Probe,
                           .resolve = &model::Resolve,
                           .create_with_options = &model::Create});
}
