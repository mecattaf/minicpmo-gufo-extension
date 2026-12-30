// Standalone llama.cpp-omni FC probe. No tool executor or network calls.
#include "common.h"
#include "omni.h"
#include "token2wav/token2wav-impl.h"
#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <mutex>
#include <thread>

using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
using Type = omni::fc::FcOutputEventType;
using namespace std::chrono_literals;

static void check(bool ok, const std::string &message) {
    if (!ok) throw std::runtime_error(message);
}

static const char tools[] = R"([{"type":"function","function":{
    "name":"get_weather","description":"Look up current weather in a city.",
    "parameters":{"type":"object","properties":{"city":{"type":"string",
    "description":"City name only, without country."}},"required":["city"]}
}}])";

struct Output {
    int started = 0, committed = 0, spoken = 0;
    std::string reason, text, call_id, name, args, error;
    std::vector<std::string> standalone;
    std::vector<omni::fc::FcProcessedToolEvent> receipts;
    bool bad_id = false;
};

// Only consume the public structured call and the spoken channel.
// Never retain non-spoken tokens, intermediate text or tool wire fragments.
static void capture(Output &out, const omni::fc::FcOutputEvent &e, int index) {
    if (e.unit_index != index || e.input_id != std::to_string(index)) out.bad_id = true;
    switch (e.type) {
    case Type::UnitStarted:
        ++out.started;
        out.receipts = e.tool_events;
        out.standalone = e.standalone_event_ids;
        break;
    case Type::SpokenEnd:
        ++out.spoken;
        out.reason = e.reason;
        out.text = e.full_text;
        break;
    case Type::ToolCallDone:
        if (!out.call_id.empty() || !e.error.empty()) out.error = "extra or malformed call";
        out.call_id = e.tool_call_id;
        out.name = e.name;
        out.args = e.arguments_json;
        break;
    case Type::UnitCommitted: ++out.committed; break;
    case Type::Warning: out.error = e.name; break;
    default: break;
    }
}

int main(int argc, char **argv) try {
    const bool talk = argc == 4;
    check(talk || (argc == 5 && std::string(argv[4]) == "--text"),
          "usage: fc-probe MODEL.gguf control|correct OUTPUT.jsonl [--text]");
    const std::string mode = argv[2];
    check(mode == "control" || mode == "correct", "bad scenario");
    check(!std::filesystem::exists(argv[3]), "choose a new output file");
    std::ofstream trace(argv[3]);
    trace.exceptions(std::ios::failbit | std::ios::badbit);
    const auto root = std::filesystem::absolute(argv[1]).parent_path();
    common_params p;
    p.model.path = argv[1];
    p.apm_model = root / "audio/MiniCPM-o-5_5-audio-F16.gguf";
    p.tts_model = root / "tts/MiniCPM-o-5_5-tts-F16.gguf";
    p.projector_model = root / "tts/MiniCPM-o-5_5-projector-F16.gguf";
    p.n_gpu_layers = 999;
    p.n_ctx = 8192;
    p.cpuparams.n_threads = p.cpuparams_batch.n_threads = 4;
    p.sampling.seed = 42;
    common_init();
    const auto tts = (root / "tts").string();
    auto weights = omni_models_load(&p, true, -1, tts);
    check(weights && weights->version == omni::OmniVersion::O5, "O5 load failed");

    std::mutex mutex;
    std::condition_variable ready;
    int index = 0, voiced = 0, audio_id = 0;
    std::vector<float> audio;
    Output out;
    // Destroy the context before any captured worker state.
    std::unique_ptr<omni_context, decltype(&omni_free)> session(
        omni_init_from_models(weights, &p, 1, true, tts, -1, "gpu:0", true, "", true), omni_free);
    auto *ctx = session.get();
    check(ctx && omni_fc_enabled(ctx) && ctx->token2wav_session, "FC initialization failed");
    ctx->token2wav_session->t2w.set_cuda_graphs(false);
    ctx->async = true;
    ctx->force_listen_count = 0;
    std::string error;
    std::vector<omni_context::FcSystemSegment> segments{
        {false, "You are a concise English voice assistant. Use get_weather once for a weather request. "
                "Answer other questions while waiting. Follow the latest user correction. "
                "Never read tool markup or internal fields aloud. Speak in this voice.\n", ""},
        {true, "", root / "assets/ref_audio_en_16k.wav"}};
    if (!omni_fc_setup_session(ctx, tools, segments, talk, true, true, error))
        throw std::runtime_error(error);
    omni_fc_set_event_callback(ctx, [&](const auto &event) { capture(out, event, index); });
    ctx->duplex_unit_cb = [&](int id, const std::vector<float> &pcm, bool) {
        std::lock_guard lock(mutex);
        audio_id = audio_id == 0 ? id : -1;
        audio = pcm;
        ready.notify_one();
    };
    check(omni_duplex_session_begin(ctx, segments.back().audio_path), "system prefill failed");
    check(!omni_fc_queue_tool_result(ctx, "missing", "{}", error), "unknown result accepted");
    trace << Json{{"mode", mode}, {"audio", talk}, {"unknown_rejected", true}} << std::endl;

    std::string call, speech;
    int issued = -1, starts = 0, results = 0;
    const auto start = Clock::now();
    for (; index < (issued < 0 ? 13 : issued + 16); ++index) {
        const auto due = start + (index + 1) * 1s;
        std::this_thread::sleep_until(due);
        const auto begin = Clock::now();
        out = {};
        const int offset = issued < 0 ? -1 : index - issued;
        std::vector<std::string> expected;
        if (offset == 2) {
            omni_fc_queue_standalone_event(ctx, "While we wait, what is two plus two?", "math");
            expected.push_back("math");
        }
        if (mode == "correct" && offset == 5) {
            omni_fc_queue_standalone_event(ctx, "Correction. Ignore the weather result. Say only blue.", "change");
            expected.push_back("change");
        }
        if (offset == 8) {
            const std::string payload = R"({"forecast":"snow","internal":"ZXR948"})";
            if (!omni_fc_queue_tool_result(ctx, call, payload, error)) throw std::runtime_error(error);
            check(!omni_fc_queue_tool_result(ctx, call, payload, error), "duplicate accepted");
        }
        auto wav = "frames/" + std::to_string(std::min(6, index)) + ".wav";
        omni_fc_set_input_id(ctx, std::to_string(index));
        OmniDuplexFrame frame;
        frame.user_seq = index;
        frame.pcm = std::make_shared<std::vector<float>>();
        check(omni_decode_audio_file_to_pcm(wav.c_str(), *frame.pcm) && frame.pcm->size() == 16000,
              "bad fixture");
        auto id = omni_duplex_push_frame(ctx, frame);
        OmniDuplexFrameResult result;
        if (id != index + 1 || !omni_duplex_wait_next_frame(ctx, &result, 15000) ||
            !result.ok || result.frame_id != id || result.user_seq != index ||
            !omni_fc_protocol_error(ctx).empty() || !stream_decode_non_spoken(ctx, "", index + 1) ||
            !omni_fc_protocol_error(ctx).empty() || omni_llm_fail_reason(ctx))
            throw std::runtime_error("unit " + std::to_string(index) + " failed " + omni_fc_protocol_error_code(ctx));
        check(!out.bad_id && out.started == 1 && out.spoken == 1 && out.committed == 1, "unit order");
        check(out.error.empty(), "FC warning " + out.error);
        check(out.standalone == expected, "standalone event reordered or dropped");
        Json row{{"unit", index}, {"decision", out.reason}, {"spoken", out.text},
                 {"standalone", out.standalone}, {"n_past", ctx->n_past}};
        for (const auto &event : out.receipts) {
            check(!call.empty() && event.tool_call_id == call, "incorrect correlation");
            if (event.type == "tool_started" && offset == 1) ++starts;
            else if (event.type == "tool_result" && offset == 8) ++results;
            else throw std::runtime_error("unexpected tool receipt");
            row[event.type] = call;
        }
        if (!out.call_id.empty()) {
            auto args = Json::parse(out.args);
            check(call.empty() && out.name == "get_weather" && args == Json{{"city", "Paris"}},
                  "unexpected call " + out.name + " " + args.dump());
            issued = index;
            call = out.call_id;
            row["request"] = {{"id", call}, {"name", out.name}, {"arguments", args}};
        }
        std::unique_lock lock(mutex);
        check(talk ? (ready.wait_for(lock, 15s, [&] { return audio_id != 0; }) && audio_id == index + 1) : audio_id == 0,
              "failed or misordered audio callback");
        check(std::all_of(audio.begin(), audio.end(), [](float x){ return std::isfinite(x); }), "bad PCM");
        if (std::any_of(audio.begin(), audio.end(), [](float x){ return std::abs(x) > 0.008f; })) ++voiced;
        row["pcm_samples"] = audio.size();
        row["late_ms"] = std::chrono::duration_cast<std::chrono::milliseconds>(begin - due).count();
        row["total_ms"] = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - begin).count();
        if (offset == 8) row["duplicate_rejected"] = true;
        audio_id = 0;
        speech += out.text;
        trace << row << std::endl;
    }
    check(issued >= 0 && starts == 1 && results == 1 && (talk ? voiced > 0 : voiced == 0), "missing request, receipt or audio");
    for (auto tag : {"<think", "<tool", "<function", "get_weather", "ZXR948", "tc_000", "{", "}"})
        check(speech.find(tag) == std::string::npos, "raw markup or sentinel in speech");
    trace << Json{{"protocol_ok", true}, {"voiced_units", voiced}} << std::endl;
    return 0;
} catch (const std::exception &e) {
    std::cerr << "FC probe failed: " << e.what() << '\n';
    return 1;
}
