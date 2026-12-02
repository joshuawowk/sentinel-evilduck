/*
 * Keyboard-locale mapping: Unicode codepoint -> the key chord(s) that type it on a
 * given physical layout. Pure logic, no ESP-IDF dependency, unit-tested on a PC
 * (tests/host/test_hid_locale.c).
 *
 * Clean-room: each layout is derived from the published physical key assignments, not
 * copied from any GPL locale table. US is handled by hid_keys.c::hk_ascii; the other
 * layouts carry their own override/extension tables here.
 *
 * Usages and the HK_MOD_* modifier bits are the USB HID Keyboard/Keypad codes from
 * hid_keys.h. AltGr is the right-alt modifier HK_MOD_RALT.
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* One keystroke: a key usage pressed with a modifier bitmask (HK_MOD_*). */
typedef struct {
    uint8_t usage;
    uint8_t mods;
} hk_chord_t;

/*
 * Decode one UTF-8 codepoint from the NUL-terminated string `s`. Writes the codepoint to
 * *cp and returns the number of bytes consumed (1..4), or 0 at the end of the string. An
 * ill-formed sequence yields U+FFFD and consumes one byte, so callers always advance.
 */
int hk_utf8_next(const char *s, uint32_t *cp);

/* True if `name` (case-insensitive) is a layout this build knows: us, de, gb, fr, es, it. */
bool hk_locale_known(const char *name);

/*
 * Map codepoint `cp` to the key chord(s) that type it on layout `name`. Writes up to two
 * chords to out[] — one for a direct key, two when a dead-accent key precedes a base key
 * (e.g. acute then the vowel) — and returns the chord count (1 or 2), or 0 if `cp` cannot
 * be typed on that layout. A NULL or unknown layout is treated as US.
 */
int hk_locale_chords(const char *name, uint32_t cp, hk_chord_t out[2]);

#ifdef __cplusplus
}
#endif
