/*
 * DuckScript key names -> USB HID Keyboard/Keypad usage codes. A thin layer over the
 * shared hid_keys.c (hk_by_name): it adds the names DuckScript uses that hk_by_name does
 * not already know (arrow aliases, numpad keys, punctuation names, WINDOWS/COMMAND), then
 * falls back to hk_by_name for everything else (single characters, F-keys, the modifier
 * aliases, numeric usages). Pure logic, unit-tested in tests/host.
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* The HID usage for a DuckScript key name (case-insensitive), or 0 if unknown. */
uint8_t duck_key_usage(const char *name);

/* True if the usage is a modifier key (LeftCtrl..RightGUI, 0xE0-0xE7). */
static inline bool duck_key_is_modifier(uint8_t usage)
{
    return usage >= 0xE0 && usage <= 0xE7;
}
