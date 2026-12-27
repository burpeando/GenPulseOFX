# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Copies the Python bridge into the OFX bundle.
# Invoked at build time: cmake -DSRC_ROOT=... -DDEST=... -P copy_bridge.cmake

if(NOT SRC_ROOT OR NOT DEST)
    message(FATAL_ERROR "copy_bridge.cmake needs SRC_ROOT and DEST")
endif()

file(REMOVE_RECURSE "${DEST}")
file(MAKE_DIRECTORY "${DEST}")

file(GLOB_RECURSE _bridge_files
    LIST_DIRECTORIES false
    "${SRC_ROOT}/core/*"
    "${SRC_ROOT}/daemon/*"
    "${SRC_ROOT}/GenPulse/*"
)

foreach(_file IN LISTS _bridge_files)
    if(_file MATCHES "__pycache__|[.]pyc$")
        continue()
    endif()
    file(RELATIVE_PATH _rel "${SRC_ROOT}" "${_file}")
    get_filename_component(_dir "${DEST}/${_rel}" DIRECTORY)
    file(MAKE_DIRECTORY "${_dir}")
    file(COPY "${_file}" DESTINATION "${_dir}")
endforeach()

if(EXISTS "${SRC_ROOT}/requirements.txt")
    file(COPY "${SRC_ROOT}/requirements.txt" DESTINATION "${DEST}")
endif()

file(COPY "${SRC_ROOT}/LICENSE" DESTINATION "${DEST}")
configure_file("${SRC_ROOT}/openfx/LICENSE.md" "${DEST}/OPENFX-LICENSE.md" COPYONLY)
configure_file("${SRC_ROOT}/openfx/Support/LICENSE" "${DEST}/OPENFX-SUPPORT-LICENSE" COPYONLY)
