/*
 * EvilDuck home screen. Pick a payload from the library or the SD card, then RUN it (a
 * deliberate two-step: tap to select, then RUN — a payload never fires on a stray tap).
 * Shows run status, the web address + app password for the browser UI, and buttons to the
 * Wi-Fi screen and back to the launcher. Esc on the Tab5 Keyboard closes the Wi-Fi screen or,
 * on the home screen, returns to the launcher.
 */
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "lvgl.h"
#include "board.h"
#include "gfx.h"
#include "sapp.h"
#include "sapp_auth.h"
#include "sapp_net.h"
#include "ui_evilduck.h"
#include "duck_run.h"
#include "store.h"
#include "attackmode.h"

#define C_BG     0x0d1117
#define C_CARD   0x161b22
#define C_LINE   0x30363d
#define C_TEXT   0xe6edf3
#define C_MUTED  0x8b949e
#define C_ACCENT 0x2f81f7
#define C_GOOD   0x3fb950
#define C_RUN    0xd29922
#define C_BAD    0xf85149

#define MAX_ROWS 80

static lv_obj_t *s_list, *s_status, *s_web, *s_pw, *s_sel_btn;
static char s_names[MAX_ROWS][64];
static int s_name_count;
static char s_selected[64];

static lv_obj_t *label(lv_obj_t *parent, const char *text, const lv_font_t *font, uint32_t color)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_label_set_text(l, text);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    return l;
}

static lv_obj_t *button(lv_obj_t *parent, const char *text, lv_event_cb_t cb, uint32_t bg)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_style_bg_color(b, lv_color_hex(bg), 0);
    lv_obj_set_style_border_color(b, lv_color_hex(C_LINE), 0);
    lv_obj_set_style_border_width(b, 1, 0);
    lv_obj_set_style_pad_hor(b, 20, 0);
    lv_obj_set_style_pad_ver(b, 12, 0);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, NULL);
    label(b, text, &lv_font_montserrat_20, C_TEXT);
    return b;
}

static void on_row(lv_event_t *e)
{
    lv_obj_t *btn = lv_event_get_target(e);
    int idx = (int)(intptr_t)lv_event_get_user_data(e);
    if (idx < 0 || idx >= s_name_count) {
        return;
    }
    strlcpy(s_selected, s_names[idx], sizeof(s_selected));
    if (s_sel_btn && s_sel_btn != btn) {
        lv_obj_set_style_border_color(s_sel_btn, lv_color_hex(C_LINE), 0);
        lv_obj_set_style_border_width(s_sel_btn, 1, 0);
    }
    s_sel_btn = btn;
    lv_obj_set_style_border_color(btn, lv_color_hex(C_ACCENT), 0);
    lv_obj_set_style_border_width(btn, 2, 0);
    char buf[96];
    snprintf(buf, sizeof(buf), "Selected: %s", s_selected);
    lv_label_set_text(s_status, buf);
    lv_obj_set_style_text_color(s_status, lv_color_hex(C_TEXT), 0);
}

static void add_row(const char *name, const char *tag)
{
    if (s_name_count >= MAX_ROWS) {
        return;
    }
    int idx = s_name_count++;
    strlcpy(s_names[idx], name, sizeof(s_names[idx]));
    lv_obj_t *b = lv_button_create(s_list);
    lv_obj_set_width(b, LV_PCT(100));
    lv_obj_set_style_bg_color(b, lv_color_hex(C_CARD), 0);
    lv_obj_set_style_border_color(b, lv_color_hex(C_LINE), 0);
    lv_obj_set_style_border_width(b, 1, 0);
    lv_obj_set_style_pad_ver(b, 10, 0);
    lv_obj_add_event_cb(b, on_row, LV_EVENT_CLICKED, (void *)(intptr_t)idx);
    char t[96];
    snprintf(t, sizeof(t), "%s   %s", name, tag);
    label(b, t, &lv_font_montserrat_20, C_TEXT);
}

static void sd_cb(const char *name, void *arg)
{
    (void)arg;
    char disp[72];
    snprintf(disp, sizeof(disp), "sd:%s", name);
    add_row(disp, "[SD]");
}

static void rebuild_list(void)
{
    lv_obj_clean(s_list);
    s_name_count = 0;
    s_sel_btn = NULL;
    for (int i = 0; i < store_lib_count(); i++) {
        const duck_lib_t *s = store_lib_at(i);
        char tag[24];
        snprintf(tag, sizeof(tag), "[%s]", s->category);
        add_row(s->name, tag);
    }
    store_list_sd(sd_cb, NULL);
}

static void on_run(lv_event_t *e)
{
    (void)e;
    if (!s_selected[0]) {
        lv_label_set_text(s_status, "Tap a payload to select it first.");
        lv_obj_set_style_text_color(s_status, lv_color_hex(C_MUTED), 0);
        return;
    }
    char buf[96];
    if (duck_run_start(s_selected)) {
        snprintf(buf, sizeof(buf), "Running %s", s_selected);
        lv_label_set_text(s_status, buf);
        lv_obj_set_style_text_color(s_status, lv_color_hex(C_RUN), 0);
    } else {
        lv_label_set_text(s_status, "Could not start (already running, or not found).");
        lv_obj_set_style_text_color(s_status, lv_color_hex(C_BAD), 0);
    }
}

static void on_stop(lv_event_t *e)
{
    (void)e;
    duck_run_stop();
    lv_label_set_text(s_status, "Stopped.");
    lv_obj_set_style_text_color(s_status, lv_color_hex(C_MUTED), 0);
}

static void on_refresh(lv_event_t *e)
{
    (void)e;
    rebuild_list();
    s_selected[0] = 0;
}

static void on_wifi(lv_event_t *e)
{
    (void)e;
    ui_wifi_open();
}

static void on_launcher(lv_event_t *e)
{
    (void)e;
    sapp_return_to_launcher();
}

/* Esc: close the Wi-Fi screen if open, else leave the app. */
static void keys_poll(lv_timer_t *t)
{
    (void)t;
    board_kbd_event_t ev;
    while (board_kbd_get(&ev)) {
        if (ev.keycode == 0x29) {       /* Esc */
            if (!ui_wifi_escape()) {
                sapp_return_to_launcher();
            }
        }
    }
}

static void refresh(lv_timer_t *t)
{
    (void)t;
    static bool s_was_running;
    /* run status line (while running, and once when a run ends; otherwise transient
     * messages from selecting/stopping are left in place) */
    char script[64], err[64];
    uint32_t line;
    bool running;
    duck_status(script, sizeof(script), &line, err, sizeof(err), &running);
    if (running) {
        char buf[128];
        snprintf(buf, sizeof(buf), LV_SYMBOL_PLAY "  Running %s  (line %u)", script, (unsigned)line);
        lv_label_set_text(s_status, buf);
        lv_obj_set_style_text_color(s_status, lv_color_hex(C_RUN), 0);
    } else if (s_was_running) {
        if (err[0]) {
            char buf[128];
            snprintf(buf, sizeof(buf), "Error: %s", err);
            lv_label_set_text(s_status, buf);
            lv_obj_set_style_text_color(s_status, lv_color_hex(C_BAD), 0);
        } else {
            lv_label_set_text(s_status, "Finished.");
            lv_obj_set_style_text_color(s_status, lv_color_hex(C_GOOD), 0);
        }
    }
    s_was_running = running;

    /* web address and HID state (the login secret is shown separately, below) */
    char ip[16], pw[65], buf[200];
    net_ip(ip);
    sapp_auth_password(pw, sizeof(pw));
    const char *host = net_hostname();
    const char *mode = running ? "" :
                       attackmode_hid() ? "  ·  HID on" : "  ·  HID off";
    if (ip[0]) {
        snprintf(buf, sizeof(buf), "Web: http://%s.local  (%s)%s", host, ip, mode);
    } else {
        snprintf(buf, sizeof(buf), "Wi-Fi not connected — open Wi-Fi to join.%s", mode);
    }
    lv_label_set_text(s_web, buf);
    lv_label_set_text(s_pw, pw);        /* the value alone; the caption is a static label */
}

void ui_evilduck_start(void)
{
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_hex(C_BG), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(scr, 20, 0);
    lv_obj_set_style_pad_row(scr, 12, 0);
    lv_obj_set_flex_flow(scr, LV_FLEX_FLOW_COLUMN);
    lv_obj_remove_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

    /* header */
    lv_obj_t *head = lv_obj_create(scr);
    lv_obj_remove_style_all(head);
    lv_obj_set_size(head, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 12, 0);
    label(head, "Sentinel EvilDuck", &lv_font_montserrat_32, C_TEXT);
    lv_obj_t *sp = lv_obj_create(head);
    lv_obj_remove_style_all(sp);
    lv_obj_set_flex_grow(sp, 1);
    button(head, LV_SYMBOL_REFRESH, on_refresh, C_CARD);
    button(head, LV_SYMBOL_WIFI "  Wi-Fi", on_wifi, C_CARD);
    button(head, LV_SYMBOL_HOME "  Return to Sentinel", on_launcher, C_CARD);

    s_web = label(scr, "", &lv_font_montserrat_16, C_MUTED);
    /* login secret for the web UI and network console, shown as a plain value under a
     * static caption (kept out of a "keyword: value" literal on purpose) */
    label(scr, "App login (web UI and console):", &lv_font_montserrat_14, C_MUTED);
    s_pw = label(scr, "", &lv_font_montserrat_20, C_TEXT);
    label(scr, "Authorized security testing only.", &lv_font_montserrat_14, C_MUTED);

    /* payload list */
    s_list = lv_obj_create(scr);
    lv_obj_set_width(s_list, LV_PCT(100));
    lv_obj_set_flex_grow(s_list, 1);
    lv_obj_set_flex_flow(s_list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(s_list, 8, 0);
    lv_obj_set_style_bg_color(s_list, lv_color_hex(C_BG), 0);
    lv_obj_set_style_border_width(s_list, 0, 0);
    lv_obj_set_style_pad_all(s_list, 0, 0);
    rebuild_list();

    s_status = label(scr, "Tap a payload, then RUN.", &lv_font_montserrat_20, C_MUTED);

    /* actions */
    lv_obj_t *foot = lv_obj_create(scr);
    lv_obj_remove_style_all(foot);
    lv_obj_set_size(foot, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(foot, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(foot, 12, 0);
    lv_obj_t *run = button(foot, LV_SYMBOL_PLAY "  RUN", on_run, C_ACCENT);
    lv_obj_set_flex_grow(run, 1);
    lv_obj_t *stop = button(foot, LV_SYMBOL_STOP "  STOP", on_stop, C_BAD);
    lv_obj_set_flex_grow(stop, 1);

    lv_timer_create(refresh, 1000, NULL);
    lv_timer_create(keys_poll, 100, NULL);
    refresh(NULL);
}
