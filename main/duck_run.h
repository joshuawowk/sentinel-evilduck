/*
 * Running DuckScript on the device: a background task runs a whole script through the
 * interpreter (duckscript.c) with a device io that types on the target via the USB-C HID
 * gadget (usb_dev.c), honours the attack-mode gate, reads/writes SD files, drives the
 * status colour and keeps a short run log. A single line can also be run synchronously.
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

void duck_run_init(void);

/* Load `name` (library or SD) and run it on the background task. False if a script is
 * already running or the name was not found. */
bool duck_run_start(const char *name);

/* Run one DuckScript line immediately (a quick command), synchronously on the caller's
 * task. Returns true on success. */
bool duck_run_send(const char *line);

/* Ask the running script to stop; cuts any in-progress typing and releases all keys. */
void duck_run_stop(void);

bool duck_running(void);

/* Snapshot of the run state for status output (any argument may be NULL). */
void duck_status(char *script, size_t slen, uint32_t *line, char *err, size_t elen, bool *running);

/* The run log as newline-joined text; returns bytes written. */
int  duck_log_text(char *out, size_t outlen);

/* The current status colour as 0xRRGGBB, or -1 when the indicator is off (for the UI). */
int  duck_status_color(void);
