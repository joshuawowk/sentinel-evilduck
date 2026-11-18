/*
 * Script storage for EvilDuck: a read-only library embedded in flash (always present) and
 * read/write user scripts on the SD card under /sdcard/sentinel/evilduck/. There is no
 * internal filesystem in this build, so saving/uploading/READ/SAVE/APPEND need an SD card
 * (see docs/evilduck/design.md).
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>

typedef struct {
    const char *name;       /* e.g. "hello.txt" */
    const char *category;   /* "windows" | "linux" | "macos" | "demos" | "examples" */
    const char *body;       /* DuckScript source */
} duck_lib_t;

void store_init(void);
bool store_sd_ready(void);

/* Load a script's text by name. Tries the SD card first (an "sd:" prefix forces SD), then
 * the embedded library. Returns a malloc'd NUL-terminated string the caller frees, or NULL
 * if not found. *from_sd (may be NULL) says where it came from. */
char *store_load(const char *name, bool *from_sd);

/* Save/overwrite or delete a user script on the SD card (basename, .txt/.duck). */
bool store_save(const char *name, const char *content);
bool store_delete(const char *name);

/* READ / SAVE / APPEND file refs (an "sd:" prefix is tolerated; everything lives on SD).
 * read: bytes written to out (NUL-terminated) or -1. write: false on failure. */
int  store_read_file(const char *ref, char *out, size_t outlen);
bool store_write_file(const char *ref, const char *data, bool append);

/* The embedded library. */
int  store_lib_count(void);
const duck_lib_t *store_lib_at(int i);

/* Enumerate .txt/.duck files in the SD script directory; returns the count. */
int  store_list_sd(void (*cb)(const char *name, void *arg), void *arg);

/* True if `name` is a safe script name: an optional sd:/SD: prefix, a basename of only
 * [A-Za-z0-9_.-] ending in .txt or .duck, no "..", no slash or backslash. */
bool store_name_ok(const char *name);
