cmake_minimum_required(VERSION 3.16)

# Shared components come from the sentinel-components submodule at components/ (sapp_*,
# tab5_board). ESP-IDF adds a project's components/ dir to the search path automatically;
# run `git submodule update --init` after cloning.

# Build only what EvilDuck's `main` actually requires (recursively), not every component
# found under components/ (keeps the KVM-only capture components out of the build).
set(COMPONENTS main)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# The project name is what Sentinel matches when a newer build is installed ("Update") and
# what its update check compares; keep it stable.
project(sentinel-evilduck)

# Built for size, but LVGL's software renderer is what the on-screen UI waits on: -O2 for it.
idf_component_get_property(lvgl_lib lvgl__lvgl COMPONENT_LIB)
target_compile_options(${lvgl_lib} PRIVATE -O2)
