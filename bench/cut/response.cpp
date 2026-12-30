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
};
Model::Model(const Config&) {}
Duplex::Duplex(const Model&, const SessionOptions&)
    : impl_(std::make_unique<Impl>()) {}
Duplex::~Duplex() = default;

Unit Duplex::submit(const float*, std::size_t count, const Input& input) {
  Check(!pending && count == 16000, "invalid submission");
  const auto seq = ++impl_->submitted;
  if (seq == 2)
    Check(input.text == "Keep this correction", "missing second-unit input");
  Unit unit;
  unit.seq = unit.frame_id = seq;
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
  if (unit.seq != 1)
    unit.pcm = {0.5F};
}

bool Duplex::cut_reply() {
  Check(!pending, "rollback raced the vocoder");
  ++cuts;
  return true;
}

bool Duplex::add_tool_output(const std::string&, const std::string&,
                             std::string&) {
  return false;
}
}  // namespace mcpmo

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
  std::cout
      << "PASS: cancellation preserves later input and drains each callback\n";
} catch (const std::exception& e) {
  std::cerr << e.what() << '\n';
  return 1;
}
