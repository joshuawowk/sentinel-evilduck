/*
 * Sentinel EvilDuck: the Tab5 as a USB rubber-ducky / BadUSB keystroke injector.
 *
 * USB-C presents the Tab5 to a target computer as a USB HID keyboard (and pointer); a
 * DuckScript payload is typed into the target as if a person were at the keyboard. Control
 * is over Wi-Fi (web interface and the network console) and on the Tab5's own screen.
 *
 * Ported from cifertech's EvilDuck (ESP32-S3, MIT). See docs/evilduck/.
 *
 * The USB-C HID gadget (usb_dev.c / hid_keys.c) is the KVM's, copied here verbatim; the
 * "kvm_" prefix is that gadget's output API. A later change factors it into a shared
 * component (see docs/evilduck/README.md).
 */
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "board.h"
#include "sapp.h"
#include "sapp_auth.h"
#include "sapp_net.h"
#include "sapp_settings.h"
#include "usb_dev.h"
#include "attackmode.h"
#include "store.h"
#include "duck_run.h"
#include "cmds_duck.h"
#include "web.h"

static const char *TAG = "evilduck";

static const sapp_info_t APP = {.name = "Sentinel EvilDuck", .id = "evilduck"};

static void evilduck_exit(void)
{
    /* Give USB-C back to the console and leave the Wi-Fi network cleanly before the
     * launcher restarts into another firmware. */
    net_stop_for_launch();
}

void app_main(void)
{
    sapp_init(&APP);                /* first: USB PHY back to the console, NVS, settings, console */
    sapp_on_exit(evilduck_exit);
    net_register_cmds();
    usbdev_init();                  /* early: the start-up grace counts from here; registers usb/hid/jiggle */
    attackmode_init();              /* HID on, storage off — reset every boot */
    duck_run_init();
    duck_register_cmds();           /* duck ..., attackmode ... */

    esp_err_t err = board_init();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "board init failed: %s", esp_err_to_name(err));
    }

    /* The card first, then the radio: evilduck.ini may set the Wi-Fi network, and the card
     * (SDMMC slot 0) and the C6 (slot 1) share a host that must not be brought up twice. */
    if (board_sd_mount() == ESP_OK) {
        sapp_sdcfg_import(BOARD_SD_MOUNT);
    }
    store_init();                   /* SD script directory, after the card is mounted */
    char pw[65];
    sapp_auth_password(pw, sizeof(pw));     /* make one now, so it can be shown later */
    net_start();
    netcon_start();
    net_mdns_start();               /* http://sentinel-evilduck.local */
    web_start();

    ESP_LOGI(TAG, "Sentinel EvilDuck up (USB-C HID to target; control over Wi-Fi/console)");
}
