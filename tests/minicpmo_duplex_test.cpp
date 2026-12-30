#include "../src/minicpmo_speak.hpp"

#include <duplex.hpp>
#include <gufo/ext/audio.hpp>

#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <unistd.h>

namespace {
void Check(bool ok) {
  if (!ok)
    throw std::runtime_error("MiniCPM-o duplex stream contract failed");
}
}  // namespace

// Deterministic unit fixture for the CLI transport only.
namespace mcpmo {
struct Duplex::Impl {
  int count{};
};
Duplex::Duplex(const Config&) : impl_(std::make_unique<Impl>()) {}
Duplex::~Duplex() = default;
Unit Duplex::step(const float* pcm, std::size_t count,
                  const std::vector<std::uint8_t>&) {
  Check(count == 16000);
  switch (impl_->count++) {
    case 0:
      Check(pcm[0] == 0.125F);
      return {.speak = true, .text = "Hi", .pcm = {0.5F}};
    case 1:
      // The next input arrives even though the previous reply is open.
      Check(pcm[0] == -0.5F && pcm[1] == 0);
      return {};
    case 2:
      Check(pcm[0] == 0);
      return {.speak = true, .final = true, .text = "!", .pcm = {-0.25F}};
    default:
      throw std::runtime_error("stream did not stop after the final unit");
  }
}
}  // namespace mcpmo

int main() {
  namespace fs = std::filesystem;
  namespace model = gufo::models::minicpmo;
  auto dir = fs::temp_directory_path() / ("minicpmo-test-" + std::to_string(getpid()));
  Check(fs::create_directory(dir));
  gufo::ext::SpeakOptions options;
  options.mode = "chat";
  options.audio_path = "fixture.wav";
  options.output_path = (dir / "out.wav").string();
  mcpmo::Duplex session(mcpmo::Config{});
  std::vector<float> recording(16001, 0.125F);
  recording.back() = -0.5F;
  const auto metrics = dir / "metrics.jsonl";
  Check(model::Stream(options, session, recording, metrics.c_str()) == 0);
  Check(!model::Probe(options.output_path));
  std::ifstream input(options.output_path, std::ios::binary);
  std::vector<std::byte> bytes(fs::file_size(options.output_path));
  Check(static_cast<bool>(input.read(reinterpret_cast<char*>(bytes.data()),
                                     static_cast<std::streamsize>(bytes.size()))));
  const auto wav = gufo::core::DecodeAudio(bytes, {});
  Check(wav.sample_rate == 24000 && wav.channels == 1 &&
        wav.samples == std::vector<float>({0.5F, -0.25F}));
  std::ifstream log(metrics);
  std::string row;
  Check(std::getline(log, row) && row.find("\"text\":\"Hi\"") != std::string::npos);
  Check(std::getline(log, row) && row.find("\"is_speak\":false") != std::string::npos);
  Check(std::getline(log, row) && row.find("\"final\":true") != std::string::npos);
  Check(!std::getline(log, row));
  fs::remove(metrics);
  fs::remove(options.output_path);
  fs::remove(dir);
}
