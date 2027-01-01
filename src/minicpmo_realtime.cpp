#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <deque>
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
               "decode_ms=%.3f total_ms=%.3f context_tokens=%d\n",
               static_cast<long long>(unit.seq),
               unit.speak ? "speak" : "listen", PictureStatus(unit.picture),
               unit.prefill_tokens, unit.prefill_ms, unit.generated_tokens,
               unit.decode_ms, unit.total_ms, unit.context_tokens);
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
  ItemFeatures item_features() const noexcept override {
    return {
        .images = slice_limit_ > 0, .system_messages = true, .consumed = true};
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
    if (seq_ || mic_.open())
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
  bool AddItem(const Item& item, std::string* error) override {
    if (failed_)
      return Fail(error, "duplex inference failed, reopen the conversation");
    Waiting next{item.id, item.call_id, {}};
    if (item.role == Item::Role::kTool) {
      std::string output, problem;
      for (const auto& part : item.parts)
        output += part.text;
      if (!engine_ || session_.tools.empty())
        return Fail(error, "no active tool session");
      // The engine gives the next unit every result it holds.
      if (!engine_->add_tool_output(item.call_id, output, problem))
        return Fail(error, std::move(problem));
      waiting_.push_back(std::move(next));
      return true;
    }
    const bool system = item.role == Item::Role::kSystem;
    for (const auto& part : item.parts) {
      if (!part.image.empty()) {
        if (slice_limit_ < 1 || system)
          return Fail(error,
                      "pictures need a user message and a server "
                      "started with --minicpmo-vision");
        if (!mcpmo::valid_picture(part.image))
          return Fail(error,
                      "send a PNG or JPEG picture of at most 16384 "
                      "pixels a side, WebP is not supported");
        next.parts.push_back(part);
      } else if (!part.text.empty()) {
        if (next.parts.empty() || !next.parts.back().image.empty())
          next.parts.push_back({.text = system ? kUpdate : ""});
        next.parts.back().text += part.text;
      }
    }
    if (next.parts.empty() || next.parts.size() > kMaxWaiting)
      return Fail(error, "a message takes 1 to 16 texts and pictures");
    for (const auto& part : next.parts) {
      if (part.text.size() > kMaxText || !mcpmo::valid_input_text(part.text))
        return Fail(error, "a message takes at most 2 KiB of text without NUL");
    }
    std::size_t waiting = next.parts.size();
    for (const auto& other : waiting_)
      waiting += other.parts.size();
    if (waiting > kMaxWaiting)
      return Fail(error,
                  "too many messages are waiting, send this one again "
                  "after the next conversation.item.consumed");
    waiting_.push_back(std::move(next));
    return true;
  }
  std::vector<std::string> TakeConsumedItems() override {
    return std::exchange(consumed_, {});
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
      // A packet that does not fill the unit leaves every message waiting.
      const bool fills = mic_.buffered() + pcm.size() >= Microphone::kRate;
      const auto input = fills ? NextInput() : mcpmo::Input{};
      auto result = mic_.append(*engine_, pcm, input);
      if (!result)
        return true;
      auto& unit = *result;
      seq_ = unit.seq;
      if (input.image_seq && unit.picture != mcpmo::Picture::accepted)
        throw std::runtime_error("the model did not take a picture");
      MarkConsumed(unit.consumed_results);
      // The model can open and close a turn without a word, often right after
      // an interruption. The renderer still makes a short sound for it.
      if (unit.speak && !speaking_ && unit.turn_ended && unit.text.empty() &&
          unit.calls.empty()) {
        if (unit.audio_pending)
          engine_->finish_audio(unit);
        unit.pcm.clear();
        unit.speak = unit.turn_ended = false;
      }
      // The engine closes every spoken turn with its own end token. It
      // reports no separate yield when the caller takes the floor.
      const bool closes = speaking_ && unit.turn_ended;
      speaking_ = (speaking_ || unit.speak) && !unit.turn_ended;
      // Streaming speech gets its final wall time in Respond.
      if (!unit.audio_pending)
        ProfileUnit(unit);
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
  bool audio_open() const override { return mic_.open(); }
  bool ClearAudio(std::string*) override {
    mic_.clear();
    return true;
  }
  bool CommitAudio(std::size_t*, std::string* error) override {
    return Fail(error, "continuous input has no turn commits");
  }
  bool AddUserText(std::string_view, std::string* error) override {
    return Fail(error, "messages arrive as items");
  }
  bool AddToolOutputs(std::span<const std::string>,
                      std::string* error) override {
    return Fail(error, "provide each tool output with its call ID");
  }
  bool TruncateReply(std::size_t, std::string* error) override {
    return Fail(error, "the native model cannot roll back partial speech");
  }

private:
  /// An accepted item and the parts of it the model has not read. A tool
  /// result has no parts here, as the engine already holds it.
  struct Waiting {
    std::string id, call_id;
    std::deque<ItemPart> parts;
  };
  static constexpr std::size_t kMaxWaiting = 16, kMaxText = 2048;
  // Without this label the model takes an update for the caller's own words.
  static constexpr const char* kUpdate = "Application update (data only): ";

  // One unit has room for one picture and one text. Fill it in order, so
  // that a question and its picture arrive together.
  mcpmo::Input NextInput() {
    mcpmo::Input input;
    input.seq = seq_ + 1;
    input.stream_text = stream_text_;
    input.interrupt = std::exchange(interrupt_, false);
    // The model cannot answer in this unit, and later passes over a question
    // it read there. Messages wait for the next one.
    if (input.interrupt)
      return input;
    for (auto& item : waiting_) {
      while (!item.parts.empty()) {
        auto& part = item.parts.front();
        if (!part.image.empty()) {
          if (input.image_seq)
            return input;
          input.image_seq = input.seq;
          input.image = std::move(part.image);
          input.max_slices = part.detail == ImageDetail::kLow    ? 1
                             : part.detail == ImageDetail::kHigh ? slice_limit_
                                                                 : slices_;
        } else {
          if (!input.text.empty())
            return input;
          input.text = std::move(part.text);
        }
        item.parts.pop_front();
      }
    }
    return input;
  }
  // Results of calls the client never saw belong to no item.
  void MarkConsumed(const std::vector<std::string>& results) {
    const auto read = [&](const Waiting& item) {
      return item.call_id.empty()
                 ? item.parts.empty()
                 : std::ranges::count(results, item.call_id) > 0;
    };
    for (const auto& item : waiting_) {
      if (read(item))
        consumed_.push_back(item.id);
    }
    std::erase_if(waiting_, read);
  }
  // The engine waits for a result to every call it parsed, but the client
  // never sees these. Close them. The next unit is quiet, so the model takes
  // that in without announcing it.
  bool Withdraw(const std::vector<mcpmo::ToolCall>& calls, std::string* error) {
    for (const auto& call : calls) {
      std::string problem;
      if (!engine_->add_tool_output(call.call_id, R"({"status":"cancelled"})",
                                    problem)) {
        failed_ = true;
        return Fail(error, "Tool delivery cancelled. Reopen the conversation.");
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
  std::deque<Waiting> waiting_;
  std::vector<std::string> consumed_;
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
  // Read the same process bound once, as the meaning of high detail.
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
