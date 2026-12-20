add_library(pcsx2_vyper SHARED
    vyper_bridge.cpp
)

target_include_directories(pcsx2_vyper PRIVATE
    ${CMAKE_SOURCE_DIR}/pcsx2
    ${CMAKE_SOURCE_DIR}/common
    "${VYPERDRIVE_INCLUDE_DIR}"
)

target_link_libraries(pcsx2_vyper PRIVATE
    PCSX2_FLAGS
    PCSX2
    common
)

set_target_properties(pcsx2_vyper PROPERTIES
    PREFIX ""
    CXX_STANDARD 20
    CXX_VISIBILITY_PRESET hidden
)

target_link_options(pcsx2_vyper PRIVATE -Wl,--no-undefined)
