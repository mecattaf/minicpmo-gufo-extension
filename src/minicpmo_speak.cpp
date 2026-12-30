#include "minicpmo_speak.hpp"

#include <duplex.hpp>
#include <gufo/ext/audio.hpp>
#include <gufo/ext/gguf_reader.hpp>
#include <gufo/ext/json.hpp>

#include <algorithm>
#include <array>
#include <bit>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <poll.h>
#include <span>
#include <stdexcept>
#include <unistd.h>
#include <vector>

namespace gufo::models::minicpmo {
namespace {
namespace fs = std::filesystem;
using core::GgmlType;
using core::GgufReader;
using InputUnit = std::array<float, 16000>;
static_assert(std::endian::native == std::endian::little);
constexpr auto kQ4 = "MiniCPM-o-5_5-Q4_K_M.gguf";
constexpr auto kQ8 = "MiniCPM-o-5_5-Q8_0.gguf";

struct Component {
  const char* path;
  const char* architecture;
  std::size_t tensors;
};
constexpr Component kAudio[] = {
    {"audio/MiniCPM-o-5_5-audio-F16.gguf", "whisper", 371},
    {"tts/MiniCPM-o-5_5-projector-F16.gguf", "minicpmo-projector", 4},
    {"tts/MiniCPM-o-5_5-tts-F16.gguf", "llama", 197},
    {"token2wav-gguf/causal_hift.gguf", "causal_hift", 246},
    {"token2wav-gguf/encoder.gguf", "upsample_encoder_v2", 206},
    {"token2wav-gguf/flow_extra.gguf", "flow_extra", 5},
    {"token2wav-gguf/flow_matching.gguf", "flow_matching", 394},
    {"token2wav-gguf/prompt_cache.gguf", "t2w_prompt_cache", 5},
};

bool HasTensor(const GgufReader& reader, std::string_view name, GgmlType type,
               const std::vector<std::uint64_t>& shape) {
  const auto* tensor = reader.FindTensor(name);
  return tensor && tensor->type == type && tensor->dimensions == shape;
}

// O5's five-step template has a variable number of prompt frames. Both
// attention caches must use the same length. GGML pads absent axes with 1,
// e.g. the native exporter writes [192] and the Python one writes [192, 1].
bool ValidPromptCache(const GgufReader& reader) {
  const auto* att = reader.FindTensor("prompt_cache.estimator_att_cache");
  if (!att || att->dimensions.size() != 4)
    return false;
  const auto frames = att->dimensions[1];
  if (!frames || frames % 2)
    return false;
  using Shape = std::array<std::uint64_t, 4>;
  const auto matches = [&](std::string_view name, Shape expected) {
    const auto* tensor = reader.FindTensor(name);
    if (!tensor || tensor->type != GgmlType::kF32 ||
        tensor->dimensions.size() > expected.size())
      return false;
    Shape shape{1, 1, 1, 1};
    std::copy(tensor->dimensions.begin(), tensor->dimensions.end(), shape.begin());
    return shape == expected;
  };
  return matches("prompt_cache.spk_cb", {192, 1, 1, 1}) &&
         matches("prompt_cache.conformer_cnn_cache", {512, 6, 1, 1}) &&
         matches("prompt_cache.conformer_att_cache", {128, frames, 8, 10}) &&
         matches("prompt_cache.estimator_cnn_cache", {1024, 2, 80, 2}) &&
         matches("prompt_cache.estimator_att_cache", {128, frames, 640, 2});
}

fs::path Decoder(std::string_view root) {
  fs::path path(root);
  if (fs::is_directory(path)) {
    const bool q4 = fs::is_regular_file(path / kQ4);
    const bool q8 = fs::is_regular_file(path / kQ8);
    if (q4 == q8)
      throw std::invalid_argument("specify one Q4_K_M or Q8_0 decoder GGUF");
    path /= q4 ? kQ4 : kQ8;
  }
  return path;
}

std::unique_ptr<GgufReader> Open(const fs::path& path, std::string_view arch,
                                 std::size_t count) {
  std::string error;
  auto reader = GgufReader::OpenFile(path, &error, {.single_file = true});
  if (!reader || reader->GetMetadataString("general.architecture") != arch ||
      reader->GetTensorCount() != count)
    throw std::invalid_argument("invalid MiniCPM-o 5.5 component " +
                                path.string() + " " + error);
  return reader;
}

void CheckWeights(const fs::path& path) {
  const bool q4 = path.filename() == kQ4;
  if (!q4 && path.filename() != kQ8)
    throw std::invalid_argument("expected an official MiniCPM-o 5.5 GGUF");
  auto llm = Open(path, "qwen35moe", 733);
  const auto type = q4 ? GgmlType::kQ4_K : GgmlType::kQ8_0;
  if (llm->GetMetadataString("general.name") != "MiniCPM-o-5_5" ||
      llm->GetMetadataUint32("general.file_type") != (q4 ? 15U : 7U) ||
      llm->GetMetadataUint32("qwen35moe.block_count") != 40 ||
      !HasTensor(*llm, "token_embd.weight", type, {2048, 248168}) ||
      !HasTensor(*llm, "blk.39.ffn_gate_exps.weight", type, {2048, 512, 256}) ||
      !HasTensor(*llm, "output.weight", q4 ? GgmlType::kQ6_K : type,
                 {2048, 248168}))
    throw std::invalid_argument("decoder does not match the pinned model");
  for (const auto& file : kAudio) {
    auto part = Open(path.parent_path() / file.path, file.architecture,
                     file.tensors);
    if (std::string_view(file.architecture) == "t2w_prompt_cache" &&
        !ValidPromptCache(*part))
      throw std::invalid_argument("expected a matching five-step Token2Wav prompt cache");
  }
}

std::vector<float> ReadWav(const ext::SpeakOptions& options) {
  const fs::path path = options.audio_path;
  const auto size = fs::file_size(path);
  if (!size || size > (256U << 20))
    throw std::invalid_argument("empty WAV or file larger than 256 MiB");
  std::vector<std::byte> bytes(size);
  std::ifstream input(path, std::ios::binary);
  if (!input.read(reinterpret_cast<char*>(bytes.data()),
                  static_cast<std::streamsize>(size)))
    throw std::runtime_error("cannot read " + path.string());
  auto decoded = core::DecodeAudio(
      bytes, {.min_sample_rate = 8000, .max_seconds = 3600, .max_pcm_bits = 32,
              .downmix_mono = true}, options.cancelled);
  if (decoded.sample_rate == 16000)
    return std::move(decoded.samples);
  return core::Resample(decoded.samples, decoded.sample_rate, 16000);
}

// Pipes may deliver partial samples. Accumulate an entire model unit before
// advancing the clock, even during speech and even for all-zero input.
std::size_t ReadLive(InputUnit& unit, const ext::SpeakOptions& options) {
  std::array<std::int16_t, 16000> pcm{};
  auto bytes = std::as_writable_bytes(std::span(pcm));
  std::size_t count = 0;
  while (count < bytes.size()) {
    if (options.cancelled && options.cancelled())
      return 0;
    pollfd input{STDIN_FILENO, POLLIN, 0};
    const int ready = poll(&input, 1, 100);
    if (ready == 0 || (ready < 0 && errno == EINTR))
      continue;
    if (ready < 0)
      throw std::runtime_error("cannot poll PCM input");
    const auto n = read(STDIN_FILENO, bytes.data() + count, bytes.size() - count);
    if (n == 0)
      break;
    if (n < 0) {
      if (errno == EINTR)
        continue;
      throw std::runtime_error("cannot read PCM input");
    }
    count += static_cast<std::size_t>(n);
  }
  if (count % 2)
    throw std::invalid_argument("incomplete PCM16 input sample");
  std::transform(pcm.begin(), pcm.end(), unit.begin(),
                 [](std::int16_t x) { return x / 32768.0F; });
  return count / 2;
}

class AudioOutput {
public:
  explicit AudioOutput(const fs::path& path) : raw_(fs::is_fifo(path)) {
    if (path == "-" || (fs::exists(path) && !raw_ && !fs::is_regular_file(path)))
      throw std::invalid_argument("output must be a WAV path or a PCM FIFO");
    file_.exceptions(std::ios::badbit | std::ios::failbit);
    file_.open(path, std::ios::binary);
    if (!raw_)
      Header();
  }

  void Write(std::span<const float> pcm) {
    if (pcm.empty())
      return;
    if (pcm.size() > (std::numeric_limits<std::uint32_t>::max() - 36) / 2 - samples_)
      throw std::runtime_error("output exceeds WAV capacity");
    std::vector<std::int16_t> encoded;
    encoded.reserve(pcm.size());
    for (const auto x : pcm) {
      if (!std::isfinite(x))
        throw std::runtime_error("nonfinite audio from synthesizer");
      encoded.push_back(static_cast<std::int16_t>(
          std::lrint(std::clamp(x * 32768.0F, -32768.0F, 32767.0F))));
    }
    file_.write(reinterpret_cast<const char*>(encoded.data()),
                static_cast<std::streamsize>(encoded.size() * 2));
    file_.flush();
    samples_ += static_cast<std::uint32_t>(pcm.size());
  }

  void Finish() {
    if (!raw_)
      Header();
    file_.close();
  }
  std::uint32_t samples() const { return samples_; }

private:
  void Header() {
    auto number = [this](std::uint32_t x) {
      file_.write(reinterpret_cast<const char*>(&x), 4);
    };
    file_.seekp(0);
    file_.write("RIFF", 4);
    number(36 + samples_ * 2);
    file_.write("WAVEfmt ", 8);
    number(16);
    number(0x00010001);  // PCM, mono
    number(24000);
    number(48000);
    number(0x00100002);  // two bytes per frame, 16 bits
    file_.write("data", 4);
    number(samples_ * 2);
  }

  bool raw_;
  std::ofstream file_;
  std::uint32_t samples_{};
};

json::Value Metrics(std::size_t index, const mcpmo::Unit& result) {
  auto row = json::Value::object();
  row["unit"] = index;
  row["is_speak"] = result.speak;
  row["final"] = result.final;
  row["text"] = result.text;
  row["pcm_samples"] = result.pcm.size();
  row["generated_tokens"] = result.generated_tokens;
  row["prefill_tokens"] = result.prefill_tokens;
  row["tts_input_tokens"] = result.tts_input_tokens;
  row["n_past"] = result.n_past;
  row["prefill_ms"] = result.prefill_ms;
  row["decode_ms"] = result.decode_ms;
  row["decision_ms"] = result.decision_ms;
  row["total_ms"] = result.total_ms;
  return row;
}

void ValidateOptions(const ext::SpeakOptions& o) {
  if (o.mode != "chat" || o.audio_path.empty() || o.output_path.empty() ||
      !o.text.empty())
    throw std::invalid_argument("use --mode chat --audio WAV_OR_DASH --output WAV_OR_FIFO");
  if (o.voice.empty() || !fs::is_regular_file(o.voice))
    throw std::invalid_argument("--voice must name a reference WAV file");
  if (!o.tools_path.empty() || o.reasoning ||
      !o.projector_path.empty() || o.temperature != 1.0F ||
      o.top_k != 128 || o.language != "en")
    throw std::invalid_argument("the duplex driver uses native sampling and audio components");
  if (o.seed >= std::numeric_limits<std::uint32_t>::max())
    throw std::invalid_argument("--seed must be at most 4294967294");
  if (o.context < 4096 || o.context > 262144)
    throw std::invalid_argument("--context must be between 4096 and 262144");
}

void CheckOutput(const fs::path& out, const fs::path& decoder,
                 const ext::SpeakOptions& o) {
  if (!fs::exists(out))
    return;
  const auto same = [&](const fs::path& path) {
    return fs::equivalent(out, path);
  };
  if (same(decoder) || same(o.voice) ||
      (o.audio_path != "-" && same(o.audio_path)))
    throw std::invalid_argument("output overlaps an input file");
  for (const auto& file : kAudio)
    if (same(decoder.parent_path() / file.path))
      throw std::invalid_argument("output overlaps an audio component");
}
}  // namespace

std::string DecoderPath(std::string_view root) {
  return Decoder(root).string();
}

bool Resolve(std::string_view root, std::string* error) noexcept {
  try {
    CheckWeights(Decoder(root));
    return true;
  } catch (const std::exception& e) {
    if (error)
      *error = e.what();
    return false;
  }
}

bool Probe(std::string_view root) noexcept {
  return Resolve(root, nullptr);
}

int Stream(const ext::SpeakOptions& options, mcpmo::Duplex& session,
           std::span<const float> recording, const char* log_path) {
  const bool live = options.audio_path == "-";
  AudioOutput audio(options.output_path);
  std::ofstream metrics;
  if (log_path && *log_path) {
    if (fs::exists(log_path) && fs::equivalent(log_path, options.output_path))
      throw std::invalid_argument("metrics and audio outputs must differ");
    metrics.exceptions(std::ios::badbit | std::ios::failbit);
    metrics.open(log_path);
  }

  std::size_t units = 0;
  std::size_t trailing = 0;
  std::string text;
  bool speaking = false;
  while (units < options.max_frames) {
    if (options.cancelled && options.cancelled())
      break;
    InputUnit unit{};
    if (live) {
      if (ReadLive(unit, options) == 0)
        break;
    } else if (!recording.empty()) {
      const auto count = std::min(recording.size(), unit.size());
      std::copy_n(recording.begin(), count, unit.begin());
      recording = recording.subspan(count);
    } else {
      // File replay has no microphone silence after EOF. Allow the model
      // three idle seconds to start a reply and finish any active speech.
      if (!speaking && trailing >= 3)
        break;
      ++trailing;
    }
    const auto result = session.step(unit.data(), unit.size());
    if (metrics.is_open())
      metrics << Metrics(units, result).dump() << std::endl;
    ++units;
    audio.Write(result.pcm);
    if (options.format == "json")
      text += result.text;
    else if (!result.text.empty())
      std::cout << result.text << std::flush;
    speaking = result.speak && !result.final;
    if (trailing && result.final && result.speak)
      break;
  }
  audio.Finish();
  if (options.cancelled && options.cancelled())
    return 130;
  if (units == 0)
    throw std::invalid_argument("empty audio input");
  if (options.format == "json") {
    auto summary = json::Value::object();
    summary["units"] = units;
    summary["text"] = text;
    summary["pcm_samples"] = static_cast<std::size_t>(audio.samples());
    summary["sample_rate"] = 24000;
    std::cout << summary.dump();
  }
  std::cout << std::endl;
  return 0;
}

int Speak(const ext::SpeakOptions& options) noexcept {
  try {
    ValidateOptions(options);
    const auto decoder = Decoder(options.model);
    CheckWeights(decoder);
    CheckOutput(options.output_path, decoder, options);
    const char* log_path = std::getenv("MCPMO_METRICS_FILE");
    if (log_path && *log_path)
      CheckOutput(log_path, decoder, options);
    std::vector<float> recording;
    if (options.audio_path != "-")
      recording = ReadWav(options);
    mcpmo::Config config;
    config.llm = decoder.string();
    config.voice = options.voice;
    config.context = static_cast<int>(options.context);
    config.system = options.system;
    if (options.seed)
      config.seed = static_cast<std::uint32_t>(options.seed);
    mcpmo::Duplex session(config);
    return Stream(options, session, recording, log_path);
  } catch (const std::exception& e) {
    std::cerr << "MiniCPM-o 5.5: " << e.what() << '\n';
    return options.cancelled && options.cancelled() ? 130 : 1;
  } catch (...) {
    std::cerr << "MiniCPM-o 5.5: unknown engine error\n";
    return 1;
  }
}

}  // namespace gufo::models::minicpmo
