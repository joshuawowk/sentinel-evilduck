# ESP-IDF 6 moved cJSON (json) into the component registry (main/idf_component.yml);
# 5.4.1 still has it built in as json.
if(IDF_VERSION_MAJOR GREATER_EQUAL 6)
    set(ed_json espressif__cjson)
else()
    set(ed_json json)
endif()

idf_component_register(SRCS "main.c" "usb_dev.c" "hid_keys.c" "hid_locale.c"
                            "duckscript.c" "duck_vars.c" "duck_keys.c"
                            "attackmode.c" "store.c" "library.c" "duck_run.c" "cmds_duck.c"
                            "web.c" "auth_guard.c"
                            "ui_evilduck.c" "ui_wifi.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES sapp_core sapp_net sapp_gfx tab5_board esp_timer esp_app_format esp_tinyusb usb fatfs
                                     esp_http_server ${ed_json})

# Display and log strings are cut to fit on purpose; snprintf truncation is not a bug here.
target_compile_options(${COMPONENT_LIB} PRIVATE -Wno-format-truncation)

# The web client: one HTML file, gzipped at build time and served as it is.
set(WEB_SRC ${CMAKE_CURRENT_LIST_DIR}/../web/index.html)
if(NOT EXISTS ${WEB_SRC})
    # Only while the client is being written: a page that says so.
    set(WEB_SRC ${CMAKE_CURRENT_BINARY_DIR}/placeholder.html)
    file(WRITE ${WEB_SRC} "<!doctype html><title>Sentinel EvilDuck</title><p>The web client is missing from this build.")
endif()
set(WEB_GZ ${CMAKE_CURRENT_BINARY_DIR}/index.html.gz)
add_custom_command(OUTPUT ${WEB_GZ}
                   COMMAND ${python} -c "import gzip,sys; open(sys.argv[2],'wb').write(gzip.compress(open(sys.argv[1],'rb').read(),9,mtime=0))" ${WEB_SRC} ${WEB_GZ}
                   VERBATIM
                   DEPENDS ${WEB_SRC}
                   COMMENT "Compressing the web client")
add_custom_target(ed_web DEPENDS ${WEB_GZ})
add_dependencies(${COMPONENT_LIB} ed_web)
target_add_binary_data(${COMPONENT_LIB} ${WEB_GZ} BINARY)
