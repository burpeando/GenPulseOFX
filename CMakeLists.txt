# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
cmake_minimum_required(VERSION 3.25)

project(GenPulseOFX LANGUAGES CXX)

# ============================================================
# Layout inside 01_src:
#
#   01_src/
#     CMakeLists.txt
#     src/                 <- OFX plugin sources
#     openfx/              <- OpenFX SDK (include/, Support/)
#     core/  daemon/  GenPulse/  <- Python bridge + ComfyUI extension (not this target)
#     resources/           <- plugin node icon: studio.burp.genpulse.GenPulseNode.png
#
# If the SDK lives somewhere else, run CMake with
#   -DOFX_SDK_DIR=<path-to-openfx>
# ============================================================

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# ============================================================
# 0. OpenFX SDK paths
# ============================================================
set(OFX_SDK_DIR "${CMAKE_CURRENT_SOURCE_DIR}/openfx"
    CACHE PATH "Root of the OpenFX SDK checkout")

# C API headers
set(OFX_HEADER_DIR ${OFX_SDK_DIR}/include)

# C++ Support Library headers
set(OFX_SUPPORT_HEADER_DIR ${OFX_SDK_DIR}/Support/include)

# ============================================================
# 1. Include the OpenFX C++ Support Library
# ============================================================
add_subdirectory(
    ${OFX_SDK_DIR}/Support/Library
    ${CMAKE_BINARY_DIR}/OpenFXSupport
)

# ============================================================
# 2. Plugin target
# ============================================================
# Thin OFX plugin (strategy A "universal node" for now): it only
#   - declares a fixed pool of clips and parameters,
#   - talks to the local bridge-daemon (named pipe on Windows),
#   - computes an input key and captures frames directly in ComfyUI's input folder.
# It never runs the AI itself, so no extra third-party libraries.
#
# New files dropped into src/ are picked up on the next configure
# (CONFIGURE_DEPENDS re-checks the glob at build time).
file(GLOB_RECURSE GENPULSE_SOURCES CONFIGURE_DEPENDS
    ${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp
)
list(APPEND GENPULSE_SOURCES
    ${CMAKE_CURRENT_SOURCE_DIR}/src/ExrFile.cpp
)
list(REMOVE_DUPLICATES GENPULSE_SOURCES)

add_library(GenPulseOFX SHARED ${GENPULSE_SOURCES})

set_target_properties(GenPulseOFX PROPERTIES
    PREFIX ""
)

if(MSVC)
    # Sources and comments may contain accents (Spanish docs)
    target_compile_options(GenPulseOFX PRIVATE /utf-8)
endif()

# ============================================================
# 3. Headers
# ============================================================
target_include_directories(GenPulseOFX PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${OFX_SUPPORT_HEADER_DIR}
    ${OFX_HEADER_DIR}
)

# ============================================================
# 4. Link against OfxSupport
# ============================================================
# Provides OFX::ImageEffect, OFX::Image, OFX::Clip, ...
target_link_libraries(GenPulseOFX PRIVATE
    OfxSupport
)

add_executable(GenPulseUpdateCheckTests EXCLUDE_FROM_ALL
    tests/test_update_check.cpp
    src/UpdateCheck.cpp
)
add_executable(GenPulseFolderTests EXCLUDE_FROM_ALL
    tests/test_comfy_folder.cpp
    src/CacheKey.cpp
    src/ConfigFile.cpp
)
add_executable(GenPulseStatusMessagesTests EXCLUDE_FROM_ALL
    tests/test_status_messages.cpp
    src/EcgPulse.cpp
    src/StatusMessages.cpp
)
target_include_directories(GenPulseStatusMessagesTests PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
if(MSVC)
    target_compile_options(GenPulseStatusMessagesTests PRIVATE /utf-8)
endif()
add_executable(GenPulseCoreTests EXCLUDE_FROM_ALL
    tests/test_core_cpp.cpp
    src/FrameFile.cpp
    src/CacheKey.cpp
    src/ConfigFile.cpp
    src/DaemonClient.cpp
)
target_include_directories(GenPulseUpdateCheckTests PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${OFX_HEADER_DIR}
)
target_include_directories(GenPulseFolderTests PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${OFX_HEADER_DIR}
)
target_include_directories(GenPulseCoreTests PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${OFX_SUPPORT_HEADER_DIR}
    ${OFX_HEADER_DIR}
)
target_link_libraries(GenPulseCoreTests PRIVATE OfxSupport)
if(MSVC)
    target_compile_options(GenPulseUpdateCheckTests PRIVATE /utf-8)
endif()
if(WIN32)
    target_sources(GenPulseOFX PRIVATE src/WindowTheme.rc)
    target_link_libraries(GenPulseOFX PRIVATE winhttp comctl32 dwmapi windowsapp uxtheme winmm windowscodecs ole32)
    target_link_libraries(GenPulseUpdateCheckTests PRIVATE winhttp)
    add_executable(GenPulseThemeTests EXCLUDE_FROM_ALL
        tests/test_window_theme.cpp
        src/SettingsDialog.cpp
        src/ConfigFile.cpp
        src/WindowTheme.cpp
        src/WindowIcon.cpp
        src/WindowTheme.rc
    )
    target_include_directories(GenPulseThemeTests PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/src
        ${OFX_SUPPORT_HEADER_DIR}
        ${OFX_HEADER_DIR}
    )
    target_link_libraries(GenPulseThemeTests PRIVATE comctl32 dwmapi windowsapp uxtheme ole32 shell32 uuid windowscodecs)
    if(MSVC)
        target_compile_options(GenPulseThemeTests PRIVATE /utf-8)
    endif()
endif()

# Test executables stay out of the default plugin build. Build them with
#   cmake --build . --target genpulse_tests
# and run them with ctest, or use scripts/run-tests.ps1.
enable_testing()
set(GENPULSE_TEST_TARGETS
    GenPulseUpdateCheckTests
    GenPulseFolderTests
    GenPulseStatusMessagesTests
    GenPulseCoreTests
)
add_test(NAME GenPulseUpdateCheckTests COMMAND GenPulseUpdateCheckTests)
add_test(NAME GenPulseFolderTests COMMAND GenPulseFolderTests)
add_test(NAME GenPulseStatusMessagesTests COMMAND GenPulseStatusMessagesTests)
add_test(NAME GenPulseCoreTests COMMAND GenPulseCoreTests)
if(TARGET GenPulseThemeTests)
    list(APPEND GENPULSE_TEST_TARGETS GenPulseThemeTests)
    add_test(NAME GenPulseThemeTests COMMAND GenPulseThemeTests)
endif()
add_custom_target(genpulse_tests DEPENDS ${GENPULSE_TEST_TARGETS})

# ============================================================
# 5. Create the OFX bundle
# ============================================================
# Bundle name must match the binary name:
#   GenPulseOFX.ofx.bundle/Contents/<arch>/GenPulseOFX.ofx
if(WIN32)
    set(OFX_ARCH_DIR Win64)
elseif(APPLE)
    set(OFX_ARCH_DIR MacOS)
else()
    set(OFX_ARCH_DIR Linux-x86-64)
endif()

set(OFX_BUNDLE_DIR
    ${CMAKE_CURRENT_BINARY_DIR}/GenPulseOFX.ofx.bundle
)

add_custom_command(TARGET GenPulseOFX POST_BUILD

    # Create bundle directories
    COMMAND ${CMAKE_COMMAND} -E make_directory
        ${OFX_BUNDLE_DIR}/Contents/${OFX_ARCH_DIR}

    COMMAND ${CMAKE_COMMAND} -E make_directory
        ${OFX_BUNDLE_DIR}/Contents/Resources

    # Copy the compiled plugin
    COMMAND ${CMAKE_COMMAND} -E copy
        $<TARGET_FILE:GenPulseOFX>
        ${OFX_BUNDLE_DIR}/Contents/${OFX_ARCH_DIR}/GenPulseOFX.ofx
)

# Copy resources whenever they change, even if the compiled plugin is unchanged.
if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/resources)
    file(GLOB_RECURSE OFX_RESOURCES CONFIGURE_DEPENDS
        ${CMAKE_CURRENT_SOURCE_DIR}/resources/*.py
        ${CMAKE_CURRENT_SOURCE_DIR}/resources/*.png
        ${CMAKE_CURRENT_SOURCE_DIR}/resources/*.wav
    )
    set(RESOURCE_STAMP ${OFX_BUNDLE_DIR}/Contents/Resources/.copied)
    add_custom_command(
        OUTPUT ${RESOURCE_STAMP}
        COMMAND ${CMAKE_COMMAND} -E copy_directory
            ${CMAKE_CURRENT_SOURCE_DIR}/resources
            ${OFX_BUNDLE_DIR}/Contents/Resources
        COMMAND ${CMAKE_COMMAND} -E touch ${RESOURCE_STAMP}
        DEPENDS ${OFX_RESOURCES}
        VERBATIM
    )
    add_custom_target(ofx_resources DEPENDS ${RESOURCE_STAMP})
    add_dependencies(GenPulseOFX ofx_resources)
endif()

# Python bridge shipped inside the bundle. The plugin finds it next to itself;
# the user does not choose this folder.
file(GLOB_RECURSE BRIDGE_PAYLOAD CONFIGURE_DEPENDS
    ${CMAKE_CURRENT_SOURCE_DIR}/core/*
    ${CMAKE_CURRENT_SOURCE_DIR}/daemon/*
    ${CMAKE_CURRENT_SOURCE_DIR}/GenPulse/*
    ${CMAKE_CURRENT_SOURCE_DIR}/requirements.txt
    ${CMAKE_CURRENT_SOURCE_DIR}/LICENSE
    ${CMAKE_CURRENT_SOURCE_DIR}/openfx/LICENSE.md
    ${CMAKE_CURRENT_SOURCE_DIR}/openfx/Support/LICENSE
)
set(BRIDGE_ROOT ${OFX_BUNDLE_DIR}/Contents/Resources/bridge)
set(BRIDGE_STAMP ${BRIDGE_ROOT}/.copied)
add_custom_command(
    OUTPUT ${BRIDGE_STAMP}
    COMMAND ${CMAKE_COMMAND}
        -DSRC_ROOT=${CMAKE_CURRENT_SOURCE_DIR}
        -DDEST=${BRIDGE_ROOT}
        -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/copy_bridge.cmake
    COMMAND ${CMAKE_COMMAND} -E touch ${BRIDGE_STAMP}
    DEPENDS ${BRIDGE_PAYLOAD} ${CMAKE_CURRENT_SOURCE_DIR}/cmake/copy_bridge.cmake
    COMMENT "Copying the Python bridge into the OFX bundle"
    VERBATIM
)
add_custom_target(bridge_payload DEPENDS ${BRIDGE_STAMP})
add_dependencies(GenPulseOFX bridge_payload)

# ============================================================
# 6. Optional: install the bundle into the system OFX folder
# ============================================================
# Not part of the default build (writing to Program Files needs an
# elevated shell). Run:  cmake --build . --target install_ofx
if(WIN32)
    set(OFX_INSTALL_DIR "$ENV{CommonProgramFiles}/OFX/Plugins"
        CACHE PATH "System OFX plugin folder")

    add_custom_target(install_ofx
        COMMAND ${CMAKE_COMMAND} -E copy_directory
            ${OFX_BUNDLE_DIR}
            ${OFX_INSTALL_DIR}/GenPulseOFX.ofx.bundle
        DEPENDS GenPulseOFX
        COMMENT "Installing GenPulseOFX.ofx.bundle to ${OFX_INSTALL_DIR}"
    )
endif()
