#include <algorithm>
#include <atomic>
#include <duplex.hpp>
#include <filesystem>
#include <gufo/ext/asr.hpp>
#include <gufo/ext/audio.hpp>
#include <gufo/ext/generated/minicpmo_constants.hpp>
#include <gufo/ext/options.hpp>
#include <gufo/ext/registry.hpp>
#include <utility>

#include "minicpmo_speak.hpp"

namespace gufo::models::minicpmo {
namespace {

bool Fail(std::string* error, std::string message) {
  if (error)
    *error = std::move(message);
  return false;
}

// Gufo's WebSocket accepts arbitrary PCM16 chunks at 24 kHz. Keep the
// unconsumed suffix across replies, including input received during playback.
class Conversation final : public ext::VoiceConversation {
public:
  Conversation(std::unique_ptr<mcpmo::Duplex> session,
               std::shared_ptr<std::atomic_bool> busy)
      : engine_(std::move(session)), busy_(std::move(busy)) {}
  ~Conversation() override {
    engine_.reset();
    busy_->store(false);
  }

  std::optional<bool> duplex_reply_ready() const noexcept override {
    return pending_.has_value();
  }
  bool Configure(const Settings& settings, std::string* error) override {
    if (!settings.instructions.empty() || !settings.tools.empty() ||
        !settings.audio_output || settings.reasoning ||
        !settings.voice.empty() || settings.max_output_tokens != 4096 ||
        settings.seed)
      return Fail(error,
                  "MiniCPM-o accepts continuous audio with the configured "
                  "server voice");
    return true;
  }
  bool AppendAudio(std::span<const float> pcm, std::string* error) override {
    if (failed_)
      return Fail(error, "duplex inference failed, reopen the conversation");
    if (pcm.size() > kRate)
      return Fail(error, "send at most one second per audio append");
    if (pending_)
      return Fail(error, "previous duplex result is still pending");
    input_.insert(input_.end(), pcm.begin(), pcm.end());
    if (input_.size() < kRate)
      return true;
    try {
      const auto unit =
          core::Resample(std::span(input_).first(kRate), kRate, 16000);
      input_.erase(input_.begin(), input_.begin() + kRate);
      auto result = engine_->step(unit.data(), unit.size());
      if (result.speak || !result.text.empty() || !result.pcm.empty())
        pending_ = std::move(result);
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
    const auto cancelled = [&] {
      return callbacks.cancelled && callbacks.cancelled();
    };
    if (cancelled() || (!unit.text.empty() && !callbacks.on_text(unit.text)) ||
        cancelled() || (!unit.pcm.empty() && !callbacks.on_audio(unit.pcm))) {
      reply->cancelled = true;
      if (!engine_->cut_reply())
        failed_ = true;
      return true;
    }
    reply->text = std::move(unit.text);
    reply->audio_samples = unit.pcm.size();
    if (!reply->text.empty())
      reply->first_text_ms = unit.total_ms;
    if (!unit.pcm.empty())
      reply->first_audio_ms = unit.total_ms;
    return true;
  }
  bool audio_open() const override { return !input_.empty(); }
  bool ClearAudio(std::string*) override {
    input_.clear();
    return true;
  }
  bool CommitAudio(std::size_t*, std::string* error) override {
    return Fail(error, "continuous input has no turn commits");
  }
  bool AddUserText(std::string_view, std::string* error) override {
    return Fail(error, "this conversation accepts audio only");
  }
  bool AddToolOutputs(std::span<const std::string>,
                      std::string* error) override {
    return Fail(error, "tool calling is disabled");
  }
  bool TruncateReply(std::size_t, std::string* error) override {
    return Fail(error, "the native model cannot roll back partial speech");
  }

private:
  static constexpr std::size_t kRate = 24000;
  std::unique_ptr<mcpmo::Duplex> engine_;
  std::shared_ptr<std::atomic_bool> busy_;
  std::vector<float> input_;
  std::optional<mcpmo::Unit> pending_;
  bool failed_ = false;
};

// One native context at a time. Preload before the server reports ready.
// Only immutable model weights survive disconnect. Recreate all session state.
class Runner final : public ext::AsrRunner {
public:
  explicit Runner(mcpmo::Config config)
      : config_(std::move(config)),
        model_(config_), first_(std::make_unique<mcpmo::Duplex>(model_)) {}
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
      if (!first_)
        first_ = std::make_unique<mcpmo::Duplex>(model_);
      return std::make_unique<Conversation>(std::move(first_), busy_);
    } catch (const std::exception& e) {
      busy_->store(false);
      Fail(error, e.what());
      return {};
    }
  }

private:
  mcpmo::Config config_;
  mcpmo::Model model_;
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
  config.context = static_cast<int>(options.maximum_context_tokens);
  if (const auto* n = ext::FindOption<std::int64_t>(opts, "--minicpmo-startup-listen")) {
    if (*n < 0 || *n > 3) {
      Fail(error, "--minicpmo-startup-listen expects 0 to 3 seconds");
      return {};
    }
    config.startup_listen = static_cast<int>(*n);
  }
  if (const auto* p = ext::FindOption<double>(opts, "--minicpmo-speak-threshold")) {
    const auto threshold = static_cast<float>(*p);
    if (!(threshold > 0 && threshold < 1)) {
      Fail(error, "--minicpmo-speak-threshold must be strictly between 0 and 1");
      return {};
    }
    config.speak_threshold = threshold;
  }
  if (const auto* prompt = ext::FindOption<std::string>(opts, "--minicpmo-system"))
    config.system = *prompt;
  if (!Resolve(options.model_root, error))
    return {};
  config.llm = DecoderPath(options.model_root);
  return std::make_unique<Runner>(std::move(config));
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
