/*
 * Wi-Fi set-up on the Tab5's screen: scan, pick a network, type its password on the
 * on-screen keyboard, join. Scanning and joining block for seconds, so they run on a worker
 * task; the UI only shows progress (LVGL calls happen under gfx_lock()).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lvgl.h"
#include "gfx.h"
#include "sapp_net.h"
#include "ui_evilduck.h"

#define C_BG     0x0d1117
#define C_CARD   0x161b22
#define C_LINE   0x30363d
#define C_TEXT   0xe6edf3
#define C_MUTED  0x8b949e
#define C_ACCENT 0x2f81f7
#define C_BAD    0xf85149

#define MAX_APS 20

static lv_obj_t *s_panel, *s_list, *s_status, *s_pw_box, *s_pw, *s_kb, *s_ssid_label;
static net_ap_t s_aps[MAX_APS];
static char s_ssid[33];
static volatile bool s_busy;

static lv_obj_t *label(lv_obj_t *parent, const char *text, const lv_font_t *font, uint32_t color)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_label_set_text(l, text);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    return l;
}

static void set_status(const char *text, uint32_t color)
{
    lv_label_set_text(s_status, text);
    lv_obj_set_style_text_color(s_status, lv_color_hex(color), 0);
}

/* Closing never waits: a scan or a join still running finds the panel gone (both look at
 * s_panel under gfx_lock() before touching it) and only clears s_busy. */
static void close_panel(lv_event_t *e)
{
    (void)e;
    lv_obj_delete(s_panel);
    s_panel = NULL;
}

/* ---- joining ---- */

static void join_task(void *arg)
{
    char *pass = arg;
    esp_err_t e = net_connect(s_ssid, pass, 20000);
    free(pass);
    gfx_lock();
    if (s_panel) {
        if (e == ESP_OK) {
            char ip[16], buf[96];
            net_ip(ip);
            snprintf(buf, sizeof(buf), "Connected to %s: %s", s_ssid, ip);
            set_status(buf, 0x3fb950);
        } else {
            set_status("Could not join. Check the password and try again.", C_BAD);
        }
    }
    s_busy = false;
    gfx_unlock();
    vTaskDelete(NULL);
}

static void on_kb(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_CANCEL) {
        lv_obj_add_flag(s_pw_box, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(s_list, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    if (code != LV_EVENT_READY || s_busy) {
        return;
    }
    const char *pw = lv_textarea_get_text(s_pw);
    char *copy = strdup(pw);
    if (!copy) {
        return;
    }
    s_busy = true;
    lv_obj_add_flag(s_pw_box, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(s_list, LV_OBJ_FLAG_HIDDEN);
    char buf[80];
    snprintf(buf, sizeof(buf), "Joining %s...", s_ssid);
    set_status(buf, C_TEXT);
    if (xTaskCreate(join_task, "wifi-join", 4096, copy, 3, NULL) != pdPASS) {
        free(copy);
        s_busy = false;
    }
}

static void on_ap(lv_event_t *e)
{
    if (s_busy) {
        return;
    }
    int i = (int)(intptr_t)lv_event_get_user_data(e);
    strlcpy(s_ssid, s_aps[i].ssid, sizeof(s_ssid));
    if (!s_aps[i].secure) {
        s_busy = true;
        set_status("Joining...", C_TEXT);
        char *empty = strdup("");
        if (!empty || xTaskCreate(join_task, "wifi-join", 4096, empty, 3, NULL) != pdPASS) {
            free(empty);
            s_busy = false;
        }
        return;
    }
    char buf[64];
    snprintf(buf, sizeof(buf), "Password for %s", s_ssid);
    lv_label_set_text(s_ssid_label, buf);
    lv_textarea_set_text(s_pw, "");
    lv_obj_add_flag(s_list, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(s_pw_box, LV_OBJ_FLAG_HIDDEN);
}

/* ---- scanning ---- */

static void fill_list(int n)
{
    lv_obj_clean(s_list);
    if (n < 0) {
        set_status("Wi-Fi is not available.", C_BAD);
        return;
    }
    if (n == 0) {
        set_status("No networks found.", C_MUTED);
    } else {
        set_status("Tap a network.", C_MUTED);
    }
    for (int i = 0; i < n; i++) {
        lv_obj_t *b = lv_button_create(s_list);
        lv_obj_set_width(b, LV_PCT(100));
        lv_obj_set_style_bg_color(b, lv_color_hex(C_CARD), 0);
        lv_obj_set_style_border_color(b, lv_color_hex(C_LINE), 0);
        lv_obj_set_style_border_width(b, 1, 0);
        lv_obj_set_style_pad_ver(b, 14, 0);
        lv_obj_add_event_cb(b, on_ap, LV_EVENT_CLICKED, (void *)(intptr_t)i);
        char t[80];
        snprintf(t, sizeof(t), "%s%s   %s%d dBm%s", s_aps[i].secure ? LV_SYMBOL_EYE_CLOSE " " : "", s_aps[i].ssid,
                 "", s_aps[i].rssi, s_aps[i].known ? "   (saved)" : "");
        label(b, t, &lv_font_montserrat_20, C_TEXT);
    }
}

static void scan_task(void *arg)
{
    (void)arg;
    int n = net_scan(s_aps, MAX_APS);
    gfx_lock();
    if (s_panel) {
        fill_list(n);
    }
    s_busy = false;
    gfx_unlock();
    vTaskDelete(NULL);
}

static void start_scan(lv_event_t *e)
{
    (void)e;
    if (s_busy) {
        return;
    }
    s_busy = true;
    set_status("Looking for networks...", C_TEXT);
    if (xTaskCreate(scan_task, "wifi-scan", 4096, NULL, 3, NULL) != pdPASS) {
        s_busy = false;
    }
}

static void forget(lv_event_t *e)
{
    (void)e;
    if (!s_busy) {
        net_forget();
        set_status("Saved network forgotten.", C_MUTED);
    }
}

static lv_obj_t *button(lv_obj_t *parent, const char *text, lv_event_cb_t cb)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_style_bg_color(b, lv_color_hex(C_CARD), 0);
    lv_obj_set_style_border_color(b, lv_color_hex(C_LINE), 0);
    lv_obj_set_style_border_width(b, 1, 0);
    lv_obj_set_style_pad_hor(b, 20, 0);
    lv_obj_set_style_pad_ver(b, 12, 0);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, NULL);
    label(b, text, &lv_font_montserrat_20, C_TEXT);
    return b;
}

bool ui_wifi_escape(void)
{
    if (!s_panel) {
        return false;
    }
    if (!lv_obj_has_flag(s_pw_box, LV_OBJ_FLAG_HIDDEN)) {
        lv_obj_add_flag(s_pw_box, LV_OBJ_FLAG_HIDDEN);      /* the password page: back to the list */
        lv_obj_remove_flag(s_list, LV_OBJ_FLAG_HIDDEN);
    } else {
        close_panel(NULL);
    }
    return true;
}

void ui_wifi_open(void)
{
    if (s_panel) {
        return;
    }
    s_panel = lv_obj_create(lv_layer_top());
    lv_obj_set_size(s_panel, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_bg_color(s_panel, lv_color_hex(C_BG), 0);
    lv_obj_set_style_bg_opa(s_panel, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(s_panel, 0, 0);
    lv_obj_set_style_radius(s_panel, 0, 0);
    lv_obj_set_style_pad_all(s_panel, 24, 0);
    lv_obj_set_style_pad_row(s_panel, 14, 0);
    lv_obj_set_flex_flow(s_panel, LV_FLEX_FLOW_COLUMN);
    lv_obj_remove_flag(s_panel, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *head = lv_obj_create(s_panel);
    lv_obj_remove_style_all(head);
    lv_obj_set_size(head, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 12, 0);
    label(head, "Wi-Fi", &lv_font_montserrat_32, C_TEXT);
    lv_obj_t *sp = lv_obj_create(head);
    lv_obj_remove_style_all(sp);
    lv_obj_set_flex_grow(sp, 1);
    button(head, LV_SYMBOL_REFRESH "  Scan", start_scan);
    button(head, LV_SYMBOL_TRASH "  Forget", forget);
    button(head, LV_SYMBOL_CLOSE "  Close", close_panel);

    s_status = label(s_panel, "", &lv_font_montserrat_20, C_MUTED);

    s_list = lv_obj_create(s_panel);
    lv_obj_set_width(s_list, LV_PCT(100));
    lv_obj_set_flex_grow(s_list, 1);
    lv_obj_set_flex_flow(s_list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(s_list, 8, 0);
    lv_obj_set_style_bg_opa(s_list, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(s_list, 0, 0);
    lv_obj_set_style_pad_all(s_list, 0, 0);

    s_pw_box = lv_obj_create(s_panel);
    lv_obj_remove_style_all(s_pw_box);
    lv_obj_set_width(s_pw_box, LV_PCT(100));
    lv_obj_set_flex_grow(s_pw_box, 1);
    lv_obj_set_flex_flow(s_pw_box, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(s_pw_box, 10, 0);
    s_ssid_label = label(s_pw_box, "", &lv_font_montserrat_20, C_TEXT);
    s_pw = lv_textarea_create(s_pw_box);
    lv_textarea_set_one_line(s_pw, true);
    lv_textarea_set_password_mode(s_pw, false);     /* typed on a screen in your hand: show it */
    lv_textarea_set_max_length(s_pw, 63);
    lv_obj_set_width(s_pw, LV_PCT(100));
    lv_obj_set_style_text_font(s_pw, &lv_font_montserrat_24, 0);
    s_kb = lv_keyboard_create(s_pw_box);
    lv_obj_set_width(s_kb, LV_PCT(100));
    lv_obj_set_flex_grow(s_kb, 1);
    lv_keyboard_set_textarea(s_kb, s_pw);
    lv_obj_add_event_cb(s_kb, on_kb, LV_EVENT_ALL, NULL);
    lv_obj_add_flag(s_pw_box, LV_OBJ_FLAG_HIDDEN);

    if (s_busy) {
        set_status("Still busy with the last scan or join...", C_MUTED);     /* closed while it ran */
    }
    start_scan(NULL);
}
