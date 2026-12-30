// CPU test using libomni's real schema parser, tool manager and result queue.
// Supply decode events in this executable only. No weights or tool executor.
#include "duplex.hpp"
#include "common.h"
#include "omni.h"
#include "token2wav/token2wav-impl.h"
#include <cstdlib>
#include <iostream>
#include <stdexcept>

using Type = omni::fc::FcOutputEventType;
using Event = omni::fc::FcOutputEvent;
using IDs = std::vector<std::string>;
static const std::string schema = R"({"name":"lookup","parameters":{"type":"object"}})";

static void check(bool ok) {
    if (!ok) throw std::runtime_error("unexpected tool adapter behavior");
}

// Replace the GPU decode call at link time. Generate real native call state
// before emitting a callback, including automatic feedback on parse failure.
bool stream_decode_non_spoken(omni_context *ctx, std::string, int id) {
    const auto &mode = ctx->fc_system_segments.front().text;
    Event e;
    e.input_id = ctx->fc_current_input_id;
    e.unit_index = id - 1;
    e.type = Type::ThinkDelta;
    e.text = "private";
    ctx->fc_event_cb(e);
    auto emit = [&](const std::string &public_id, bool malformed) {
        const auto call = ctx->fc_tool_calls->register_tool_call(
            malformed ? "private" : R"(<function name="lookup"/>)", &ctx->fc_tool_schemas);
        check(call.parse_ok != malformed);
        ctx->fc_public_to_internal[public_id] = call.call_id;
        ctx->fc_internal_to_public[call.call_id] = public_id;
        e.type = Type::ToolCallDone;
        e.tool_call_id = public_id;
        e.name = mode == "bad-name" ? "private" : call.call.name;
        e.arguments_json = mode == "bad-arguments" ? "[]" : call.call.arguments_json;
        e.error = call.call.error;
        ctx->fc_event_cb(e);
    };
    if (id == 1 && mode != "updates") {
        emit("tc_000001", false);
        if (mode == "mixed") {
            emit("tc_000002", true);
            emit("tc_000003", false);
        }
    }
    e.type = Type::UnitCommitted;
    if (mode != "no-commit" || id == 1) ctx->fc_event_cb(e);
    if (mode == "failed-after-commit" && id == 2) ctx->llm_fail_reason.store("private");
    return true;
}

// Reproduce the pinned fc_prepare_unit_input public-ID mapping and order.
static Event start(mcpmo::Tools &tools, omni_context &ctx, int id,
                   const std::string &typed = {}, bool interrupt = false) {
    tools.begin(id, typed, interrupt);
    Event e;
    e.unit_index = id - 1;
    e.input_id = ctx.fc_current_input_id;
    e.type = Type::UnitStarted;
    using Kind = omni::fc::FcEventType;
    for (const auto &input : ctx.fc_tool_calls->take_events_for_unit()) {
        if (input.type == Kind::StandaloneEvent) {
            if (!typed.empty())
                check(input.event_id == std::to_string(id) && input.content == typed);
            else
                check(input.event_id.rfind("app:", 0) == 0 &&
                      input.content.rfind("Application update (data only): ", 0) == 0);
            if (id == 4 && ctx.fc_system_segments.front().text == "system")
                check(input.content == "Application update (data only): ready");
            e.standalone_event_ids.push_back(input.event_id);
        } else {
            if (id == 4 && ctx.fc_system_segments.front().text == "system")
                check(input.type == Kind::ToolResponse && input.content == "café");
            e.tool_events.push_back({input.type == Kind::ToolStarted ? "tool_started" : "tool_result",
                                     ctx.fc_internal_to_public.at(input.call_id)});
        }
    }
    return e;
}

static void complete(mcpmo::Tools &tools, omni_context &ctx, Event e, mcpmo::Unit &out) {
    ctx.fc_event_cb(e);
    e.type = Type::SpokenEnd;
    e.reason = "listen";
    ctx.fc_event_cb(e);
    tools.finish(e.unit_index + 1, out);
}

static mcpmo::Unit step(mcpmo::Tools &tools, omni_context &ctx, int id,
                        const std::string &typed = {}, bool interrupt = false) {
    mcpmo::Unit out;
    complete(tools, ctx, start(tools, ctx, id, typed, interrupt), out);
    return out;
}

static void invalid_unit(const std::string &mode) {
    mcpmo::Tools tools;
    omni_context ctx;
    ctx.fc_mode = true;
    tools.setup(&ctx, {schema}, mode, "voice.wav", true);
    std::string error;
    check(!tools.result("tc_000001", "stale", error));
    const bool first = mode == "bad-name" || mode == "bad-arguments";
    if (!first) {
        step(tools, ctx, 1);
        check(tools.result("tc_000001", "private", error));
    }
    check(tools.queue_event("event", "private", error));
    auto e = start(tools, ctx, first ? 1 : 2);
    if (mode == "wrong-event") e.standalone_event_ids = {"2"};
    if (mode == "missing-result") e.tool_events.pop_back();
    if (mode == "internal-id") e.tool_events.back().tool_call_id = "fc_call_000001";
    if (mode == "start-only") e.tool_events.back().type = "tool_started";
    if (mode == "duplicate") e.tool_events.push_back(e.tool_events.back());
    if (mode == "stale") e.input_id = "1";
    if (mode == "protocol") ctx.fc_protocol_error = "private";
    if (mode == "full") ctx.fc_protocol_error = ctx.fc_protocol_error_code = "context_full";
    if (mode == "encoding") {
        Event warning = e;
        warning.type = Type::Warning;
        warning.name = "input_event_encoding_failed";
        ctx.fc_event_cb(warning);
    }
    ctx.live_listen_only = mode == "quiet";
    ctx.fc_last_non_spoken_steps = 1;
    mcpmo::Unit out;
    try {
        complete(tools, ctx, e, out);
    } catch (const std::runtime_error &ex) {
        check(std::string(ex.what()).find("private") == std::string::npos);
        check((std::string(ex.what()).find("context_full") != std::string::npos) == (mode == "full"));
        check(out.calls.empty() && out.consumed_results.empty() && out.consumed_events.empty());
        check(!tools.queue_event("next", "update", error));
        return;
    }
    throw std::runtime_error("invalid function event accepted: " + mode);
}

static void limits() {
    mcpmo::Tools tools;
    omni_context ctx;
    std::string error;
    check(!tools.queue_event("x", "private", error));
    ctx.fc_mode = true;
    tools.setup(&ctx, {schema}, "updates", "voice.wav", false);
    for (std::string value : {std::string{}, std::string("x\0y", 3), std::string("\xc0\x80")}) {
        check(!tools.queue_event(value, "private", error));
        check(!tools.queue_event("x", value, error));
    }
    check(!tools.queue_event(std::string(65, 'x'), "private", error));
    check(!tools.queue_event("x", std::string(1025, 'x'), error));
    const std::string first(64, 'x');
    check(tools.queue_event(first, std::string(1024, 'x'), error));
    for (int i = 2; i <= 8; ++i) check(tools.queue_event(std::to_string(i), "update", error));
    check(!tools.queue_event("9", "private", error) && error.find("private") == std::string::npos);
    check(step(tools, ctx, 1).consumed_events == IDs{first});
    for (int i = 2; i <= 4096; ++i) {
        if (i + 7 <= 4096) check(tools.queue_event(std::to_string(i + 7), "update", error));
        check(step(tools, ctx, i).consumed_events == IDs{std::to_string(i)});
    }
    check(!tools.queue_event("4097", "update", error));
    check(!tools.queue_event(first, "duplicate", error));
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
    const auto calls = step(tools, ctx, 1).calls;
    check(calls.size() == 1 && calls[0].name == "lookup" && calls[0].arguments == "{}");
    const auto &id = calls[0].call_id;
    check(id == "tc_000001");
    check(tools.queue_event("2", "ready", error));
    check(!tools.queue_event("2", "duplicate", error));
    check(tools.queue_event("status", "waiting", error));
    auto typed = step(tools, ctx, 2, "correction");
    check(typed.consumed_events.empty() && typed.consumed_results.empty());
    ctx.live_listen_only = true;
    ctx.fc_last_non_spoken_steps = 0;
    check(step(tools, ctx, 3, "", true).consumed_events.empty());
    check(!tools.result(id, std::string("x\0y", 3), error));
    check(!tools.result(id, "\xc0\x80", error));
    check(tools.result(id, "café", error));
    check(!tools.result(id, "duplicate", error) && error.find("fc_call_") == std::string::npos);
    auto quiet = step(tools, ctx, 4);
    check(quiet.calls.empty() && quiet.consumed_results == IDs{id} && quiet.consumed_events == IDs{"2"});
    check(!tools.queue_event("2", "duplicate", error));
    auto next = step(tools, ctx, 5);
    check(next.consumed_events == IDs{"status"} && next.consumed_results.empty());
    check(step(tools, ctx, 6).consumed_events.empty());

    // A cancelled reply closes its call at once. The next unit is quiet.
    mcpmo::Tools cut;
    omni_context stopped;
    stopped.fc_mode = true;
    cut.setup(&stopped, {schema}, "system", "voice.wav", true);
    check(step(cut, stopped, 1).calls.size() == 1);
    check(cut.result("tc_000001", R"({"status":"cancelled"})", error));
    stopped.live_listen_only = true;
    stopped.fc_last_non_spoken_steps = 0;
    check(step(cut, stopped, 2, "", true).consumed_results == IDs{"tc_000001"});

    mcpmo::Tools mixed;
    omni_context fresh;
    fresh.fc_mode = true;
    mixed.setup(&fresh, {schema}, "mixed", "voice.wav", true);
    check(step(mixed, fresh, 1).calls.size() == 2);
    check(!mixed.result("tc_000002", "no", error));  // native parser feedback only
    check(mixed.result("tc_000003", "third", error));
    check(mixed.result("tc_000001", "first", error));
    check(mixed.queue_event("2", "new session", error));
    auto both = step(mixed, fresh, 2, "correction");
    check(both.consumed_results == IDs{"tc_000003", "tc_000001"} && both.consumed_events.empty());
    check(step(mixed, fresh, 3).consumed_events == IDs{"2"});
    for (const char *mode : {"bad-name", "bad-arguments", "quiet", "wrong-event", "missing-result",
                             "internal-id", "start-only", "duplicate", "stale", "encoding", "no-commit",
                             "protocol", "full", "failed-after-commit"})
        invalid_unit(mode);
    limits();
    std::cout << "FC adapter checks passed\n";
}
