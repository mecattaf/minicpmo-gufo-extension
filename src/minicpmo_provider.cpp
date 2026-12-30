#include "minicpmo_speak.hpp"

#include <gufo/ext/generated/minicpmo_constants.hpp>
#include <gufo/ext/registry.hpp>

void minicpmo_register(gufo::ext::Registry&) {}

void minicpmo_duplex_register(gufo::ext::Registry& registry) {
  namespace model = gufo::models::minicpmo;
  registry.AddProvider(
      gufo::ext::generated::extension_minicpmo::kProvider_minicpmo_duplex);
  // Only the chat driver consumes a continuous microphone stream.
  registry.AddTtsProvider({.id = "minicpmo-duplex",
                           .probe = &model::Probe,
                           .resolve = &model::Resolve,
                           .speak_driver = &model::Speak});
}
