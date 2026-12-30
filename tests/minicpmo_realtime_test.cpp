// The provider with a scripted engine. No weights, GPU or socket.
#include "../src/minicpmo_realtime.cpp"

#include <functional>
#include <stdexcept>

namespace {
void Check(bool ok) {
  if (!ok)
    throw std::runtime_error("MiniCPM-o realtime provider contract failed");
}

using IDs = std::vector<std::string>;
struct Result {
  std::string id, text;
  bool operator==(const Result&) const = default;
};
struct Script {
  std::function<mcpmo::Unit(const mcpmo::Input&)> unit;
  std::vector<Result> results;
  bool refuse = false;
  int cuts = 0;
} script;
}  // namespace

namespace mcpmo {
struct Model::Impl {};
struct Duplex::Impl {
  std::int64_t seq = 0;
};
Model::Model(const Config&) {}
Duplex::Duplex(const Config&) : impl_(std::make_unique<Impl>()) {}
Duplex::Duplex(const Model&) : impl_(std::make_unique<Impl>()) {}
Duplex::Duplex(const Model&, const SessionOptions&)
    : impl_(std::make_unique<Impl>()) {}
Duplex::~Duplex() = default;
Unit Duplex::step(const float*, std::size_t, const std::vector<std::uint8_t>&) {
  return {};
}
Unit Duplex::submit(const float*, std::size_t count, const Input& input) {
  Check(count == 16000);
  auto unit = script.unit(input);
  unit.seq = unit.frame_id = ++impl_->seq;
  return unit;
}
void Duplex::finish_audio(Unit& unit) { unit.audio_pending = false; }
bool Duplex::cut_reply() { return ++script.cuts; }
bool Duplex::queue_event(const std::string&, const std::string&, std::string&) {
  return true;
}
bool Duplex::add_tool_output(const std::string& id, const std::string& text,
                             std::string& error) {
  if (script.refuse) {
    error = "refused";
    return false;
  }
  script.results.push_back({id, text});
  return true;
}
}  // namespace mcpmo

int main() {
  using namespace gufo::models::minicpmo;
  using Voice = gufo::ext::VoiceConversation;
  const mcpmo::Model model{mcpmo::Config{}};
  const auto busy = std::make_shared<std::atomic_bool>(true);
  const std::vector<float> second(24000);
  std::string error;
  Voice::Settings settings;
  settings.tools = {R"({"name":"lookup","parameters":{"type":"object"}})"};
  settings.call_tools = settings.audio_output = true;
  settings.max_output_tokens = 4096;
  const auto open = [&] {
    script = {};
    auto voice = std::make_unique<Conversation>(
        model, std::make_unique<mcpmo::Duplex>(model), busy, 1);
    Check(voice->Configure(settings, &error));
    return voice;
  };
  const auto calls = [](const mcpmo::Input& input) {
    Check(!input.interrupt);
    mcpmo::Unit unit;
    unit.speak = unit.audio_pending = true;
    unit.text = "Let me check.";
    unit.pcm = {0.5F};
    unit.calls = {{"lookup", "{}", "tc_1"}, {"lookup", "{}", "tc_2"}};
    return unit;
  };
  // Answers a unit that is cancelled once its text is out.
  const auto cancel = [&](Conversation& voice, Voice::Reply& reply) {
    bool stop = false;
    Voice::Callbacks callbacks;
    callbacks.on_text = [&](std::string_view) { return stop = true; };
    callbacks.on_audio = [](std::span<const float>) {
      Check(false);
      return true;
    };
    callbacks.cancelled = [&] { return stop; };
    return voice.Respond(settings, callbacks, &reply, &error);
  };

  // A cancel withholds the calls, closes them for the model and goes on.
  auto voice = open();
  script.unit = calls;
  Check(voice->AppendAudio(second, &error));
  Voice::Reply reply;
  Check(cancel(*voice, reply) && reply.cancelled && reply.calls.empty());
  const std::string closed = R"({"status":"cancelled"})";
  Check(script.results == std::vector<Result>{{"tc_1", closed}, {"tc_2", closed}});

  // The next unit takes that in quietly. Its receipt lists only results the
  // client sent itself.
  Check(voice->AddToolOutput("tc_0", "{}", &error));
  script.unit = [](const mcpmo::Input& input) {
    Check(input.interrupt);
    mcpmo::Unit unit;
    unit.consumed_results = {"tc_1", "tc_2", "tc_0"};
    return unit;
  };
  Check(voice->AppendAudio(std::span(second).first(12000), &error));
  Check(!voice->processed_unit());
  Check(voice->AppendAudio(std::span(second).first(12000), &error));
  Check(voice->processed_unit()->consumed_results == IDs{"tc_0"});
  Check(!*voice->duplex_reply_ready());

  // Only that one unit is interrupted, and later calls are delivered.
  script.unit = calls;
  Check(voice->AppendAudio(second, &error));
  Voice::Callbacks callbacks;
  callbacks.on_text = [](std::string_view) { return true; };
  callbacks.on_audio = [](std::span<const float>) { return true; };
  reply = {};
  Check(voice->Respond(settings, callbacks, &reply, &error));
  Check(!reply.cancelled && reply.calls.size() == 2 &&
        reply.calls[0].call_id == "tc_1");

  // A turn without a word is silence. Its sound never reaches the client.
  voice = open();
  bool rendered = false;
  script.unit = [&](const mcpmo::Input&) {
    mcpmo::Unit unit;
    unit.speak = unit.turn_ended = unit.audio_pending = true;
    if (rendered)
      unit.text = "Yes.";
    unit.pcm = {0.5F};
    rendered = true;
    return unit;
  };
  Check(voice->AppendAudio(second, &error));
  Check(!*voice->duplex_reply_ready() && !voice->processed_unit()->speak);
  Check(voice->AppendAudio(second, &error));
  Check(*voice->duplex_reply_ready() && voice->processed_unit()->speak);

  // If the engine will not close a call, the session ends as before.
  voice = open();
  script.unit = calls;
  Check(voice->AppendAudio(second, &error));
  script.refuse = true;
  reply = {};
  Check(!cancel(*voice, reply) && !voice->AppendAudio(second, &error));
}
