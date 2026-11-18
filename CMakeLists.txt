cmake_minimum_required(VERSION 3.16)

# Shared components of this repository (tab5_board, sapp_*).
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../../components")

# Build only what EvilDuck's `main` actually requires (recursively), not every component
# found under components/. This keeps the KVM-only capture components (tc358743,
# usb_host_uvc) and, until the on-screen UI milestone, sapp_gfx out of the build.
set(COMPONENTS main)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# The project name is what Sentinel matches when a newer build is installed ("Update") and
# what its update check compares; keep it stable.
project(sentinel-evilduck)

# Built for size, but LVGL's software renderer is what the on-screen UI waits on: -O2 for
# that one component.
idf_component_get_property(lvgl_lib lvgl__lvgl COMPONENT_LIB)
target_compile_options(${lvgl_lib} PRIVATE -O2)
