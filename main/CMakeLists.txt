idf_component_register(SRCS "main.c" "usb_dev.c" "hid_keys.c"
                            "duckscript.c" "duck_vars.c" "duck_keys.c"
                            "attackmode.c" "store.c" "library.c" "duck_run.c" "cmds_duck.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES sapp_core sapp_net tab5_board esp_timer esp_app_format esp_tinyusb usb fatfs)

# Display and log strings are cut to fit on purpose; snprintf truncation is not a bug here.
target_compile_options(${COMPONENT_LIB} PRIVATE -Wno-format-truncation)
