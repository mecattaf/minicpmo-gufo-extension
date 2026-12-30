// CPU regression for the private WebSocket provider. Compile this file alone
// so the fixture can drive Conversation without exposing a test-only API.
#include <iostream>
#include <stdexcept>

#include "../../src/minicpmo_realtime.cpp"

namespace {
int cuts, drains;
bool pending;

void Check(bool ok, const char* message) {
  if (!ok)
    throw std::runtime_error(message);
}
}  // namespace

// Fake only the inference engine. Return text before each PCM completion.
namespace mcpmo {
struct Duplex::Impl {
  int submitted{};
  bool tools{}, text_only{};
};
Model::Model(const Config&) {}
Duplex::Duplex(const Model&, const SessionOptions& options)
    : impl_(std::make_unique<Impl>()) {
  impl_->tools = !options.tools.empty();
  impl_->text_only = options.text_output;
}
Duplex::~Duplex() = default;

Unit Duplex::submit(const float*, std::size_t count, const Input& input) {
  Check(!pending && count == 16000, "invalid submission");
  const auto seq = ++impl_->submitted;
  if (seq == 2)
    Check(input.text == "Keep this correction", "missing second-unit input");
  Unit unit;
  unit.seq = unit.frame_id = seq;
  if (impl_->tools) {
    unit.calls.push_back({"lookup", "{}", "tc_000001"});
    if (impl_->text_only)
      return unit;  // A LISTEN unit with only a call.
  }
  unit.speak = true;
  unit.text = "Early text";
  unit.turn_ended = seq == 2;
  pending = unit.audio_pending = true;
  return unit;
}

void Duplex::finish_audio(Unit& unit) {
  Check(pending && unit.audio_pending, "wrong completion");
  pending = unit.audio_pending = false;
  ++drains;
  // A new turn can span several microphone units before it has any PCM.
  if (unit.seq != 1 || !unit.calls.empty())
    unit.pcm = {0.5F};
}

bool Duplex::cut_reply() {
  Check(!pending, "rollback raced the vocoder");
  ++cuts;
  return true;
}

bool Duplex::queue_event(const std::string&, const std::string&, std::string&) {
  return true;  // This cancellation test substitutes the inference engine.
}

bool Duplex::add_tool_output(const std::string&, const std::string&,
                             std::string&) {
  return true;  // A poisoned provider must reject the result before this.
}
}  // namespace mcpmo

namespace {
enum class Cancel { OnListen, OnText, OnAudio, Never };

void ToolDelivery(const mcpmo::Model& model, Cancel when) {
  using gufo::models::minicpmo::Conversation;
  Conversation conversation(model, nullptr,
                            std::make_shared<std::atomic_bool>(true), -1);
  Conversation::Settings settings;
  settings.tools = {R"({"name":"lookup","parameters":{"type":"object"}})"};
  settings.audio_output = when != Cancel::OnListen;
  std::string error;
  const std::vector<float> mic(24000);
  Check(conversation.Configure(settings, &error), "tool configuration failed");
  Check(conversation.AppendAudio(mic, &error), "tool input failed");
  Check(conversation.duplex_reply_ready().value(), "missing tool response");
  bool stop = when == Cancel::OnListen;
  Conversation::Callbacks callbacks;
  callbacks.cancelled = [&] { return stop; };
  callbacks.on_text = [&](std::string_view) {
    stop = when == Cancel::OnText;
    return true;
  };
  callbacks.on_audio = [&](std::span<const float>) {
    Check(!stop, "sent cancelled audio");
    stop = when == Cancel::OnAudio;
    return true;
  };
  Conversation::Reply reply;
  const bool ok = conversation.Respond(settings, callbacks, &reply, &error);
  Check(!pending, "cancel left an undrained callback");
  if (when == Cancel::Never) {
    Check(ok && !reply.cancelled && reply.calls.size() == 1 &&
              reply.calls.front().call_id == "tc_000001",
          "fresh conversation did not deliver the call");
    Check(conversation.AddToolOutput("tc_000001", "done", &error),
          "fresh conversation rejected a valid result");
    return;
  }
  Check(!ok && reply.cancelled && reply.calls.empty(),
        "cancelled tool response did not fail closed");
  Check(error.find("Reopen") != std::string::npos &&
            error.find("tc_000001") == std::string::npos,
        "missing recovery advice or leaked ID");
  Check(!conversation.AddToolOutput("tc_000001", "done", &error),
        "accepted a result for a withheld call");
  Check(
      conversation.ClearAudio(&error) && !conversation.AppendAudio(mic, &error),
      "clear revived a failed conversation");
}
}  // namespace

int main() try {
  using gufo::models::minicpmo::Conversation;
  mcpmo::Model model(mcpmo::Config{});
  Conversation conversation(model, nullptr,
                            std::make_shared<std::atomic_bool>(true), -1);
  std::vector<float> mic(24000);
  std::string error;
  auto step = [&](int expected_turn, bool cancel) {
    Check(conversation.AppendAudio(mic, &error), "append failed");
    Check(conversation.processed_unit().value().turn_id == expected_turn,
          "wrong turn");
    bool stop = false;
    Conversation::Callbacks callbacks;
    callbacks.on_text = [&](std::string_view) {
      stop = cancel;
      return true;
    };
    callbacks.cancelled = [&] { return stop; };
    callbacks.on_audio = [](std::span<const float>) -> bool {
      throw std::runtime_error("unexpected audio delivery");
    };
    Conversation::Reply reply;
    Check(conversation.Respond({}, callbacks, &reply, &error), "reply failed");
    Check(reply.cancelled == cancel && !reply.text.empty(), "wrong status");
  };
  step(1, false);
  Conversation::Annotation note;
  note.sample_start = 24000;
  note.text = "Keep this correction";
  Check(conversation.Annotate(note, &error), "annotation failed");
  step(1, true);
  Check(cuts == 0, "late cancel rewound intervening input");
  step(2, true);
  Check(cuts == 1, "first speaking unit failed to rewind");
  step(3, true);
  Check(cuts == 2 && drains == 4 && !pending, "rollback state did not reset");
  for (auto when :
       {Cancel::OnListen, Cancel::OnText, Cancel::OnAudio, Cancel::Never})
    ToolDelivery(model, when);
  Check(cuts == 2 && drains == 7, "unexpected tool rollback or drain count");
  std::cout << "PASS: cancellation preserves later input, drains audio and "
               "withholds tools\n";
} catch (const std::exception& e) {
  std::cerr << e.what() << '\n';
  return 1;
}
