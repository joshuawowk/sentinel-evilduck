/*
 * USB-C as the KVM's keyboard and mouse to the target (TinyUSB on the P4's OTG FS
 * controller, moved onto the USB-C PHY), plus a CDC-ACM console.
 *
 * Two modes:
 *   console  USB-C is the USB-Serial-JTAG console (as under Sentinel)
 *   hid      USB-C is a composite USB device: boot keyboard, HID pointer (absolute and
 *            relative mouse, media keys, power keys) and a CDC-ACM console
 *
 * At start the app waits `usb_grace` ms (default 4000) in console mode; if a command
 * arrives on USB-Serial-JTAG in that time it stays there, otherwise it switches to the
 * mode in setting `usb_boot` (default hid). Switching to hid with a dead-man time reverts
 * to console unless "usb keep" arrives in time - so a test that loses the board can never
 * strand it.
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

typedef enum { USBC_CONSOLE = 0, USBC_HID } usbc_mode_t;

typedef struct {
    usbc_mode_t mode;
    bool mounted;           /* the target configured the device */
    bool suspended;
    bool remote_wakeup;     /* the target allows us to wake it */
    uint8_t leds;           /* keyboard LEDs from the target: 1 num, 2 caps, 4 scroll */
    uint32_t reports;       /* HID reports sent */
    uint32_t dropped;       /* events dropped (not mounted or queue full) */
    int deadman_s;          /* seconds left before reverting to console, 0 = none */
} usbdev_status_t;

void usbdev_init(void);
void usbdev_status(usbdev_status_t *st);
esp_err_t usbdev_enter_hid(int deadman_s);
esp_err_t usbdev_enter_console(void);
void usbdev_keep(void);

/* ---- Mouse jiggler ----
 * While USB-C is in hid mode with the target attached and awake, and nothing at all has been sent
 * with the kvm_* calls below for `jiggle` seconds, the HID task nudges the pointer +1, -1 in x, and
 * again every `jiggle` seconds while it stays idle. Setting "jiggle": 0 = off (default), else
 * 10-3600 seconds. The nudge is not input: it does not restart the idle time. */
int usbdev_jiggle_s(void);              /* the interval in effect, 0 = off (also for an out-of-range setting) */
uint32_t usbdev_jiggle_nudges(void);    /* nudges sent since start */
uint32_t usbdev_idle_s(void);           /* seconds since the last kvm_* input call or finished event */

/* ---- HID output (any task; events are queued and sent in order) ---- */
#define KVM_BTN_LEFT   0x01
#define KVM_BTN_RIGHT  0x02
#define KVM_BTN_MIDDLE 0x04
#define KVM_BTN_BACK   0x08
#define KVM_BTN_FWD    0x10

void kvm_key(uint8_t usage, bool down);
void kvm_release_all(void);         /* every key and button up (queued: typing in progress finishes first) */
void kvm_stop_typing(void);         /* cut a kvm_type / kvm_keys sequence short between two keys, then release all */
/* Absolute pointer: x, y in 0..32767 across the target's screen. */
void kvm_mouse_abs(uint8_t buttons, uint16_t x, uint16_t y, int8_t wheel, int8_t pan);
void kvm_mouse_rel(uint8_t buttons, int16_t dx, int16_t dy, int8_t wheel, int8_t pan);
/* Consumer page usage (0xE9 volume up, 0xCD play/pause, ...): pressed and released. */
void kvm_consumer(uint16_t usage);
/* Generic Desktop system control: 0x81 power down, 0x82 sleep, 0x83 wake up. */
void kvm_system(uint8_t usage);
/* Type UTF-8 text under the active keyboard locale (see kvm_set_locale; default "us"). The locale
 * is snapshotted now, so a later kvm_set_locale does not change text already queued. A character
 * the locale cannot reach is skipped. Returns the number of bytes queued. */
int kvm_type(const char *text);
/* Set the keyboard locale for later kvm_type calls: "us","de","gb","fr","es","it" (case-
 * insensitive). Returns false and keeps the current locale if the name is unknown. */
bool kvm_set_locale(const char *name);
/* The active keyboard locale name (never NULL). */
const char *kvm_locale(void);
/* Type n steps of (usage, mods) byte pairs, in order, each as a press with those modifiers and a
 * release: the client has done the character -> key mapping for the target's layout. A usage of
 * 0xE0-0xE7 is a modifier key on its own. At most KVM_KEYS_MAX steps. Returns the steps queued.
 * Only kvm_stop_typing() cuts a sequence short. */
#define KVM_KEYS_MAX 4096
int kvm_keys(const uint8_t *steps, int n);
/* Called with the keyboard LED state whenever the target changes it. */
void kvm_set_led_callback(void (*cb)(uint8_t leds));
