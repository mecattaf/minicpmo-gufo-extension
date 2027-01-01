// The provider with a scripted engine. No weights, GPU or socket.
#include "../src/minicpmo_realtime.cpp"

#include <functional>
#include <stdexcept>

namespace {
void Check(bool ok, int line = __builtin_LINE()) {
  if (!ok)
    throw std::runtime_error("MiniCPM-o realtime contract failed at line " +
                             std::to_string(line));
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
  int drains = 0;
} script;
}  // namespace

namespace mcpmo {
struct Model::Impl {};
struct Duplex::Impl {
  std::int64_t seq = 0;
  IDs results;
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
  Check(count == 16000 && input.seq == impl_->seq + 1);
  Check(!input.image_seq || *input.image_seq == input.seq);
  auto unit = script.unit(input);
  unit.seq = unit.frame_id = ++impl_->seq;
  unit.consumed_results = std::exchange(impl_->results, {});
  if (input.image_seq && unit.picture == Picture::none)
    unit.picture = Picture::accepted;
  return unit;
}
void Duplex::finish_audio(Unit& unit) {
  Check(unit.audio_pending);
  unit.audio_pending = false;
  ++script.drains;
}
bool Duplex::cut_reply() {
  return false;
}
bool Duplex::add_tool_output(const std::string& id, const std::string& text,
                             std::string& error) {
  if (script.refuse) {
    error = "refused";
    return false;
  }
  script.results.push_back({id, text});
  impl_->results.push_back(id);
  return true;
}
bool valid_picture(const std::vector<std::uint8_t>& file) {
  return file.front() != 0;
}
bool valid_input_text(const std::string& text) {
  return text.find('\0') == std::string::npos;
}
}  // namespace mcpmo

int main() {
  using namespace gufo::models::minicpmo;
  using Voice = gufo::ext::VoiceConversation;
  using Role = Voice::Item::Role;
  using Detail = Voice::ImageDetail;
  using Turn = Voice::Turn;
  const mcpmo::Model model{mcpmo::Config{}};
  const auto busy = std::make_shared<std::atomic_bool>(true);
  const std::vector<float> second(24000);
  std::string error;
  Voice::Settings settings;
  settings.tools = {R"({"name":"lookup","parameters":{"type":"object"}})"};
  const auto open = [&](int slices = 1, int limit = 6) {
    script = {};
    auto voice = std::make_unique<Conversation>(
        model, std::make_unique<mcpmo::Duplex>(model), busy, slices, limit);
    Check(voice->Configure(settings, &error));
    return voice;
  };
  const auto ready = [](const Voice& voice) {
    return voice.duplex_state() == Voice::DuplexState::kReplyReady;
  };
  const auto silent = [](const mcpmo::Input&) { return mcpmo::Unit{}; };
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
  const auto respond = [&](Conversation& voice) {
    Voice::Callbacks callbacks;
    callbacks.on_text = [](std::string_view) { return true; };
    callbacks.on_audio = [](std::span<const float>) { return true; };
    Voice::Reply reply;
    Check(voice.Respond(settings, callbacks, &reply, &error));
    Check(!reply.cancelled);
    return reply;
  };

  // A cancel withholds the calls, closes them for the model and goes on.
  auto voice = open();
  script.unit = calls;
  Check(voice->AppendAudio(second, &error));
  Voice::Reply reply;
  Check(cancel(*voice, reply) && reply.cancelled && reply.calls.empty());
  Check(script.drains == 1);
  const std::string closed = R"({"status":"cancelled"})";
  Check(script.results ==
        std::vector<Result>{{"tc_1", closed}, {"tc_2", closed}});
  Check(voice->Interrupt(&error));  // Gufo calls this after the cancel.

  // The next unit takes that in quietly. Only the client's result is an item.
  Check(voice->AddItem({"item_0", Role::kTool, "tc_0", {{"{}"}}}, &error));
  Check(voice->TakeConsumedItems().empty());
  script.unit = [](const mcpmo::Input& input) {
    Check(input.interrupt);
    return mcpmo::Unit{};
  };
  Check(voice->AppendAudio(std::span(second).first(12000), &error));
  Check(voice->audio_open() && voice->TakeConsumedItems().empty());
  Check(voice->AppendAudio(std::span(second).first(12000), &error));
  Check(voice->TakeConsumedItems() == IDs{"item_0"} && !ready(*voice));
  Check(voice->TakeConsumedItems().empty());

  // Only that one unit is interrupted, and later calls are delivered.
  script.unit = calls;
  Check(voice->AppendAudio(second, &error));
  reply = respond(*voice);
  Check(reply.calls.size() == 2 && reply.calls[0].call_id == "tc_1");
  Check(reply.turn == Turn::kContinues);

  // The unit that ends the turn closes the reply, even without output.
  script.unit = [](const mcpmo::Input&) {
    mcpmo::Unit unit;
    unit.turn_ended = true;
    return unit;
  };
  Check(voice->AppendAudio(second, &error) && ready(*voice));
  Check(respond(*voice).turn == Turn::kEnded);

  // An interruption between units drains the ready reply and closes its calls.
  script.results.clear();
  script.unit = calls;
  Check(voice->AppendAudio(second, &error) && ready(*voice));
  Check(voice->Interrupt(&error) && !ready(*voice));
  Check(script.results.size() == 2 && script.drains == 3);

  // Messages wait through a cleared buffer and the quiet unit that follows an
  // interruption. Other units take one picture and one text, in order, and
  // report an item once they have all of it, also when they stay silent.
  voice = open(2);
  const Voice::ItemPart low{"", {1}, Detail::kLow},
      high{"", {2}, Detail::kHigh}, normal{"", {3}}, broken{"", {0}};
  Check(voice->AddItem({"a", Role::kUser, "", {{"What is "}, {"this?"}, low}},
                       &error));
  Check(voice->AddItem({"b", Role::kSystem, "", {{"Job done"}}}, &error));
  Check(voice->AddItem({"c", Role::kUser, "", {high, normal}}, &error));
  Check(voice->AddItem({"d", Role::kTool, "tc_1", {{"{}"}}}, &error));
  Check(voice->Interrupt(&error));
  std::vector<mcpmo::Input> inputs;
  script.unit = [&](const mcpmo::Input& input) {
    inputs.push_back(input);
    return mcpmo::Unit{};
  };
  Check(voice->AppendAudio(std::span(second).first(12000), &error));
  Check(voice->ClearAudio(&error) && inputs.empty());
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems() == IDs{"d"});
  Check(inputs[0].interrupt && inputs[0].text.empty() && !inputs[0].image_seq);
  inputs.clear();
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems() == IDs{"a"});
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems() == IDs{"b"});
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems() == IDs{"c"});
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems().empty() && !ready(*voice));
  Check(!inputs[0].interrupt && inputs[0].text == "What is this?" &&
        inputs[0].image == low.image && inputs[0].max_slices == 1);
  Check(!inputs[1].interrupt && inputs[1].image == high.image &&
        inputs[1].max_slices == 6 &&
        inputs[1].text == "Application update (data only): Job done");
  Check(inputs[2].text.empty() && inputs[2].image == normal.image &&
        inputs[2].max_slices == 2);
  Check(inputs[3].text.empty() && !inputs[3].image_seq);

  // AddItem refuses what the model cannot take. Nothing of it is kept.
  const auto refuse = [&](const Voice::Item& item) {
    error.clear();
    Check(!voice->AddItem(item, &error) && !error.empty());
  };
  refuse({"e", Role::kUser, "", {}});
  refuse({"e", Role::kUser, "", {{""}}});
  refuse({"e", Role::kUser, "", {{std::string("x\0y", 3)}}});
  refuse({"e", Role::kUser, "", {{"ok"}, normal, {std::string(2049, 'x')}}});
  refuse({"e", Role::kSystem, "", {{std::string(2048, 'x')}}});
  refuse({"e", Role::kSystem, "", {normal}});
  refuse({"e", Role::kUser, "", {{"ok"}, broken}});
  script.refuse = true;
  refuse({"e", Role::kTool, "tc_9", {{"{}"}}});
  script.refuse = false;
  Check(voice->AddItem({"e", Role::kUser, "", {{std::string(2048, 'x')}}},
                       &error));
  for (int i = 0; i < 15; ++i)
    Check(
        voice->AddItem({std::to_string(i), Role::kUser, "", {normal}}, &error));
  refuse({"full", Role::kUser, "", {normal}});
  // Results need no room. The engine bounds them by its open calls.
  Check(voice->AddItem({"f", Role::kTool, "tc_2", {{"{}"}}}, &error));
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems() == IDs{"e", "0", "f"});
  Check(voice->AddItem({"full", Role::kUser, "", {normal}}, &error));

  // Messages may arrive before the session is configured, and without tools.
  settings.tools.clear();
  voice = open(-1, 0);
  Check(!voice->item_features().images);
  refuse({"g", Role::kUser, "", {normal}});
  refuse({"g", Role::kTool, "tc_1", {{"{}"}}});
  Check(voice->AddItem({"g", Role::kSystem, "", {{"Job done"}}}, &error));
  settings.instructions = "Be brief.";
  Check(voice->Configure(settings, &error));
  script.unit = silent;
  Check(voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems() == IDs{"g"});

  // A picture the engine loses, or a failed unit, is never reported.
  voice = open();
  Check(voice->AddItem({"h", Role::kUser, "", {normal}}, &error));
  script.unit = [](const mcpmo::Input&) {
    mcpmo::Unit unit;
    unit.picture = mcpmo::Picture::invalid;
    return unit;
  };
  Check(!voice->AppendAudio(second, &error));
  Check(voice->TakeConsumedItems().empty());
  refuse({"i", Role::kUser, "", {{"Hello"}}});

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
  Check(voice->AppendAudio(second, &error) && !ready(*voice));
  Check(voice->AppendAudio(second, &error) && ready(*voice));
  Check(respond(*voice).turn == Turn::kEnded);

  // If the engine will not close a call, the session ends.
  settings.tools = {R"({"name":"lookup","parameters":{"type":"object"}})"};
  voice = open();
  script.unit = calls;
  Check(voice->AppendAudio(second, &error));
  script.refuse = true;
  reply = {};
  Check(!cancel(*voice, reply) && !voice->AppendAudio(second, &error));
}
