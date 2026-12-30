#pragma once

#include <cstdint>
#include <deque>
#include <set>
#include <string>
#include <vector>

struct omni_context;

namespace mcpmo {

struct Unit;

bool valid_input_text(const std::string &text);
bool context_full(const omni_context *ctx);

struct ToolCall {
    std::string name;
    std::string arguments; // JSON object from the native tool parser
    std::string call_id;   // Session-local ID assigned by libomni
};

// Declare before the owning context so the callback outlives the workers.
// As with Duplex, the caller serializes submissions and tool results.
class Tools {
public:
    Tools() = default;
    Tools(const Tools &) = delete;
    Tools &operator=(const Tools &) = delete;
    bool enabled() const noexcept { return ctx_ != nullptr; }
    void setup(omni_context *ctx, const std::vector<std::string> &functions,
               const std::string &system, const std::string &voice, bool audio);
    bool queue_event(const std::string &id, const std::string &text, std::string &error);
    void begin(std::int64_t seq, const std::string &user_text, bool interrupt);
    void finish(std::int64_t frame_id, Unit &out);
    bool result(const std::string &call_id, const std::string &content, std::string &error);

private:
    omni_context *ctx_ = nullptr;
    std::string input_id_;
    std::vector<ToolCall> calls_;
    enum class Stage { waiting, started, spoken, committed, failed };
    Stage stage_ = Stage::committed;
    int unit_ = -1;
    struct Event { std::string id, text; };
    std::deque<Event> events_;
    std::set<std::string> seen_events_, open_calls_;
    std::string standalone_id_;
    bool delivering_event_ = false;
    std::vector<std::string> starts_, feedback_, results_;
};

} // namespace mcpmo
