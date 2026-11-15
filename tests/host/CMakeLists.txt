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
