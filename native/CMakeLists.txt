cmake_minimum_required(VERSION 3.20)
project(MiniCPMO LANGUAGES CXX)

include(GNUInstallDirs)
find_package(Threads REQUIRED)
set(OMNI_SOURCE_DIR "" CACHE PATH "Pinned OpenBMB/llama.cpp-omni checkout")
set(OMNI_BUILD_DIR "" CACHE PATH "Shared libomni build directory")
if(NOT EXISTS "${OMNI_SOURCE_DIR}/tools/omni/omni.h" OR NOT IS_DIRECTORY "${OMNI_BUILD_DIR}/bin")
  message(FATAL_ERROR "Set OMNI_SOURCE_DIR and OMNI_BUILD_DIR to the pinned libomni checkout and build")
endif()

set(OMNI_RUNTIME_DIR "${OMNI_BUILD_DIR}/bin" CACHE PATH "Installed libomni directory")
add_library(Duplex SHARED duplex.cpp tools.cpp)
set_target_properties(Duplex PROPERTIES
  OUTPUT_NAME minicpmo_duplex
  INSTALL_RPATH "${OMNI_RUNTIME_DIR}"
)
target_compile_features(Duplex PUBLIC cxx_std_17)
target_include_directories(Duplex PUBLIC
  "$<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}>"
  "$<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>"
)
target_include_directories(Duplex SYSTEM PRIVATE
  "${OMNI_SOURCE_DIR}/tools/omni" "${OMNI_SOURCE_DIR}/common"
  "${OMNI_SOURCE_DIR}/include" "${OMNI_SOURCE_DIR}/ggml/include"
  "${OMNI_SOURCE_DIR}/vendor"
)
target_link_libraries(Duplex PRIVATE Threads::Threads
  "${OMNI_BUILD_DIR}/bin/libomni.so"
  "${OMNI_BUILD_DIR}/bin/libllama-common.so"
  "${OMNI_BUILD_DIR}/bin/libllama.so"
)
target_link_options(Duplex PRIVATE LINKER:-z,defs)

install(TARGETS Duplex EXPORT MiniCPMO)
install(FILES duplex.hpp tools.hpp DESTINATION "${CMAKE_INSTALL_INCLUDEDIR}")
install(EXPORT MiniCPMO FILE MiniCPMOConfig.cmake NAMESPACE MiniCPMO::
        DESTINATION "${CMAKE_INSTALL_LIBDIR}/cmake/MiniCPMO")

include(CTest)
if(BUILD_TESTING)
  add_executable(test_head test_head.cpp)
  target_compile_features(test_head PRIVATE cxx_std_17)
  target_include_directories(test_head PRIVATE
    "${OMNI_SOURCE_DIR}/tools/omni" "${OMNI_SOURCE_DIR}/ggml/include")
  target_link_libraries(test_head PRIVATE "${OMNI_BUILD_DIR}/bin/libggml-base.so")
  add_test(NAME head_exact COMMAND test_head)
  add_test(NAME head_scalar COMMAND test_head)
  set_tests_properties(head_scalar PROPERTIES ENVIRONMENT "MCPMO_DISABLE_AVX512_HEAD=1")
endif()
