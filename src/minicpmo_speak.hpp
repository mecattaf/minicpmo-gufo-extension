#pragma once

#include <gufo/ext/tts.hpp>
#include <span>

namespace mcpmo {
class Duplex;
}

namespace gufo::models::minicpmo {
std::string DecoderPath(std::string_view root);
bool Probe(std::string_view root) noexcept;
bool Resolve(std::string_view root, std::string* error) noexcept;
int Speak(const ext::SpeakOptions& options) noexcept;
int Stream(const ext::SpeakOptions& options, mcpmo::Duplex& session,
           std::span<const float> recording, const char* log_path);
}  // namespace gufo::models::minicpmo
