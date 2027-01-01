{
  description = "MiniCPM-o 5.5 duplex conversations for Gufo on Strix Halo";
  # Needs the voice conversation items of gufo-org/gufo#2771. Until Gufo has
  # them, build with --override-input gufo path:/a/checkout/that/does.
  inputs.gufo.url = "github:gufo-org/gufo/32bb4fd5e166847e1568d74acd025118c619227b";
  inputs.nixpkgs.follows = "gufo/nixpkgs";
  nixConfig = {
    extra-substituters = [ "https://gufo.cachix.org" ];
    extra-trusted-public-keys = [
      "gufo.cachix.org-1:rfZe3n4lHINgyoACKzs5EthIZmBNvEyCCtufUpth0PE="
    ];
  };
  outputs = { self, gufo, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      packages = gufo.packages.${system};
      extensionModules = pkgs.callPackage "${gufo}/.devops/nix/extension-modules.nix" { };
      host = packages.release;
      minicpmo-duplex = pkgs.stdenv.mkDerivation {
        pname = "minicpmo-duplex";
        version = "0.2.1";
        src = pkgs.fetchFromGitHub {
          owner = "OpenBMB";
          repo = "llama.cpp-omni";
          rev = "de250a94fbeb31711891e702b12963002bf676a7";
          hash = "sha256-bnF9VKCJBkq5+IT5OaTftezr6TTBnwDFrpzOX6QPE/Q=";
        };
        patches = [ ./packaging/igpu.patch ./packaging/gufo-qwen4.patch ./packaging/diagnostics.patch ./packaging/tts-head.patch ./packaging/fc-listen.patch ./packaging/frame-reuse.patch ./packaging/reply-snapshot.patch ./packaging/fc-window-option.patch ./packaging/t2w-finalized.patch ./packaging/vision-ubatch.patch ./packaging/routed-tiles.patch ./packaging/f0-broadcast.patch ];
        inherit (packages.llama-cpp-reference) nativeBuildInputs buildInputs;
        GUFO_SOURCE_DIR = gufo;
        # Avoid recording the build machine's CPU features in a shared binary.
        GGML_NATIVE = "OFF";
        dontUseCmakeConfigure = true;
        buildPhase = ''
          runHook preBuild
          export JOBS="$NIX_BUILD_CORES" OMNI_SOURCE_DIR="$PWD"
          bash ${./packaging/configure.sh}
          cmake -S ${./native} -B native-build -G Ninja \
            -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$out" \
            -DCMAKE_INSTALL_LIBDIR=lib -DOMNI_SOURCE_DIR="$PWD" \
            -DOMNI_BUILD_DIR="$PWD/build" -DOMNI_RUNTIME_DIR="$out/lib"
          cmake --build native-build
          ctest --test-dir native-build --output-on-failure --no-tests=error
          runHook postBuild
        '';
        installPhase = ''
          runHook preInstall
          cmake --install native-build
          cp -a build/bin/lib*.so* "$out/lib/"
          for lib in "$out"/lib/*.so*; do
            if ! test -L "$lib"; then
              # Keep the toolchain's ROCm and C++ paths. The original CMake
              # build RPATH takes precedence over an appended library path.
              deps=$(patchelf --print-rpath "$lib" | tr ':' '\n' | awk 'index($0, "/nix/store/") == 1' | paste -sd: -)
              patchelf --set-rpath "$out/lib:$deps" "$lib"
            fi
          done
          runHook postInstall
        '';
      };
      modules = (extensionModules.store {
        gufo = host;
        extensions = [ self ];
      }).overrideAttrs { CMAKE_PREFIX_PATH = "${minicpmo-duplex}"; };
    in {
      packages.${system} = {
        inherit host minicpmo-duplex modules;
        default = pkgs.runCommand "gufo-minicpmo-0.2.1" {
          nativeBuildInputs = [ pkgs.makeWrapper ];
          passthru = { inherit host modules minicpmo-duplex; };
          meta.mainProgram = "gufo";
        } ''
          mkdir -p "$out/bin"
          makeWrapper ${host}/bin/gufo "$out/bin/gufo" \
            --set-default OMNI_O5_REQUIRE_PROMPT_CACHE 1 \
            --set-default OMNI_SLICE_CAP 9 \
            --set-default GUFO_EXTENSIONS_DIR ${modules}
          ln -s gufo "$out/bin/gufo-server"
        '';
      };
      formatter.${system} = pkgs.nixfmt-tree;
    };
}
