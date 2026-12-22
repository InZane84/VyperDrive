cmake_minimum_required(VERSION 3.20)
project(rpcs3_vyper LANGUAGES C CXX)

find_package(X11 REQUIRED)

add_library(rpcs3_vyper SHARED
    vyper_bridge.cpp
    "${CMAKE_SOURCE_DIR}/rpcs3/rpcs3_version.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/product_info.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/ps_move_config.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/ps_move_tracker.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/blob_detector.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/wiimote_handler.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/hid_instance.cpp"
    "${CMAKE_SOURCE_DIR}/rpcs3/Input/sdl_instance.cpp"
)

target_include_directories(rpcs3_vyper PRIVATE
    "${VYPERDRIVE_INCLUDE_DIR}"
    "${CMAKE_SOURCE_DIR}"
    "${CMAKE_SOURCE_DIR}/rpcs3"
    "${CMAKE_SOURCE_DIR}/3rdparty/hidapi/hidapi"
    ${X11_INCLUDE_DIR}
)

target_compile_definitions(rpcs3_vyper PRIVATE HAVE_X11)

target_link_options(rpcs3_vyper PRIVATE -fuse-ld=lld)

target_link_libraries(rpcs3_vyper PRIVATE
    rpcs3_emu
    3rdparty::fusion
    ${X11_LIBRARIES}
)

set_target_properties(rpcs3_vyper PROPERTIES
    PREFIX ""
    OUTPUT_NAME "rpcs3_vyper"
    CXX_STANDARD 20
    CXX_STANDARD_REQUIRED ON
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
