// Offline fixture replay using Gufo audio core and the real extension driver.
#include "../src/microphone.hpp"
#include <nlohmann/json.hpp>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sys/resource.h>
#include <thread>

using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
namespace fs = std::filesystem;
using gufo::models::minicpmo::Microphone;

static double elapsed(Clock::time_point start) {
  return std::chrono::duration<double, std::milli>(Clock::now()-start).count();
}

static std::string picture(mcpmo::Picture value) {
  using P = mcpmo::Picture;
  switch (value) {
    case P::none: return "none";
    case P::accepted: return "accepted";
    case P::missing: return "missing";
    case P::late: return "late";
    case P::future: return "future";
    case P::invalid: return "invalid";
    case P::disabled: return "disabled";
  }
  throw std::logic_error("unexpected picture disposition");
}

static void run(const mcpmo::Model& model, const fs::path& dir, bool pace) {
  const auto opened = Clock::now();
  std::ifstream plan(dir/"plan.json"), mic(dir/"input.s16le", std::ios::binary);
  const auto turns = Json::parse(plan);
  std::ofstream out(dir/"units.jsonl"), audio(dir/"output.s16le", std::ios::binary);
  if (!out || !mic || !audio) throw std::runtime_error("opening fixture files");
  mcpmo::Duplex engine(model);
  Microphone stream;
  std::array<std::int16_t,480> samples;
  std::array<float,480> packet;
  const auto start = Clock::now();
  int seq = 0, turn = 0;
  bool speaking = false;
  std::cout << "session " << dir << " ready " << elapsed(opened) << " ms" << std::endl;
  for (const auto& meta : turns) {
    mcpmo::Input in;
    in.seq = ++seq;
    in.listen_only = meta.value("listen",false);
    in.interrupt = meta.value("interrupt",false);
    in.text = meta.value("text","");
    in.max_slices = meta.value("slices",-1);
    if (meta.contains("image_seq")) in.image_seq = meta.at("image_seq").get<int>();
    if (meta.contains("image")) {
      std::ifstream image(dir/meta.at("image").get<std::string>(),std::ios::binary);
      if (!image) throw std::runtime_error("missing fixture image");
      in.image.assign(std::istreambuf_iterator<char>(image), {});
    }
    const auto due = start + std::chrono::seconds(seq);
    double max_lag = 0;
    for (int i=0;i<50;++i) {
      auto target = due - std::chrono::milliseconds(20*(49-i));
      if (pace) std::this_thread::sleep_until(target);
      max_lag = std::max(max_lag, elapsed(target));
      if (!mic.read(reinterpret_cast<char*>(samples.data()),sizeof(samples)))
        throw std::runtime_error("incomplete microphone fixture");
      for (int j=0;j<480;++j) packet[j]=samples[j]/32768.f;
      auto r = stream.append(engine,packet,in);
      if (bool(r)!=(i==49)) throw std::runtime_error("bad clock");
      if (!r) continue;
      const double now = elapsed(start);
      if (r->seq!=seq || r->frame_id!=seq)
        throw std::runtime_error("unit ordering");
      if (r->speak && !speaking) { ++turn; speaking=true; }
      struct rusage usage{};
      getrusage(RUSAGE_SELF,&usage);
      Json record={{"seq",seq},{"frame_id",r->frame_id},{"start_sample",(seq-1)*24000},
                   {"end_sample",seq*24000},{"text_bytes",in.text.size()},
                   {"image",picture(r->picture)},{"listen_only",in.listen_only},
                   {"speaking",r->speak},{"turn",speaking?turn:0},{"turn_end",r->turn_ended},
                   {"final_pcm",r->final},{"text",r->text},{"samples",r->pcm.size()},
                   {"decision_ms",r->decision_ms},{"unit_ms",r->total_ms},
                   {"complete_ms",now},{"max_lag_ms",max_lag},{"position",r->n_past},{"context",r->context_tokens},
                   {"rss_peak_kib",usage.ru_maxrss}};
      if (r->turn_ended) speaking=false;
      out << record.dump() << std::endl;
      for(float x : r->pcm) {
        auto y = static_cast<std::int16_t>(std::lrint(std::clamp(x*32768.f,-32768.f,32767.f)));
        audio.write(reinterpret_cast<const char*>(&y),2);
      }
      if (!audio || !out) throw std::runtime_error("saving replay");
      if (!r->text.empty()) std::cout << r->text << std::flush;
    }
  }
  std::cout << std::endl;
}

int main(int argc, char **argv) try {
  if(argc<7) throw std::runtime_error("model.gguf voice.wav config.json pace|fast context dir...");
  std::ifstream f(argv[3]);
  auto params=Json::parse(f);
  mcpmo::Config config;
  config.llm=argv[1];
  config.voice=argv[2];
  config.context=std::stoi(argv[5]);
  config.vision=params.value("vision",true);
  config.text_output=params.value("text_output",false);
  config.system=params.value("system","");
  config.startup_listen=params.value("startup",3);
  auto start=Clock::now();
  mcpmo::Model model(config);
  std::cout << "loaded in " << elapsed(start) << " ms" << std::endl;
  for(int i=6;i<argc;++i) run(model,argv[i],std::string(argv[4])=="pace");
  return 0;
} catch(const std::exception& e) {
  std::cerr << "Mixed replay: " << e.what() << '\n';
  return 1;
}
