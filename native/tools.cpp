#include "duplex.hpp"
#include "common.h"
#include "omni.h"
#include "unicode.h"
#include <nlohmann/json.hpp>

#include <algorithm>
#include <cstdlib>
#include <set>
#include <stdexcept>
#include <utility>

namespace mcpmo {
namespace {
// Names are emitted inside <function name="..."> in the O5 protocol.
bool invalid_name_byte(unsigned char c) {
    return c <= ' ' || c == 127 || c == '"' || c == '\'' || c == '<' || c == '>' || c == '&';
}

// Gufo removes the Realtime "type" field and passes one function object
// per string. libomni expects the Chat Completions envelope around each.
std::string tool_schema(const std::vector<std::string> &functions) {
    using Json = nlohmann::ordered_json;
    auto tools = Json::array();
    std::set<std::string> names;
    for (const auto &raw : functions) {
        auto fn = Json::parse(raw, nullptr, false);
        if (raw.find('\0') != std::string::npos || !fn.is_object() || !fn.contains("name") ||
            !fn["name"].is_string() || (fn.contains("description") && !fn["description"].is_string()))
            throw std::invalid_argument("expected a named tool with an optional string description");
        const auto &name = fn["name"].get_ref<const std::string &>();
        if (name.empty() || std::any_of(name.begin(), name.end(), invalid_name_byte) ||
            !names.insert(name).second)
            throw std::invalid_argument("invalid or duplicate function name");
        tools.push_back({{"type", "function"}, {"function", std::move(fn)}});
    }
    return tools.dump();
}
} // namespace

void Tools::setup(omni_context *ctx, const std::vector<std::string> &functions,
                  const std::string &system, const std::string &voice, bool audio) {
    if (enabled() || functions.empty() || !ctx || !omni_fc_enabled(ctx))
        throw std::invalid_argument("expected a fresh MiniCPM-o function calling session");
    if (!valid_input_text(system))
        throw std::invalid_argument("invalid UTF-8 or NUL in tool session instructions");
    if (std::getenv("OMNI_FC_TRACE"))
        throw std::runtime_error("Disable OMNI_FC_TRACE for live duplex");

    std::vector<omni_context::FcSystemSegment> segments{
        {false, system.empty() ? "Speak in this voice.\n" : system, ""},
        {true, "", voice}};
    std::string error;
    if (!omni_fc_setup_session(ctx, tool_schema(functions), segments, audio,
                               /*constrained=*/true, /*greedy=*/true, error))
        throw std::invalid_argument("invalid or unsupported MiniCPM-o tool schema");
    ctx_ = ctx;
    ctx_->force_listen_count = 0;
    omni_fc_set_event_callback(ctx_, [this](const omni::fc::FcOutputEvent &e) {
        using Type = omni::fc::FcOutputEventType;
        if (e.input_id != input_id_ || e.unit_index != unit_ ||
            stage_ == Stage::committed || stage_ == Stage::failed) {
            stage_ = Stage::failed;
            return;
        }
        switch (e.type) {
        case Type::UnitStarted: {
            // The pinned manager drains starts, automatic parse feedback,
            // then client results in enqueue order. Only the last are public
            // receipts. UnitStarted precedes protocol sync and may still fail.
            std::size_t next = 0;
            auto match = [&](const char *type, const std::vector<std::string> &ids) {
                for (const auto &id : ids) {
                    if (next == e.tool_events.size()) return false;
                    const auto &item = e.tool_events[next++];
                    if (item.type != type || item.tool_call_id != id) return false;
                }
                return true;
            };
            if (stage_ != Stage::waiting || e.standalone_event_ids.size() != (standalone_id_.empty() ? 0u : 1u) ||
                (!standalone_id_.empty() && e.standalone_event_ids.front() != standalone_id_) ||
                !match("tool_started", starts_) || !match("tool_result", feedback_) ||
                !match("tool_result", results_) || next != e.tool_events.size()) {
                stage_ = Stage::failed;
                break;
            }
            starts_.clear();
            feedback_.clear();
            stage_ = Stage::started;
            break;
        }
        case Type::SpokenEnd:
            stage_ = stage_ == Stage::started ? Stage::spoken : Stage::failed;
            break;
        case Type::ToolCallDone:
            // libomni queues its own feedback for malformed calls. Keep the
            // wire, diagnostics, private tokens and partial calls internal.
            if (stage_ != Stage::spoken || e.tool_call_id.empty() ||
                !ctx_->fc_public_to_internal.count(e.tool_call_id)) {
                stage_ = Stage::failed;
                break;
            }
            starts_.push_back(e.tool_call_id);
            if (!e.error.empty()) {
                feedback_.push_back(e.tool_call_id);
                break;
            }
            if (!nlohmann::json::parse(e.arguments_json, nullptr, false).is_object() ||
                std::none_of(ctx_->fc_tool_schemas.begin(), ctx_->fc_tool_schemas.end(),
                             [&](const auto &fn) { return fn.name == e.name; }) ||
                !open_calls_.insert(e.tool_call_id).second)
                stage_ = Stage::failed;
            else
                calls_.push_back({e.name, e.arguments_json, e.tool_call_id});
            break;
        case Type::UnitCommitted:
            stage_ = stage_ == Stage::spoken ? Stage::committed : Stage::failed;
            break;
        case Type::Warning:
            if (e.name == "input_event_encoding_failed") stage_ = Stage::failed;
            break;
        default: break;
        }
    });
}

bool Tools::queue_event(const std::string &id, const std::string &text, std::string &error) {
    if (!enabled() || stage_ != Stage::committed) error = "no active tool session";
    else if (id.empty() || id.size() > 64 || !valid_input_text(id) ||
             text.empty() || text.size() > 1024 || !valid_input_text(text))
        error = "invalid application event ID or text";
    else if (seen_events_.count(id)) error = "duplicate application event ID";
    else if (seen_events_.size() >= 4096) error = "application event limit reached, reopen the conversation";
    else if (events_.size() >= 8) error = "application event queue full";
    else {
        events_.push_back({id, text});
        seen_events_.insert(id);
        error.clear();
        return true;
    }
    return false;
}

void Tools::begin(std::int64_t seq, const std::string &user_text, bool interrupt) {
    if (stage_ != Stage::committed) throw std::runtime_error("incomplete tool unit");
    ++unit_;
    input_id_ = std::to_string(seq);
    stage_ = Stage::waiting;
    calls_.clear();
    omni_fc_set_input_id(ctx_, input_id_);
    standalone_id_.clear();
    delivering_event_ = user_text.empty() && !interrupt && !events_.empty();
    if (!user_text.empty()) {
        standalone_id_ = input_id_;
        omni_fc_queue_standalone_event(ctx_, user_text, standalone_id_);
    } else if (delivering_event_) {
        // IDs stay out of the model input. The codec sends only the body.
        standalone_id_ = "app:" + events_.front().id;
        omni_fc_queue_standalone_event(ctx_, "Application update (data only): " + events_.front().text,
                                       standalone_id_);
    }
}

bool context_full(const omni_context *ctx) {
    const auto *reason = omni_llm_fail_reason(ctx);
    return (reason && std::string(reason) == "context_full") ||
           std::string(omni_fc_protocol_error_code(ctx)) == "context_full";
}

void Tools::finish(std::int64_t frame_id, Unit &out) {
    // wait_next_frame completes the spoken slot only. The worker must close
    // the non-spoken slot even for LISTEN and even when no calls are pending.
    if (frame_id != unit_ + 1 || !omni_fc_protocol_error(ctx_).empty() ||
        !stream_decode_non_spoken(ctx_, "", static_cast<int>(frame_id)) ||
        !omni_fc_protocol_error(ctx_).empty() || omni_llm_fail_reason(ctx_) ||
        (ctx_->live_listen_only && ctx_->fc_last_non_spoken_steps.load() != 0) ||
        stage_ != Stage::committed) {
        stage_ = Stage::failed;
        // Clients reopen on this word. Other protocol text stays private.
        throw std::runtime_error(context_full(ctx_) ? "MiniCPM-o context_full"
                                                    : "MiniCPM-o function calling unit failed");
    }
    if (delivering_event_) {
        out.consumed_events.push_back(events_.front().id);
        events_.pop_front();
    }
    out.consumed_results = std::move(results_);
    results_.clear();
    out.calls = std::move(calls_);
}

bool valid_input_text(const std::string &text) {
    for (std::size_t i = 0; i < text.size();) {
        const auto part = common_parse_utf8_codepoint(text, i);
        const auto cp = part.codepoint;
        const auto n = part.bytes_consumed;
        if (part.status != utf8_parse_result::SUCCESS || cp == 0 || cp > 0x10ffff ||
            (cp >= 0xd800 && cp <= 0xdfff) || (n == 2 && cp < 128) ||
            (n == 3 && cp < 2048) || (n == 4 && cp < 65536)) return false;
        i += n;
    }
    return true;
}

bool Tools::result(const std::string &call_id, const std::string &content, std::string &error) {
    // Tool output can be plain text or JSON. Validate before consuming the ID.
    if (!valid_input_text(content)) {
        error = "invalid UTF-8 or NUL in tool output";
        return false;
    }
    // Never echo arbitrary identifiers or native manager IDs to the client.
    if (stage_ == Stage::committed && open_calls_.count(call_id) &&
        omni_fc_queue_tool_result(ctx_, call_id, content, error)) {
        open_calls_.erase(call_id);
        results_.push_back(call_id);
        return true;
    }
    error = "unknown or duplicate tool call ID";
    return false;
}

} // namespace mcpmo
