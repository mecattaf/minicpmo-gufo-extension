// Two unplayed speech proposals, each discarded before the next input.
// Control sessions consume the same synthetic PCM and text with forced LISTEN.
#include <duplex.hpp>

#include <algorithm>
#include <array>
#include <cmath>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <utility>

namespace {
void require(bool ok, const char *why) {
    if (!ok) throw std::runtime_error(why);
}

template<class Fn> void reject(Fn fn) {
    try { fn(); }
    catch (const std::logic_error &) { return; }
    throw std::runtime_error("invalid operation accepted");
}

using Cursor = std::pair<int, int>;
void replay(const mcpmo::Model &model, bool cut, std::array<int, 2> &onsets,
            std::array<Cursor, 2> &positions, std::ofstream &trace) {
    mcpmo::Duplex session(model);
    const std::array<float, 16000> silence{};
    int seq = 0;
    require(!session.cut_reply(), "cut without a snapshot");
    auto step = [&](const std::string &text, bool listen) {
        mcpmo::Input in;
        in.seq = ++seq;
        in.text = text;
        in.listen_only = listen;
        in.stream_text = true;
        auto u = session.submit(silence.data(), silence.size(), in);
        require(u.seq == seq && u.frame_id == seq && u.audio_pending == u.speak, "unit order");
        if (u.audio_pending) {
            require(!session.cut_reply(), "cut with pending audio");
            auto wrong = u;
            ++wrong.frame_id;
            reject([&] { session.finish_audio(wrong); });
            session.finish_audio(u);
            reject([&] { session.finish_audio(u); });
        }
        require(!listen || (!u.speak && u.pcm.empty() && u.text.empty()), "non-silent control");
        require(std::all_of(u.pcm.begin(), u.pcm.end(), [](float x){ return std::isfinite(x); }), "bad PCM");
        // Delimit raw text and float32 by size. Exclude all wall-clock measurements.
        trace << cut << ' ' << seq << ' ' << u.speak << ' ' << u.turn_ended << ' ' << u.final
              << ' ' << u.n_past << ' ' << u.context_tokens << ' ' << u.generated_tokens
              << ' ' << u.prefill_tokens << ' ' << u.tts_input_tokens << ' ' << u.text.size()
              << ' ' << u.pcm.size() << '\n' << u.text;
        if (!u.pcm.empty())
            trace.write(reinterpret_cast<const char *>(u.pcm.data()), u.pcm.size() * sizeof(float));
        return u;
    };
    for (int i = 0; i < 3; ++i) step("", true);
    require(!session.cut_reply(), "cut after initial LISTEN");
    const char *prompts[] = {"Count slowly from one through ten.",
                            "Instead count backwards from twenty."};
    for (int i = 0; i < 2; ++i) {
        step(prompts[i], true);
        if (cut) {
            for (int j = 0; j < 8; ++j) {
                if (!step("", false).speak) continue;
                onsets[i] = seq;
                break;
            }
            require(onsets[i] != 0, "missing speech proposal");
            mcpmo::Input bad;
            bad.seq = seq; // stale
            reject([&] { session.submit(silence.data(), silence.size(), bad); });
            reject([&] { session.submit(silence.data(), silence.size() - 1, {}); });
            require(session.cut_reply(), "rollback failed");
            require(!session.cut_reply(), "double cut");
        } else {
            while (seq < onsets[i]) step("", true);
        }
        const auto barrier = step("", true);
        const Cursor pos{barrier.n_past, barrier.context_tokens};
        if (cut) positions[i] = pos;
        else require(positions[i] == pos, "position after cut differs from forced LISTEN");
        require(!session.cut_reply(), "stale snapshot after LISTEN");
        std::cout << "cut=" << cut << " onset=" << onsets[i] << " barrier=" << seq
                  << " position=" << pos.first << " context=" << pos.second << std::endl;
    }
    step("Stop counting. What is two plus two? Give just the number.", true);
    std::string answer;
    bool signal = false;
    for (int i = 0; i < 8; ++i) {
        auto u = step("", false);
        answer += u.text;
        signal |= std::any_of(u.pcm.begin(), u.pcm.end(), [](float x){ return std::abs(x) > 0.008f; });
    }
    std::cout << "recovery cut=" << cut << " answer=" << answer << std::endl;
    require(!answer.empty() && signal, "missing recovery text or audio");
}
} // namespace

int main(int argc, char **argv) try {
    require(argc == 4, "usage: cut-probe MODEL.gguf VOICE.wav NEW_TRACE");
    std::ofstream trace(argv[3], std::ios::binary);
    trace.exceptions(std::ios::failbit | std::ios::badbit);
    mcpmo::Config config;
    config.llm = argv[1];
    config.voice = argv[2];
    config.system = "Please answer in English. Be concise.";
    config.seed = 42;
    mcpmo::Model model(config);
    std::array<int, 2> onsets{};
    std::array<Cursor, 2> positions{};
    replay(model, true, onsets, positions, trace);
    replay(model, false, onsets, positions, trace);
    trace.close();
} catch (const std::exception &e) {
    std::cerr << "rollback probe failed: " << e.what() << '\n';
    return 1;
}
