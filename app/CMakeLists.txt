cmake_minimum_required(VERSION 3.22)
project(phase0 CXX C ASM)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# NativeActivity glue from the NDK
add_library(native_app_glue STATIC
    ${ANDROID_NDK}/sources/android/native_app_glue/android_native_app_glue.c)
target_include_directories(native_app_glue PUBLIC
    ${ANDROID_NDK}/sources/android/native_app_glue)

add_library(phase0 SHARED
    src/main.cpp
    src/renderpass.cpp
    src/frame.cpp
    src/renderer.cpp)

# Hand-written AArch64. Only for arm64-v8a: the file is A64, not portable, and
# the header falls back to the scalar reference everywhere else.
if(ANDROID_ABI STREQUAL "arm64-v8a")
    target_sources(phase0 PRIVATE src/neon_math_asm.S)
endif()

target_compile_options(phase0 PRIVATE -O2 -fno-exceptions -fno-rtti -Wall)
target_link_libraries(phase0 PRIVATE
    native_app_glue vulkan android log)

# NativeActivity entry point must not be stripped
target_link_options(phase0 PRIVATE "-Wl,--undefined=ANativeActivity_onCreate")
