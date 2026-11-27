# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Phase 0 contributors

cmake_minimum_required(VERSION 3.22)
project(vkcap CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(vkcap main.cpp)

target_compile_options(vkcap PRIVATE -O2 -fno-exceptions -fno-rtti)
target_link_libraries(vkcap PRIVATE vulkan android log)
