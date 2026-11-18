/*
 * Attack mode: whether USB-C acts as a HID keyboard to the target, and (not in this build)
 * USB mass storage. Reset to HID-on / storage-off at every boot, exactly like the original
 * EvilDuck — attack mode is never persisted. USB mass storage is not implemented on the P4
 * yet; a request for it is accepted but logged as unsupported (see docs/evilduck/design.md).
 */
#pragma once
#include <stdbool.h>

void attackmode_init(void);
bool attackmode_hid(void);
bool attackmode_storage(void);          /* always false in this build */
/* Parse an ATTACKMODE argument string the way the original does (case-insensitive
 * substring match: OFF wins; else HID/KEYBOARD -> HID on, STORAGE/MSC/DISK -> storage;
 * an unrecognised argument still turns HID on). */
void attackmode_apply(const char *modes);
/* "hid", "storage", "hid+storage" or "off" — for status output. */
const char *attackmode_str(void);
