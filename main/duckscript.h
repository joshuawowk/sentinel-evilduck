/*
 * DuckScript interpreter — pure logic, no platform dependency, so it is unit-tested on
 * the PC (tests/host) and runs unchanged on the device. All side effects (typing on the
 * target, delays, the status indicator, file I/O, the attack-mode gate, logging, and the
 * cooperative stop check) go through a duck_io_t the caller supplies.
 *
 * Ported faithfully from the original EvilDuck interpreter (duckscript.cpp + com.cpp):
 * the command set, control flow and quirks are reproduced. The one deliberate fix is
 * noted at ENDWHILE in duckscript.c (a zero-iteration WHILE no longer skips the rest of
 * the script). See docs/evilduck/design.md.
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* LED colour passed to io->led: r,g,b in 0..255, or all -1 for "off" (LED OFF). */
typedef struct {
    void *ctx;

    /* Type UTF-8 text on the target as keystrokes (US layout). */
    void (*type)(void *ctx, const char *text);
    /* Press `n` usages together (in order) then release them (reverse order): a key
     * combo such as GUI+r or Ctrl+Alt+Del. Modifiers are usages 0xE0-0xE7. */
    void (*combo)(void *ctx, const uint8_t *usages, int n);
    /* Send one raw HID keyboard report: a modifier bitmask and up to `nkeys` key usages,
     * pressed together then released (the KEYCODE command). */
    void (*keycode)(void *ctx, uint8_t mods, const uint8_t *keys, int nkeys);
    /* Block the running script for `ms` milliseconds (DELAY / WAIT / DEFAULT_DELAY). */
    void (*delay_ms)(void *ctx, uint32_t ms);
    /* Drive the status indicator: r<0 means "off". Honour the disable-LED setting here. */
    void (*led)(void *ctx, int r, int g, int b);
    /* Switch keyboard locale; return false if the name is not supported (US always is). */
    bool (*set_locale)(void *ctx, const char *name);

    /* Attack-mode HID gate: when false, keystroke-emitting commands are no-ops. */
    bool (*hid_enabled)(void *ctx);
    /* ATTACKMODE <args>. */
    void (*attackmode)(void *ctx, const char *args);

    /* READ: load a file's contents (ref may carry an sd: prefix). Returns bytes written
     * to out (NUL-terminated), or -1 on failure. */
    int (*read_file)(void *ctx, const char *ref, char *out, size_t outlen);
    /* SAVE / APPEND: write (or append) text to a file. Returns false on failure. */
    bool (*write_file)(void *ctx, const char *ref, const char *data, bool append);

    /* A log line (level 0 info, 1 warn, 2 error). */
    void (*log)(void *ctx, int level, const char *msg);
    /* Report progress: the 1-based line number about to run. */
    void (*line)(void *ctx, uint32_t lineno);
    /* Cooperative stop: when it returns true the interpreter unwinds at the next line. */
    bool (*stopped)(void *ctx);
} duck_io_t;

/*
 * Run a whole DuckScript program to completion. `text` is the script (it is copied
 * internally, so the caller may free it). Returns 0 on success, or a non-zero code on a
 * command error or if the script was stopped; on error, err (if non-NULL) gets a short
 * message. A NULL callback in io is treated as a no-op (hid_enabled/stopped default to
 * enabled/not-stopped, set_locale defaults to accepting only "US"/"us").
 */
int duckscript_run(const char *text, const duck_io_t *io, char *err, size_t errlen);

/* Exposed for unit testing: evaluate an IF condition string against a variable store. */
struct duck_vars;
bool duckscript_eval_condition(struct duck_vars *vars, const char *expr);
