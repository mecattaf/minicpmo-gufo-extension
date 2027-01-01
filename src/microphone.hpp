#pragma once
#include <duplex.hpp>
#include <gufo/ext/audio.hpp>
#include <optional>
#include <span>
#include <stdexcept>
#include <vector>

namespace gufo::models::minicpmo {
// Shared by the provider and fixture replay. The engine gets the input with
// the packet that fills a unit. A packet can span a unit boundary.
class Microphone {
public:
  static constexpr std::size_t kRate = 24000;
  bool open() const noexcept { return !input_.empty(); }
  void clear() { input_.clear(); }
  std::size_t buffered() const noexcept { return input_.size(); }
  std::optional<mcpmo::Unit> append(mcpmo::Duplex& engine,
                                    std::span<const float> pcm,
                                    const mcpmo::Input& input) {
    if (pcm.size() > kRate)
      throw std::invalid_argument("send at most one second per audio append");
    input_.insert(input_.end(), pcm.begin(), pcm.end());
    if (input_.size() < kRate)
      return std::nullopt;
    const auto unit =
        core::Resample(std::span(input_).first(kRate), kRate, 16000);
    input_.erase(input_.begin(), input_.begin() + kRate);
    return engine.submit(unit.data(), unit.size(), input);
  }

private:
  std::vector<float> input_;
};
}  // namespace gufo::models::minicpmo
