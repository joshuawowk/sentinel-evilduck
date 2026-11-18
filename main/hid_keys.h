/*
 * Keyboard logic with no ESP-IDF dependency (unit-tested on a PC, tests/host).
 *
 * Usages are USB HID Keyboard/Keypad page (0x07) codes. 0xE0-0xE7 are the modifiers
 * (LeftCtrl, LeftShift, LeftAlt, LeftGUI, RightCtrl, RightShift, RightAlt, RightGUI) and
 * live in the report's modifier byte, not in its six key slots.
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define HK_MOD_LCTRL  0x01
#define HK_MOD_LSHIFT 0x02
#define HK_MOD_LALT   0x04
#define HK_MOD_LGUI   0x08
#define HK_MOD_RCTRL  0x10
#define HK_MOD_RSHIFT 0x20
#define HK_MOD_RALT   0x40
#define HK_MOD_RGUI   0x80

typedef struct {
    uint8_t mods;
    uint8_t keys[6];    /* 0 = free slot; in press order */
} hk_state_t;

void hk_clear(hk_state_t *s);
/* Press or release `usage`. Returns true if the report changed. A seventh simultaneous
 * key is ignored (returns false), as most keyboards do. */
bool hk_press(hk_state_t *s, uint8_t usage);
bool hk_release(hk_state_t *s, uint8_t usage);
/* The 8-byte boot keyboard report. */
void hk_report(const hk_state_t *s, uint8_t out[8]);

/*
 * One character of text as a key on a US layout. Returns false for characters a US
 * keyboard cannot type. '\n' is Enter, '\t' is Tab.
 */
bool hk_ascii(char c, uint8_t *usage, uint8_t *mods);

/*
 * A key by name: "enter", "esc", "f5", "a", "ctrl", "rightalt", "pgdn", ..., or a number
 * (decimal or 0x..) taken as the usage itself. Returns 0 if unknown.
 */
uint8_t hk_by_name(const char *name);

/*
 * A combination such as "ctrl+alt+del" or "gui+r": every part but the last is held while
 * the last is tapped. Fills `usages` (up to max) in press order; returns the count, 0 if
 * any part is unknown.
 */
int hk_parse_combo(const char *combo, uint8_t *usages, int max);

#ifdef __cplusplus
}
#endif
