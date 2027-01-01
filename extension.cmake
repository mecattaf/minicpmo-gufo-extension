find_package(MiniCPMO CONFIG REQUIRED)

gufo_extension_target(
  NAME gufo_minicpmo
  SOURCES src/minicpmo_provider.cpp src/minicpmo_realtime.cpp src/minicpmo_speak.cpp
  LINK_LIBRARIES gufo_ext_runtime gufo_ext_core MiniCPMO::Duplex
)

gufo_extension_target(
  NAME minicpmo_duplex_test
  SOURCES tests/minicpmo_duplex_test.cpp src/minicpmo_speak.cpp
  LINK_LIBRARIES gufo_ext_runtime gufo_ext_core
)
if(TARGET minicpmo_duplex_test)
  get_target_property(_minicpmo_headers MiniCPMO::Duplex INTERFACE_INCLUDE_DIRECTORIES)
  target_include_directories(minicpmo_duplex_test PRIVATE ${_minicpmo_headers})
  add_test(NAME minicpmo.duplex COMMAND minicpmo_duplex_test)
  set_tests_properties(minicpmo.duplex PROPERTIES LABELS "minicpmo;cpu")
endif()

gufo_extension_target(
  NAME minicpmo_realtime_test
  SOURCES tests/minicpmo_realtime_test.cpp src/minicpmo_speak.cpp
  LINK_LIBRARIES gufo_ext_runtime gufo_ext_core
)
if(TARGET minicpmo_realtime_test)
  get_target_property(_minicpmo_headers MiniCPMO::Duplex INTERFACE_INCLUDE_DIRECTORIES)
  # The test includes the provider, which needs Gufo's generated constants.
  target_include_directories(minicpmo_realtime_test PRIVATE ${_minicpmo_headers}
    "${CMAKE_BINARY_DIR}/extensions/gufo")
  add_test(NAME minicpmo.realtime COMMAND minicpmo_realtime_test)
  set_tests_properties(minicpmo.realtime PROPERTIES LABELS "minicpmo;cpu")
endif()
