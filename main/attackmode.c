#include "attackmode.h"
#include "esp_log.h"
#include <ctype.h>
#include <string.h>

static const char *TAG = "evilduck.attack";

static bool s_hid = true;        /* HID on at every boot, like the original */
static bool s_storage = false;   /* never actually on: USB MSC is not implemented here */

void attackmode_init(void)
{
    s_hid = true;
    s_storage = false;
}

bool attackmode_hid(void)     { return s_hid; }
bool attackmode_storage(void) { return s_storage; }

void attackmode_apply(const char *modes)
{
    char up[64];
    size_t i = 0;
    for (; modes[i] && i < sizeof(up) - 1; i++) {
        up[i] = (char)toupper((unsigned char)modes[i]);
    }
    up[i] = 0;

    if (strstr(up, "OFF")) {
        s_hid = false;
        s_storage = false;
        ESP_LOGI(TAG, "attack mode off");
        return;
    }
    bool want_hid = strstr(up, "HID") || strstr(up, "KEYBOARD");
    bool want_storage = strstr(up, "STORAGE") || strstr(up, "MSC") || strstr(up, "DISK");
    if (!want_hid && !want_storage) {
        want_hid = true;    /* an unrecognised argument still turns HID on */
    }
    s_hid = want_hid;
    if (want_storage) {
        ESP_LOGW(TAG, "ATTACKMODE storage requested, but USB mass storage is not supported in this build");
    }
    s_storage = false;
    ESP_LOGI(TAG, "attack mode: hid %s", s_hid ? "on" : "off");
}

const char *attackmode_str(void)
{
    return s_hid ? "hid" : "off";
}
