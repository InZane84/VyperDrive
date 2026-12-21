cmake_minimum_required(VERSION 3.20)
project(pyboy_vyper LANGUAGES CXX)

find_package(Python3 COMPONENTS Interpreter Development.Embed NumPy REQUIRED)

add_library(pyboy_vyper SHARED
    vyper_bridge.cpp
)

target_include_directories(pyboy_vyper PRIVATE
    "${VYPERDRIVE_INCLUDE_DIR}"
    ${Python3_INCLUDE_DIRS}
)

target_link_libraries(pyboy_vyper PRIVATE
    Python3::Python
    ${CMAKE_DL_LIBS}
)

set_target_properties(pyboy_vyper PROPERTIES
    PREFIX ""
    CXX_STANDARD 20
    CXX_VISIBILITY_PRESET hidden
)
