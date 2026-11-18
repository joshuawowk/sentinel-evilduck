# Unit tests for the pure-C parts of the apps, built for the PC with ASan and UBSan.
#   cmake -S tests/host -B build/host && cmake --build build/host && ctest --test-dir build/host
cmake_minimum_required(VERSION 3.16)
project(sentinel_apps_host_tests C)
set(CMAKE_C_STANDARD 11)
add_compile_options(-Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer -g)
add_link_options(-fsanitize=address,undefined)
enable_testing()

set(KVM ${CMAKE_CURRENT_LIST_DIR}/../../apps/kvm/main)
add_executable(test_hid_keys test_hid_keys.c ${KVM}/hid_keys.c)
target_include_directories(test_hid_keys PRIVATE ${KVM})
add_test(NAME test_hid_keys COMMAND test_hid_keys)

add_executable(test_wol_proto test_wol_proto.c ${KVM}/wol_proto.c)
target_include_directories(test_wol_proto PRIVATE ${KVM})
add_test(NAME test_wol_proto COMMAND test_wol_proto)

add_executable(test_testcard test_testcard.c ${KVM}/testcard_draw.c)
target_include_directories(test_testcard PRIVATE ${KVM})
add_test(NAME test_testcard COMMAND test_testcard ${CMAKE_CURRENT_BINARY_DIR})
add_executable(test_touch_gesture test_touch_gesture.c ${KVM}/touch_gesture.c)
target_include_directories(test_touch_gesture PRIVATE ${KVM})
target_link_libraries(test_touch_gesture PRIVATE m)
add_test(NAME test_touch_gesture COMMAND test_touch_gesture)

add_executable(test_kvm_view test_kvm_view.c ${KVM}/kvm_view.c)
target_include_directories(test_kvm_view PRIVATE ${KVM})
target_link_libraries(test_kvm_view PRIVATE m)
add_test(NAME test_kvm_view COMMAND test_kvm_view)

# EvilDuck: the DuckScript interpreter and its helpers (pure logic).
set(ED ${CMAKE_CURRENT_LIST_DIR}/../../apps/evilduck/main)
add_executable(test_duck_vars test_duck_vars.c ${ED}/duck_vars.c)
target_include_directories(test_duck_vars PRIVATE ${ED})
add_test(NAME test_duck_vars COMMAND test_duck_vars)

add_executable(test_duck_keys test_duck_keys.c ${ED}/duck_keys.c ${ED}/hid_keys.c)
target_include_directories(test_duck_keys PRIVATE ${ED})
add_test(NAME test_duck_keys COMMAND test_duck_keys)

add_executable(test_duckscript test_duckscript.c ${ED}/duckscript.c ${ED}/duck_vars.c ${ED}/duck_keys.c ${ED}/hid_keys.c)
target_include_directories(test_duckscript PRIVATE ${ED})
add_test(NAME test_duckscript COMMAND test_duckscript)

set(NET ${CMAKE_CURRENT_LIST_DIR}/../../components/sapp_net)
add_executable(test_eth_proto test_eth_proto.c ${NET}/eth_proto.c)
target_include_directories(test_eth_proto PRIVATE ${NET})
add_test(NAME test_eth_proto COMMAND test_eth_proto)

set(TC ${CMAKE_CURRENT_LIST_DIR}/../../components/tc358743)
add_executable(test_edid test_edid.c ${TC}/tc358743_edid.c)
target_include_directories(test_edid PRIVATE ${TC}/include)
add_test(NAME test_edid COMMAND test_edid ${CMAKE_CURRENT_BINARY_DIR}/kvm_edid.bin)
find_program(EDID_DECODE edid-decode)
if(EDID_DECODE)
    # edid-decode's conformity check: exits non-zero on failures
    add_test(NAME edid_conformity COMMAND ${EDID_DECODE} -c ${CMAKE_CURRENT_BINARY_DIR}/kvm_edid.bin)
    set_tests_properties(edid_conformity PROPERTIES DEPENDS test_edid)
endif()

# The no-reorder SPS rewrite, on a key frame the KVM's encoder sent (720p test card). ffmpeg,
# when present, is the independent check: its parser must read the new field, and the
# rewritten frame must decode to the same picture.
add_executable(test_h264_sps test_h264_sps.c ${KVM}/h264_sps.c)
target_include_directories(test_h264_sps PRIVATE ${KVM})
set(KEY_IN ${CMAKE_CURRENT_LIST_DIR}/data/kvm_key_720p.h264)
set(KEY_OUT ${CMAKE_CURRENT_BINARY_DIR}/kvm_key_720p_noreorder.h264)
add_test(NAME test_h264_sps COMMAND test_h264_sps ${KEY_IN} ${KEY_OUT})
find_program(FFMPEG ffmpeg)
if(FFMPEG)
    add_test(NAME h264_sps_ffmpeg_reads_it COMMAND sh -c
        "${FFMPEG} -hide_banner -f h264 -i ${KEY_OUT} -c copy -bsf:v trace_headers -f null - 2>&1 | grep -E 'max_num_reorder_frames +[01]+ = 0'")
    add_test(NAME h264_sps_same_picture COMMAND sh -c
        "a=$(${FFMPEG} -hide_banner -loglevel error -f h264 -i ${KEY_IN} -f md5 -) && b=$(${FFMPEG} -hide_banner -loglevel error -f h264 -i ${KEY_OUT} -f md5 -) && echo $a $b && [ -n \"$a\" ] && [ \"$a\" = \"$b\" ]")
    set_tests_properties(h264_sps_ffmpeg_reads_it h264_sps_same_picture PROPERTIES DEPENDS test_h264_sps)
endif()

add_executable(test_vnc_proto test_vnc_proto.c ${KVM}/vnc_proto.c ${KVM}/hid_keys.c)
target_include_directories(test_vnc_proto PRIVATE ${KVM})
add_test(NAME test_vnc_proto COMMAND test_vnc_proto)
# The VNC Authentication response is checked with the same mbedTLS source the firmware
# builds, when an ESP-IDF tree is at hand.
set(IDF_DIR $ENV{IDF_PATH})
if(NOT IDF_DIR)
    set(IDF_DIR $ENV{HOME}/esp/esp-idf-v5.4.1)
endif()
set(MBEDTLS ${IDF_DIR}/components/mbedtls/mbedtls)
if(EXISTS ${MBEDTLS}/library/des.c)
    target_sources(test_vnc_proto PRIVATE ${KVM}/vnc_auth.c ${MBEDTLS}/library/des.c ${MBEDTLS}/library/platform_util.c)
    target_include_directories(test_vnc_proto PRIVATE ${MBEDTLS}/include ${MBEDTLS}/library)
    target_compile_definitions(test_vnc_proto PRIVATE HAVE_MBEDTLS_DES)
    set_source_files_properties(${MBEDTLS}/library/des.c ${MBEDTLS}/library/platform_util.c
                                PROPERTIES COMPILE_OPTIONS "-Wno-error")
endif()
