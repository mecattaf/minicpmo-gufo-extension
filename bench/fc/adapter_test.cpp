// CPU test using libomni's real schema parser, tool manager and result queue.
// Supply decode events in this executable only. No weights or tool executor.
#include "tools.hpp"
#include "common.h"
#include "omni.h"
#include "token2wav/token2wav-impl.h"
#include <cstdlib>
#include <iostream>
#include <stdexcept>

using Type = omni::fc::FcOutputEventType;
using Event = omni::fc::FcOutputEvent;
static const std::string schema = R"({"name":"lookup","parameters":{"type":"object"}})";

static void check(bool ok) {
    if (!ok) throw std::runtime_error("unexpected tool adapter behavior");
}

// Replace the GPU decode call at link time. A successful callback should
// expose only the parsed request, never Think, wire, or parse-error text.
bool stream_decode_non_spoken(omni_context *ctx, std::string, int id) {
    Event e;
    e.input_id = ctx->fc_current_input_id;
    e.unit_index = id - 1;
    e.type = Type::ThinkDelta;
    e.text = "private";
    ctx->fc_event_cb(e);
    e.type = Type::ToolCallDone;
    if (ctx->fc_system_segments.front().text == "bad-name" ||
        ctx->fc_system_segments.front().text == "bad-arguments") {
        e.name = ctx->fc_system_segments.front().text == "bad-name" ? "private" : "lookup";
        e.arguments_json = e.name == "lookup" ? "[]" : "{}";
        e.tool_call_id = "tc_000001";
    } else if (id == 1) {
        const auto call = ctx->fc_tool_calls->register_tool_call(
            R"(<function name="lookup"/>)", &ctx->fc_tool_schemas);
        check(call.parse_ok);
        e.tool_call_id = "tc_000001";
        ctx->fc_public_to_internal[e.tool_call_id] = call.call_id;
        e.name = call.call.name;
        e.arguments_json = call.call.arguments_json;
    } else {
        e.error = "private parse failure";
    }
    ctx->fc_event_cb(e);
    e.type = Type::UnitCommitted;
    ctx->fc_event_cb(e);
    return true;
}

static void start(mcpmo::Tools &tools, omni_context &ctx, int id) {
    tools.begin(id, "");
    Event e;
    e.unit_index = id - 1;
    e.input_id = ctx.fc_current_input_id;
    e.type = Type::UnitStarted;
    ctx.fc_event_cb(e);
    e.type = Type::SpokenEnd;
    e.reason = "listen";
    ctx.fc_event_cb(e);
}

int main() {
    mcpmo::Tools tools;
    omni_context ctx;
    ctx.fc_mode = true;
    auto reject = [&](std::vector<std::string> input) {
        try {
            tools.setup(&ctx, input, "system", "voice.wav", false);
        } catch (const std::exception &e) {
            check(!tools.enabled() && std::string(e.what()).find("private") == std::string::npos);
            return;
        }
        throw std::runtime_error("invalid setup accepted");
    };
    setenv("OMNI_FC_TRACE", "1", 1);
    reject({schema});
    unsetenv("OMNI_FC_TRACE");
    reject({schema, schema});
    reject({"private"});
    reject({R"({"name":"private\u0000"})"});
    reject({R"({"name":"<private>"})"});
    reject({R"({"name":"private","parameters":{"type":"array"}})"});
    tools.setup(&ctx, {schema}, "system", "voice.wav", false);
    std::string error;
    check(!tools.result("private", "x", error) && error.find("private") == std::string::npos);
    start(tools, ctx, 1);
    const auto calls = tools.finish(1);
    check(calls.size() == 1 && calls[0].name == "lookup" && calls[0].arguments == "{}");
    const auto &id = calls[0].call_id;
    check(id == "tc_000001");
    check(!tools.result(id, std::string("x\0y", 3), error));
    check(!tools.result(id, "\xc0\x80", error));
    check(tools.result(id, "café", error));
    check(!tools.result(id, "duplicate", error) && error.find("fc_call_") == std::string::npos);
    const auto events = ctx.fc_tool_calls->take_events_for_unit();
    check(events.size() == 2 && events.back().content == "café");
    start(tools, ctx, 2);
    check(tools.finish(2).empty());
    for (std::string mode : {"bad-name", "bad-arguments", "quiet"}) {
        mcpmo::Tools other;
        omni_context fresh;
        fresh.fc_mode = true;
        other.setup(&fresh, {schema}, mode, "voice.wav", true);
        check(!other.result(id, "stale", error));
        start(other, fresh, 1);
        fresh.live_listen_only = mode == "quiet";
        fresh.fc_last_non_spoken_steps = 1;
        try {
            other.finish(1);
        } catch (const std::runtime_error &e) {
            check(std::string(e.what()).find("private") == std::string::npos);
            continue;
        }
        throw std::runtime_error("invalid function event accepted");
    }
    std::cout << "FC adapter checks passed\n";
}
