#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_attr.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "tinyusb.h"
#include "tinyusb_cdc_acm.h"
#include "class/hid/hid_device.h"
#include "hid_keys.h"
#include "hid_locale.h"
#include "sapp.h"
#include "sapp_console.h"
#include "sapp_settings.h"
#include "sapp_net.h"
#include "sapp_net_eth.h"
#include "usb_dev.h"

static const char *TAG = "usbdev";

/* ------------------------------------------------------------ descriptors */

/*
 * The P4's OTG FS controller has 5 IN endpoints including EP0, so 4 for interfaces.
 *
 * Default (usb_cdc 0), three HID interfaces - each its own input device on the target,
 * the layout with the widest compatibility (BIOS/UEFI get boot keyboard and boot mouse):
 *   0 boot keyboard   1 boot mouse (relative)   2 absolute pointer + media + power keys
 * With the CDC console (usb_cdc 1) the two pointers share one interface by report ID:
 *   0 boot keyboard   1 pointer (abs, rel, media, power)   2-3 CDC-ACM
 * Linux then merges absolute and relative motion into one input device.
 */
#define EP_KBD       0x81
#define EP_PTR       0x82
#define EP_EXTRA     0x83   /* no CDC: absolute pointer interface; CDC: notification */
#define EP_CDC_OUT   0x04
#define EP_CDC_IN    0x84

enum { RID_ABS = 1, RID_REL = 2, RID_CONSUMER = 3, RID_SYSTEM = 4 };

static const uint8_t s_desc_kbd[] = {TUD_HID_REPORT_DESC_KEYBOARD()};

#define DESC_ABS_POINTER                                                                                         \
    /* ID 1: absolute pointer, X/Y 0..32767 across the screen */                                              \
    0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x85, RID_ABS, 0x09, 0x01, 0xA1, 0x00, 0x05, 0x09, 0x19, 0x01, 0x29,    \
        0x05, 0x15, 0x00, 0x25, 0x01, 0x95, 0x05, 0x75, 0x01, 0x81, 0x02, 0x95, 0x01, 0x75, 0x03, 0x81, 0x03,    \
        0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x16, 0x00, 0x00, 0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x02, 0x81,    \
        0x02, 0x09, 0x38, 0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06, 0x05, 0x0C, 0x0A, 0x38,    \
        0x02, 0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06, 0xC0, 0xC0

/* With CDC: everything but the keyboard on one interface */
static const uint8_t s_desc_ptr_all[] = {
    DESC_ABS_POINTER,
    TUD_HID_REPORT_DESC_MOUSE(HID_REPORT_ID(RID_REL)),
    TUD_HID_REPORT_DESC_CONSUMER(HID_REPORT_ID(RID_CONSUMER)),
    TUD_HID_REPORT_DESC_SYSTEM_CONTROL(HID_REPORT_ID(RID_SYSTEM)),
};

/* Without CDC: a boot mouse of its own, and the absolute pointer with the extra keys */
static const uint8_t s_desc_mouse[] = {TUD_HID_REPORT_DESC_MOUSE()};
static const uint8_t s_desc_abs[] = {
    DESC_ABS_POINTER,
    TUD_HID_REPORT_DESC_CONSUMER(HID_REPORT_ID(RID_CONSUMER)),
    TUD_HID_REPORT_DESC_SYSTEM_CONTROL(HID_REPORT_ID(RID_SYSTEM)),
};

#define CFG_LEN_CDC (TUD_CONFIG_DESC_LEN + 2 * TUD_HID_DESC_LEN + TUD_CDC_DESC_LEN)
#define CFG_LEN_HID (TUD_CONFIG_DESC_LEN + 3 * TUD_HID_DESC_LEN)

static const uint8_t s_cfg_cdc[] = {
    TUD_CONFIG_DESCRIPTOR(1, 4, 0, CFG_LEN_CDC, TUSB_DESC_CONFIG_ATT_REMOTE_WAKEUP, 100),
    TUD_HID_DESCRIPTOR(0, 5, HID_ITF_PROTOCOL_KEYBOARD, sizeof(s_desc_kbd), EP_KBD, 8, 1),
    TUD_HID_DESCRIPTOR(1, 6, HID_ITF_PROTOCOL_NONE, sizeof(s_desc_ptr_all), EP_PTR, 16, 1),
    TUD_CDC_DESCRIPTOR(2, 4, EP_EXTRA, 8, EP_CDC_OUT, EP_CDC_IN, 64),
};

static const uint8_t s_cfg_hid[] = {
    TUD_CONFIG_DESCRIPTOR(1, 3, 0, CFG_LEN_HID, TUSB_DESC_CONFIG_ATT_REMOTE_WAKEUP, 100),
    TUD_HID_DESCRIPTOR(0, 5, HID_ITF_PROTOCOL_KEYBOARD, sizeof(s_desc_kbd), EP_KBD, 8, 1),
    TUD_HID_DESCRIPTOR(1, 7, HID_ITF_PROTOCOL_MOUSE, sizeof(s_desc_mouse), EP_PTR, 8, 1),
    TUD_HID_DESCRIPTOR(2, 6, HID_ITF_PROTOCOL_NONE, sizeof(s_desc_abs), EP_EXTRA, 16, 1),
};

static tusb_desc_device_t s_dev_desc = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .bcdDevice = 0x0100,
    .iManufacturer = 1,
    .iProduct = 2,
    .iSerialNumber = 3,
    .bNumConfigurations = 1,
};

static char s_str_mfr[32], s_str_prod[32], s_str_serial[16];
static const char *s_strings[] = {
    "\x09\x04",          /* 0: English (US) */
    s_str_mfr,           /* 1 */
    s_str_prod,          /* 2 */
    s_str_serial,        /* 3 */
    "Console",           /* 4: CDC */
    "Keyboard",          /* 5 */
    "Pointer",           /* 6 */
    "Mouse",             /* 7 */
};

static bool s_cdc;

/* Where each kind of report goes: instance and report ID (0 = none). */
static uint8_t s_inst_rel, s_rid_rel, s_inst_abs;

uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance)
{
    if (instance == 0) {
        return s_desc_kbd;
    }
    if (s_cdc) {
        return s_desc_ptr_all;
    }
    return instance == 1 ? s_desc_mouse : s_desc_abs;
}

/* ------------------------------------------------------------ state */

static volatile usbc_mode_t s_mode = USBC_CONSOLE;
static volatile bool s_mounted, s_suspended, s_rwake;
static volatile uint8_t s_leds;
static volatile uint32_t s_reports, s_dropped;
static void (*s_led_cb)(uint8_t);

static esp_timer_handle_t s_deadman;
static int64_t s_deadman_end_us;

/* Survives esp_restart(): "start in console mode once" after a switch back to console. */
#define FORCE_CONSOLE_MAGIC 0x55534243u     /* "CBSU" */
static RTC_NOINIT_ATTR uint32_t s_force_console;

typedef enum { REQ_HID, REQ_CONSOLE } req_t;
static QueueHandle_t s_req;

/* ------------------------------------------------------------ CDC console */

static console_tp_t s_cdc_tp;
static SemaphoreHandle_t s_cdc_lock;

static void cdc_write(console_tp_t *tp, const char *data, size_t len)
{
    (void)tp;
    if (!s_mounted || !tud_cdc_n_connected(0)) {
        return;
    }
    if (xSemaphoreTake(s_cdc_lock, pdMS_TO_TICKS(200)) != pdTRUE) {
        return;
    }
    int stalls = 0;
    while (len && stalls < 3) {
        size_t n = tinyusb_cdcacm_write_queue(TINYUSB_CDC_ACM_0, (const uint8_t *)data, len);
        data += n;
        len -= n;
        if (len || n == 0) {
            if (tinyusb_cdcacm_write_flush(TINYUSB_CDC_ACM_0, pdMS_TO_TICKS(100)) != ESP_OK) {
                stalls++;
            }
        }
    }
    tinyusb_cdcacm_write_flush(TINYUSB_CDC_ACM_0, 0);
    xSemaphoreGive(s_cdc_lock);
}

static void cdc_rx(int itf, cdcacm_event_t *event)
{
    (void)event;
    uint8_t buf[CONFIG_TINYUSB_CDC_RX_BUFSIZE];
    size_t n = 0;
    if (tinyusb_cdcacm_read(itf, buf, sizeof(buf), &n) == ESP_OK && n) {
        console_tp_input(&s_cdc_tp, (const char *)buf, n);
    }
}

/* ------------------------------------------------------------ USB events */

static void on_usb_event(tinyusb_event_t *ev, void *arg)
{
    (void)arg;
    switch (ev->id) {
    case TINYUSB_EVENT_ATTACHED:
        s_mounted = true;
        s_suspended = false;
        ESP_LOGI(TAG, "target configured the device");
        break;
    case TINYUSB_EVENT_DETACHED:
        s_mounted = false;
        ESP_LOGI(TAG, "target let go of the device");
        break;
#ifdef CONFIG_TINYUSB_SUSPEND_CALLBACK
    case TINYUSB_EVENT_SUSPENDED:
        s_suspended = true;
        s_rwake = ev->suspended.remote_wakeup;
        ESP_LOGI(TAG, "suspended (remote wake-up %s)", s_rwake ? "allowed" : "not allowed");
        break;
#endif
#ifdef CONFIG_TINYUSB_RESUME_CALLBACK
    case TINYUSB_EVENT_RESUMED:
        s_suspended = false;
        ESP_LOGI(TAG, "resumed");
        break;
#endif
    default:
        break;
    }
}

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id, hid_report_type_t report_type, uint8_t *buffer,
                               uint16_t reqlen)
{
    (void)instance;
    (void)report_id;
    (void)report_type;
    (void)buffer;
    (void)reqlen;
    return 0;
}

void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id, hid_report_type_t report_type, uint8_t const *buffer,
                           uint16_t bufsize)
{
    (void)report_id;
    if (instance == 0 && report_type == HID_REPORT_TYPE_OUTPUT && bufsize >= 1) {
        uint8_t leds = buffer[bufsize == 2 ? 1 : 0];
        if (leds != s_leds) {
            s_leds = leds;
            if (s_led_cb) {
                s_led_cb(leds);
            }
        }
    }
}

/* ------------------------------------------------------------ HID task */

typedef enum { EV_KEY, EV_RELEASE_ALL, EV_ABS, EV_REL, EV_CONSUMER, EV_SYSTEM, EV_TYPE, EV_KEYS } ev_type_t;

typedef struct {
    uint8_t type;
    uint8_t a;          /* key usage / buttons / system usage */
    uint8_t down;
    int8_t wheel, pan;
    int16_t x, y;       /* abs 0..32767, or rel delta */
    uint16_t u16;       /* consumer usage */
    char *text;         /* EV_TYPE: the text; EV_KEYS: n (usage, mods) byte pairs. Freed by the task */
    uint16_t n;         /* EV_KEYS: step count */
    uint16_t gen;       /* EV_TYPE, EV_KEYS: s_release_gen when queued */
    char loc[8];        /* EV_TYPE: keyboard locale snapshot taken when queued */
} hid_ev_t;

static QueueHandle_t s_hidq;
static hk_state_t s_kbd;
static uint8_t s_buttons;
/* Bumped by kvm_stop_typing() only. A typing event remembers the value from when it was queued and
 * stops between two keys once it differs. Plain release-all (a client losing focus, the silence
 * guard, a disconnect) does not bump it: each step releases its own keys, so nothing stays held and
 * a paste must survive the user switching windows. Compared as 16 bits: only equality matters. */
static uint32_t s_release_gen;

/* Active keyboard locale, snapshotted into each EV_TYPE event when it is queued, so a LOCALE change
 * later in the same script cannot retro-apply to text already in the queue. Set and snapshotted on
 * the caller/script task; the HID task reads only the per-event snapshot, never this. */
static char s_locale[8] = "us";

/* Wait until the endpoint can take a report; false if the device is gone. */
static bool wait_ready(uint8_t inst)
{
    for (int i = 0; i < 100; i++) {
        if (!s_mounted) {
            return false;
        }
        if (tud_hid_n_ready(inst)) {
            return true;
        }
        vTaskDelay(pdMS_TO_TICKS(1));
    }
    return false;
}

static void wake_if_needed(void)
{
    if (s_suspended && s_rwake) {
        tud_remote_wakeup();
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

static void send_kbd(void)
{
    if (!wait_ready(0)) {
        s_dropped++;
        return;
    }
    tud_hid_n_keyboard_report(0, 0, s_kbd.mods, s_kbd.keys);
    s_reports++;
}

static void send_ptr(uint8_t inst, uint8_t rid, const void *data, uint16_t len)
{
    if (!wait_ready(inst)) {
        s_dropped++;
        return;
    }
    tud_hid_n_report(inst, rid, data, len);
    s_reports++;
}

/* One keystroke: press with the modifiers it needs (plus any held for real), release.
 * A modifier usage (0xE0-0xE7) goes into the modifier byte, never into a key slot. */
static void type_step(uint8_t usage, uint8_t mods)
{
    uint8_t keys[6] = {0};
    if (usage >= 0xE0) {
        mods |= (uint8_t)(1u << (usage - 0xE0));
    } else {
        keys[0] = usage;
    }
    if (wait_ready(0)) {
        tud_hid_n_keyboard_report(0, 0, (uint8_t)(s_kbd.mods | mods), keys);
        s_reports++;
    }
    if (wait_ready(0)) {
        tud_hid_n_keyboard_report(0, 0, s_kbd.mods, NULL);
        s_reports++;
    }
}

static bool typing_goes_on(uint16_t gen);

/* Type a UTF-8 string under keyboard locale `loc`, one codepoint at a time. A codepoint the locale
 * cannot reach is skipped. Dead-accent letters cost two keystrokes. Stops between keystrokes once
 * the typing generation moves on (a kvm_stop_typing()). */
static void type_utf8(const char *loc, const char *text, uint16_t gen)
{
    const char *p = text;
    uint32_t cp;
    int n;
    while (*p && typing_goes_on(gen) && (n = hk_utf8_next(p, &cp)) > 0) {
        hk_chord_t ch[2];
        int nc = hk_locale_chords(loc, cp, ch);
        for (int i = 0; i < nc && typing_goes_on(gen); i++) {
            type_step(ch[i].usage, ch[i].mods);
        }
        p += n;
    }
}

/* True while the typing event queued at generation `gen` should go on. */
static bool typing_goes_on(uint16_t gen)
{
    return s_mounted && (uint16_t)__atomic_load_n(&s_release_gen, __ATOMIC_RELAXED) == gen;
}

/*
 * Mouse jiggler. "Idle" means no input of any kind from anyone: every kvm_* entry point stamps
 * s_last_input_ms when it is called, and the task stamps it again when it has finished an event,
 * because a long typing sequence keeps the task busy for many seconds after the last call and the
 * target must not be nudged the instant it ends. The nudge itself goes straight to the endpoint
 * from the task, never through kvm_mouse_rel(), so it neither counts as input nor releases a
 * button someone holds. Milliseconds in 32 bits: written from several tasks, and a 64-bit store
 * is not atomic here; differences stay right across the 49-day wrap.
 */
static uint32_t s_last_input_ms, s_last_nudge_ms, s_nudges;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

static void input_seen(void)
{
    __atomic_store_n(&s_last_input_ms, now_ms(), __ATOMIC_RELAXED);
}

/* The jiggle setting as it takes effect: 0 (off) or 10-3600 s; anything else counts as off. */
int usbdev_jiggle_s(void)
{
    int v = cfg_get_int("jiggle", 0);
    return v >= 10 && v <= 3600 ? v : 0;
}

uint32_t usbdev_jiggle_nudges(void)
{
    return __atomic_load_n(&s_nudges, __ATOMIC_RELAXED);
}

uint32_t usbdev_idle_s(void)
{
    return (now_ms() - __atomic_load_n(&s_last_input_ms, __ATOMIC_RELAXED)) / 1000;
}

/* Called by the HID task whenever it has waited a second with nothing to do. The setting is read
 * here, once a second, so a change from the web or the console takes effect without a hook and
 * without reading NVS for every event. */
static void jiggle_tick(void)
{
    int secs = usbdev_jiggle_s();
    if (!secs || s_mode != USBC_HID || !s_mounted || s_suspended) {
        return;
    }
    uint32_t now = now_ms(), limit = (uint32_t)secs * 1000u;
    if (now - __atomic_load_n(&s_last_input_ms, __ATOMIC_RELAXED) < limit ||
        now - __atomic_load_n(&s_last_nudge_ms, __ATOMIC_RELAXED) < limit) {
        return;
    }
    /* +1 then -1: the pointer ends where it was, and a relative report cannot fight the absolute
     * pointer's position. s_buttons is carried so that a button someone holds stays held. */
    uint32_t before = s_reports;
    uint8_t r[5] = {s_buttons, 1, 0, 0, 0};
    send_ptr(s_inst_rel, s_rid_rel, r, sizeof(r));
    r[1] = (uint8_t)(int8_t)-1;
    send_ptr(s_inst_rel, s_rid_rel, r, sizeof(r));
    __atomic_store_n(&s_last_nudge_ms, now_ms(), __ATOMIC_RELAXED);
    if (s_reports - before == 2) {
        __atomic_fetch_add(&s_nudges, 1, __ATOMIC_RELAXED);
    }
}

static void hid_task(void *arg)
{
    (void)arg;
    hid_ev_t ev;
    while (1) {
        if (xQueueReceive(s_hidq, &ev, pdMS_TO_TICKS(1000)) != pdTRUE) {
            jiggle_tick();
            continue;
        }
        if (!s_mounted) {
            if (ev.type == EV_TYPE || ev.type == EV_KEYS) {
                free(ev.text);
            }
            if (ev.type == EV_KEY || ev.type == EV_RELEASE_ALL) {
                /* keep the book-keeping right for when the target comes back */
                if (ev.type == EV_RELEASE_ALL) {
                    hk_clear(&s_kbd);
                    s_buttons = 0;
                } else if (ev.down) {
                    hk_press(&s_kbd, ev.a);
                } else {
                    hk_release(&s_kbd, ev.a);
                }
            }
            s_dropped++;
            continue;
        }
        switch (ev.type) {
        case EV_KEY:
            if (ev.down) {
                wake_if_needed();
            }
            if (ev.down ? hk_press(&s_kbd, ev.a) : hk_release(&s_kbd, ev.a)) {
                send_kbd();
            }
            break;
        case EV_RELEASE_ALL: {
            bool kbd = s_kbd.mods || s_kbd.keys[0];
            hk_clear(&s_kbd);
            if (kbd) {
                send_kbd();
            }
            if (s_buttons) {
                s_buttons = 0;
                uint8_t r[5] = {0};
                send_ptr(s_inst_rel, s_rid_rel, r, sizeof(r));
            }
            break;
        }
        case EV_ABS: {
            if (ev.a && !s_buttons) {
                wake_if_needed();
            }
            s_buttons = ev.a;
            uint8_t r[7] = {ev.a, (uint8_t)ev.x, (uint8_t)((uint16_t)ev.x >> 8), (uint8_t)ev.y,
                            (uint8_t)((uint16_t)ev.y >> 8), (uint8_t)ev.wheel, (uint8_t)ev.pan};
            send_ptr(s_inst_abs, RID_ABS, r, sizeof(r));
            break;
        }
        case EV_REL: {
            if (ev.a && !s_buttons) {
                wake_if_needed();
            }
            s_buttons = ev.a;
            int dx = ev.x, dy = ev.y;
            bool first = true;
            /* 8-bit deltas: a long move goes out as several reports */
            while (first || dx || dy) {
                int sx = dx > 127 ? 127 : dx < -127 ? -127 : dx;
                int sy = dy > 127 ? 127 : dy < -127 ? -127 : dy;
                uint8_t r[5] = {ev.a, (uint8_t)(int8_t)sx, (uint8_t)(int8_t)sy, (uint8_t)(first ? ev.wheel : 0),
                                (uint8_t)(first ? ev.pan : 0)};
                send_ptr(s_inst_rel, s_rid_rel, r, sizeof(r));
                dx -= sx;
                dy -= sy;
                first = false;
            }
            break;
        }
        case EV_CONSUMER: {
            wake_if_needed();
            uint16_t u = ev.u16, z = 0;
            send_ptr(s_inst_abs, RID_CONSUMER, &u, 2);
            send_ptr(s_inst_abs, RID_CONSUMER, &z, 2);
            break;
        }
        case EV_SYSTEM: {
            uint8_t u = ev.a, z = 0;
            if (u == 0x83) {
                wake_if_needed();
            }
            send_ptr(s_inst_abs, RID_SYSTEM, &u, 1);
            send_ptr(s_inst_abs, RID_SYSTEM, &z, 1);
            break;
        }
        case EV_TYPE:
            wake_if_needed();
            type_utf8(ev.loc, ev.text, ev.gen);
            free(ev.text);
            break;
        case EV_KEYS:
            wake_if_needed();
            for (int i = 0; i < ev.n && typing_goes_on(ev.gen); i++) {
                type_step((uint8_t)ev.text[2 * i], (uint8_t)ev.text[2 * i + 1]);
            }
            free(ev.text);
            break;
        }
        input_seen();       /* typing can take a long while: the quiet starts when it is done */
    }
}

static void post(const hid_ev_t *ev)
{
    if (!s_hidq || xQueueSend(s_hidq, ev, pdMS_TO_TICKS(50)) != pdTRUE) {
        s_dropped++;
        if (ev->type == EV_TYPE || ev->type == EV_KEYS) {
            free(ev->text);
        }
    }
}

void kvm_key(uint8_t usage, bool down)
{
    input_seen();
    hid_ev_t ev = {.type = EV_KEY, .a = usage, .down = down};
    post(&ev);
}

void kvm_release_all(void)
{
    input_seen();
    hid_ev_t ev = {.type = EV_RELEASE_ALL};
    post(&ev);
}

void kvm_stop_typing(void)
{
    __atomic_fetch_add(&s_release_gen, 1, __ATOMIC_RELAXED);
    kvm_release_all();
}

void kvm_mouse_abs(uint8_t buttons, uint16_t x, uint16_t y, int8_t wheel, int8_t pan)
{
    input_seen();
    hid_ev_t ev = {.type = EV_ABS, .a = buttons, .x = (int16_t)(x > 32767 ? 32767 : x),
                   .y = (int16_t)(y > 32767 ? 32767 : y), .wheel = wheel, .pan = pan};
    post(&ev);
}

void kvm_mouse_rel(uint8_t buttons, int16_t dx, int16_t dy, int8_t wheel, int8_t pan)
{
    input_seen();
    hid_ev_t ev = {.type = EV_REL, .a = buttons, .x = dx, .y = dy, .wheel = wheel, .pan = pan};
    post(&ev);
}

void kvm_consumer(uint16_t usage)
{
    input_seen();
    hid_ev_t ev = {.type = EV_CONSUMER, .u16 = usage};
    post(&ev);
}

void kvm_system(uint8_t usage)
{
    input_seen();
    hid_ev_t ev = {.type = EV_SYSTEM, .a = usage};
    post(&ev);
}

int kvm_type(const char *text)
{
    input_seen();
    size_t n = strlen(text);
    hid_ev_t ev = {.type = EV_TYPE, .text = malloc(n + 1)};
    if (!ev.text) {
        return 0;
    }
    memcpy(ev.text, text, n + 1);
    ev.gen = (uint16_t)__atomic_load_n(&s_release_gen, __ATOMIC_RELAXED);
    memcpy(ev.loc, s_locale, sizeof(ev.loc));
    post(&ev);
    return (int)n;
}

/* Set the keyboard locale for later typing. Returns true if the name is one we know (case-
 * insensitive); an unknown name leaves the locale unchanged and returns false. */
bool kvm_set_locale(const char *name)
{
    if (!hk_locale_known(name)) {
        return false;
    }
    snprintf(s_locale, sizeof(s_locale), "%s", name);
    return true;
}

/* The active keyboard locale name (never NULL). */
const char *kvm_locale(void)
{
    return s_locale;
}

int kvm_keys(const uint8_t *steps, int n)
{
    input_seen();
    if (n <= 0 || n > KVM_KEYS_MAX) {
        return 0;
    }
    hid_ev_t ev = {.type = EV_KEYS, .text = malloc((size_t)n * 2), .n = (uint16_t)n};
    if (!ev.text) {
        return 0;
    }
    memcpy(ev.text, steps, (size_t)n * 2);
    ev.gen = (uint16_t)__atomic_load_n(&s_release_gen, __ATOMIC_RELAXED);
    post(&ev);
    return n;
}

void kvm_set_led_callback(void (*cb)(uint8_t leds))
{
    s_led_cb = cb;
}

/* ------------------------------------------------------------ modes */

static void do_enter_console(void);

static uint16_t hexcfg(const char *key, uint16_t def)
{
    char b[12];
    if (!cfg_get_str(key, b, sizeof(b)) || !b[0]) {
        return def;
    }
    return (uint16_t)strtoul(b, NULL, 0);
}

static esp_err_t do_enter_hid(void)
{
    if (s_mode == USBC_HID) {
        return ESP_OK;
    }
    /* The CDC console is off by default: the target computer would get a serial port to
     * the KVM. When on it starts unauthenticated, like the network console. */
    s_cdc = cfg_get_int("usb_cdc", 0) != 0;
    s_inst_rel = 1;
    s_rid_rel = s_cdc ? RID_REL : 0;
    s_inst_abs = s_cdc ? 1 : 2;
    s_dev_desc.idVendor = hexcfg("usb_vid", 0x303A);
    s_dev_desc.idProduct = hexcfg("usb_pid", s_cdc ? 0x4005 : 0x4004);
    if (s_cdc) {
        s_dev_desc.bDeviceClass = TUSB_CLASS_MISC;
        s_dev_desc.bDeviceSubClass = MISC_SUBCLASS_COMMON;
        s_dev_desc.bDeviceProtocol = MISC_PROTOCOL_IAD;
    } else {
        s_dev_desc.bDeviceClass = 0;
        s_dev_desc.bDeviceSubClass = 0;
        s_dev_desc.bDeviceProtocol = 0;
    }
    if (!cfg_get_str("usb_mfr", s_str_mfr, sizeof(s_str_mfr)) || !s_str_mfr[0]) {
        strcpy(s_str_mfr, "Sentinel");
    }
    if (!cfg_get_str("usb_product", s_str_prod, sizeof(s_str_prod)) || !s_str_prod[0]) {
        strcpy(s_str_prod, "Sentinel KVM");
    }
    if (!cfg_get_str("usb_serial", s_str_serial, sizeof(s_str_serial)) || !s_str_serial[0]) {
        uint8_t mac[6];
        esp_read_mac(mac, ESP_MAC_BASE);
        snprintf(s_str_serial, sizeof(s_str_serial), "%02X%02X%02X%02X%02X%02X", mac[0], mac[1], mac[2], mac[3],
                 mac[4], mac[5]);
    }

    ESP_LOGW(TAG, "USB-C becomes the KVM's keyboard and mouse (console moves to %s)",
             s_cdc ? "the CDC port and the network" : "the network");
    vTaskDelay(pdMS_TO_TICKS(50));      /* let that line reach the USB-Serial-JTAG host */
    sapp_usb_c_to_otg();

    tinyusb_config_t cfg = {
        .port = TINYUSB_PORT_FULL_SPEED_0,
        .phy = {.skip_setup = false, .self_powered = false},
        .task = {.size = 6144, .priority = 5, .xCoreID = 1},
        .descriptor = {.device = &s_dev_desc,
                       .string = s_strings,
                       .string_count = sizeof(s_strings) / sizeof(s_strings[0]),
                       .full_speed_config = s_cdc ? s_cfg_cdc : s_cfg_hid},
        .event_cb = on_usb_event,
    };
    esp_err_t e = tinyusb_driver_install(&cfg);
    if (e != ESP_OK) {
        /* Swapping the PHYs back live left USB-Serial-JTAG enumerated but deaf (seen on the
         * unit), so take the same road back as "usb console": a restart in console mode. */
        ESP_LOGE(TAG, "TinyUSB did not start: %s; restarting with USB-C as the console", esp_err_to_name(e));
        do_enter_console();
    }
    if (s_cdc) {
        tinyusb_config_cdcacm_t acm = {.cdc_port = TINYUSB_CDC_ACM_0, .callback_rx = cdc_rx};
        if (tinyusb_cdcacm_init(&acm) == ESP_OK) {
            s_cdc_tp.name = "usb-cdc";
            s_cdc_tp.write = cdc_write;
            /* The other end is the target computer, not necessarily its owner's: it has to
             * know the app password ("auth <password>"), like a network connection. */
            s_cdc_tp.authed = false;
            console_tp_add(&s_cdc_tp);
        }
    }
    s_mode = USBC_HID;
    return ESP_OK;
}

/* Back to the USB-Serial-JTAG console: a restart, so that a wedged USB stack cannot
 * prevent it. The flag makes the next start stay in console mode once. */
/* Before any restart: let the target see a clean disconnect. */
static void usb_exit(void)
{
    if (s_mode == USBC_HID) {
        tud_disconnect();
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

static void do_enter_console(void)
{
    ESP_LOGW(TAG, "giving USB-C back to the console (restarting the app)");
    s_force_console = FORCE_CONSOLE_MAGIC;
    sapp_restart();
}

static void on_deadman(void *arg)
{
    (void)arg;
    ESP_LOGW(TAG, "dead-man time is up without 'usb keep'");
    req_t r = REQ_CONSOLE;
    xQueueSend(s_req, &r, 0);
}

static void mode_task(void *arg)
{
    (void)arg;
    req_t r;
    while (1) {
        if (xQueueReceive(s_req, &r, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        if (r == REQ_HID) {
            do_enter_hid();
        } else if (s_mode == USBC_HID) {
            do_enter_console();
        }
    }
}

esp_err_t usbdev_enter_hid(int deadman_s)
{
    if (deadman_s > 0) {
        s_deadman_end_us = esp_timer_get_time() + (int64_t)deadman_s * 1000000;
        esp_timer_stop(s_deadman);
        esp_timer_start_once(s_deadman, (uint64_t)deadman_s * 1000000);
    }
    req_t r = REQ_HID;
    return xQueueSend(s_req, &r, 0) == pdTRUE ? ESP_OK : ESP_FAIL;
}

esp_err_t usbdev_enter_console(void)
{
    req_t r = REQ_CONSOLE;
    return xQueueSend(s_req, &r, 0) == pdTRUE ? ESP_OK : ESP_FAIL;
}

void usbdev_keep(void)
{
    esp_timer_stop(s_deadman);
    s_deadman_end_us = 0;
}

void usbdev_status(usbdev_status_t *st)
{
    st->mode = s_mode;
    st->mounted = s_mounted;
    st->suspended = s_suspended;
    st->remote_wakeup = s_rwake;
    st->leds = s_leds;
    st->reports = s_reports;
    st->dropped = s_dropped;
    int64_t left = s_deadman_end_us ? s_deadman_end_us - esp_timer_get_time() : 0;
    st->deadman_s = left > 0 ? (int)(left / 1000000) + 1 : 0;
}

/* At start: console for `usb_grace` ms; stay there if it was used, else usb_boot. */
static void boot_task(void *arg)
{
    (void)arg;
    int grace = cfg_get_int("usb_grace", 4000);
    char mode[12];
    /* cfg_get_str() empties the buffer when the key is not set: the default comes after. */
    bool explicit_mode = cfg_get_str("usb_boot", mode, sizeof(mode)) && mode[0];
    if (!explicit_mode) {
        strcpy(mode, "hid");
    }
    if (strcmp(mode, "hid") != 0) {
        ESP_LOGI(TAG, "usb_boot is %s: USB-C stays the console", mode);
        vTaskDelete(NULL);
    }
    vTaskDelay(pdMS_TO_TICKS(grace > 0 ? grace : 0));
    /* Only a real command counts: the target computer may probe a new serial port (a modem
     * manager sends "AT..."), and that must not keep USB-C from becoming the keyboard. */
    /* A wired adapter needs no setting up but takes a few seconds (USB, then DHCP): when one
     * is attached and nothing else is configured, give it time to get an address. */
    for (int i = 0; i < 100 && !explicit_mode && !net_configured() && net_eth_state() != NET_ETH_NONE &&
                    net_eth_state() != NET_ETH_UP;
         i++) {
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    if (console_usj()->commands > 0) {
        ESP_LOGW(TAG, "the USB console was used during start-up: USB-C stays the console (\"usb hid\" switches)");
    } else if (!explicit_mode && !net_configured() && net_eth_state() != NET_ETH_UP) {
        /* A KVM with no network cannot be reached from a browser, and the USB console is how
         * a computer sets it up: USB-C stays the console until a network is set (the Tab5's
         * Wi-Fi screen, kvm.ini, or "wifi connect" here) or a wired adapter has an address.
         * usb_boot hid, set explicitly, still makes it the keyboard. */
        ESP_LOGW(TAG, "no network set: USB-C stays the console (\"usb hid\" switches)");
    } else {
        usbdev_enter_hid(0);
    }
    vTaskDelete(NULL);
}

/* ------------------------------------------------------------ commands */

static void cmd_usb(int argc, char **argv)
{
    const char *sub = argc > 1 ? argv[1] : "";
    if (!strcmp(sub, "hid")) {
        int dm = argc > 2 ? atoi(argv[2]) : 0;
        console_ok("usb hid%s%s", dm ? ", reverting unless 'usb keep' within " : "", dm ? argv[2] : "");
        vTaskDelay(pdMS_TO_TICKS(50));
        usbdev_enter_hid(dm);
        return;
    }
    if (!strcmp(sub, "console")) {
        console_ok("usb console: restarting with USB-C as the console");
        vTaskDelay(pdMS_TO_TICKS(100));
        usbdev_enter_console();
        return;
    }
    if (!strcmp(sub, "keep")) {
        usbdev_keep();
        console_ok("usb keep");
        return;
    }
    if (!strcmp(sub, "boot") && argc > 2) {
        if (strcmp(argv[2], "hid") && strcmp(argv[2], "console")) {
            console_err("usage: usb boot hid|console");
            return;
        }
        cfg_set_str("usb_boot", argv[2]);
        console_ok("usb boot %s", argv[2]);
        return;
    }
    usbdev_status_t st;
    usbdev_status(&st);
    console_ok("usb %s mounted %d suspended %d remote_wakeup %d leds 0x%02x reports %u dropped %u deadman %d",
               st.mode == USBC_HID ? "hid" : "console", st.mounted, st.suspended, st.remote_wakeup, st.leds,
               (unsigned)st.reports, (unsigned)st.dropped, st.deadman_s);
}

static uint8_t buttons_by_name(const char *s)
{
    if (!strcmp(s, "left")) {
        return KVM_BTN_LEFT;
    }
    if (!strcmp(s, "right")) {
        return KVM_BTN_RIGHT;
    }
    if (!strcmp(s, "middle")) {
        return KVM_BTN_MIDDLE;
    }
    return (uint8_t)strtoul(s, NULL, 0);
}

/*
 * hid key NAME [down|up]      tap (default), press or release a key
 * hid combo ctrl+alt+del      hold all but the last, tap the last, release
 * hid type TEXT               type text (US layout)
 * hid rel DX DY [BUTTONS]     relative mouse move
 * hid abs X Y [BUTTONS]       absolute pointer, 0..32767
 * hid click [left|right|middle]
 * hid wheel N
 * hid consumer USAGE          media key, e.g. 0xE9 volume up
 * hid system power|sleep|wake
 * hid release                 everything up
 */
static void cmd_hid(int argc, char **argv)
{
    const char *sub = argc > 1 ? argv[1] : "";
    if (!strcmp(sub, "key") && argc > 2) {
        uint8_t u = hk_by_name(argv[2]);
        if (!u) {
            console_err("unknown key %s", argv[2]);
            return;
        }
        const char *how = argc > 3 ? argv[3] : "tap";
        if (strcmp(how, "up")) {
            kvm_key(u, true);
        }
        if (strcmp(how, "down")) {
            kvm_key(u, false);
        }
        console_ok("key 0x%02x %s", u, how);
    } else if (!strcmp(sub, "combo") && argc > 2) {
        uint8_t u[8];
        int n = hk_parse_combo(argv[2], u, 8);
        if (!n) {
            console_err("cannot parse %s", argv[2]);
            return;
        }
        for (int i = 0; i < n; i++) {
            kvm_key(u[i], true);
        }
        for (int i = n - 1; i >= 0; i--) {
            kvm_key(u[i], false);
        }
        console_ok("combo %d keys", n);
    } else if (!strcmp(sub, "type") && argc > 2) {
        console_ok("type %d", kvm_type(argv[2]));
    } else if ((!strcmp(sub, "rel") || !strcmp(sub, "abs")) && argc > 3) {
        uint8_t b = argc > 4 ? buttons_by_name(argv[4]) : 0;
        if (sub[0] == 'r') {
            kvm_mouse_rel(b, (int16_t)atoi(argv[2]), (int16_t)atoi(argv[3]), 0, 0);
        } else {
            kvm_mouse_abs(b, (uint16_t)atoi(argv[2]), (uint16_t)atoi(argv[3]), 0, 0);
        }
        console_ok("%s", sub);
    } else if (!strcmp(sub, "click")) {
        uint8_t b = argc > 2 ? buttons_by_name(argv[2]) : KVM_BTN_LEFT;
        kvm_mouse_rel(b, 0, 0, 0, 0);
        kvm_mouse_rel(0, 0, 0, 0, 0);
        console_ok("click");
    } else if (!strcmp(sub, "wheel") && argc > 2) {
        kvm_mouse_rel(0, 0, 0, (int8_t)atoi(argv[2]), 0);
        console_ok("wheel");
    } else if (!strcmp(sub, "consumer") && argc > 2) {
        kvm_consumer((uint16_t)strtoul(argv[2], NULL, 0));
        console_ok("consumer");
    } else if (!strcmp(sub, "system") && argc > 2) {
        uint8_t u = !strcmp(argv[2], "power") ? 0x81 : !strcmp(argv[2], "sleep") ? 0x82 : !strcmp(argv[2], "wake") ? 0x83 : 0;
        if (!u) {
            console_err("usage: hid system power|sleep|wake");
            return;
        }
        kvm_system(u);
        console_ok("system 0x%02x", u);
    } else if (!strcmp(sub, "release")) {
        kvm_release_all();
        console_ok("release");
    } else {
        console_err("usage: hid key|combo|type|rel|abs|click|wheel|consumer|system|release ...");
    }
}

/* jiggle: the mouse jiggler's state; the interval is the setting "jiggle" (0 off, 10-3600 s) */
static void cmd_jiggle(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    int s = usbdev_jiggle_s(), raw = cfg_get_int("jiggle", 0);
    char iv[48];
    if (s) {
        snprintf(iv, sizeof(iv), "%d s", s);
    } else if (raw) {
        snprintf(iv, sizeof(iv), "off (setting %d is outside 10-3600)", raw);
    } else {
        snprintf(iv, sizeof(iv), "off");
    }
    console_ok("jiggle %s, nudges sent %u, %u s since the last input", iv, (unsigned)usbdev_jiggle_nudges(),
               (unsigned)usbdev_idle_s());
}

void usbdev_init(void)
{
    s_cdc_lock = xSemaphoreCreateMutex();
    s_req = xQueueCreate(4, sizeof(req_t));
    s_hidq = xQueueCreate(64, sizeof(hid_ev_t));
    const esp_timer_create_args_t ta = {.callback = on_deadman, .name = "usb-deadman"};
    esp_timer_create(&ta, &s_deadman);
    xTaskCreate(mode_task, "usbmode", 6144, NULL, 4, NULL);
    xTaskCreate(hid_task, "hid", 5120, NULL, 6, NULL);
    sapp_on_exit(usb_exit);
    console_register("usb", "usb [hid [deadman_s] | console | keep | boot hid|console]: USB-C mode", cmd_usb);
    console_register("jiggle", "jiggle: mouse jiggler state (set it with: cfg jiggle SECONDS, 0 = off)", cmd_jiggle);
    console_register("hid", "hid key|combo|type|rel|abs|click|wheel|consumer|system|release ...: send to the target",
                     cmd_hid);
    if (s_force_console == FORCE_CONSOLE_MAGIC) {
        s_force_console = 0;
        ESP_LOGW(TAG, "switched back to the console: USB-C stays the console until the next start");
        return;
    }
    s_force_console = 0;
    xTaskCreate(boot_task, "usbboot", 4096, NULL, 3, NULL);
}
