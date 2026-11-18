#include "store.h"
#include "library.h"
#include "board.h"
#include "esp_log.h"
#include <ctype.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static const char *TAG = "evilduck.store";

#define DUCK_DIR BOARD_SD_MOUNT "/sentinel/evilduck"

void store_init(void)
{
    if (!board_sd_mounted()) {
        ESP_LOGI(TAG, "no SD card: library only, user scripts cannot be saved");
        return;
    }
    mkdir(BOARD_SD_MOUNT "/sentinel", 0777);
    mkdir(DUCK_DIR, 0777);
    ESP_LOGI(TAG, "SD scripts in %s", DUCK_DIR);
}

bool store_sd_ready(void)
{
    return board_sd_mounted();
}

/* strip an optional sd:/SD: prefix, return a pointer to the basename part */
static const char *strip_sd(const char *name, bool *had_prefix)
{
    bool p = false;
    if (!strncasecmp(name, "sd:", 3)) {
        name += 3;
        p = true;
    }
    if (had_prefix) {
        *had_prefix = p;
    }
    return name;
}

bool store_name_ok(const char *name)
{
    const char *base = strip_sd(name, NULL);
    size_t n = strlen(base);
    if (n == 0 || n > 64) {
        return false;
    }
    if (strstr(base, "..")) {
        return false;
    }
    /* must end in .txt or .duck */
    const char *dot = strrchr(base, '.');
    if (!dot || (strcasecmp(dot, ".txt") != 0 && strcasecmp(dot, ".duck") != 0)) {
        return false;
    }
    for (const char *p = base; *p; p++) {
        char c = *p;
        if (!(isalnum((unsigned char)c) || c == '_' || c == '.' || c == '-')) {
            return false;       /* no slash, backslash or anything else */
        }
    }
    return true;
}

static bool sd_path(const char *name, char *out, size_t outlen)
{
    const char *base = strip_sd(name, NULL);
    if (strstr(base, "..")) {
        return false;       /* no path traversal out of the script directory */
    }
    int n = snprintf(out, outlen, "%s/%s", DUCK_DIR, base);
    return n > 0 && (size_t)n < outlen;
}

static char *read_whole(const char *path, size_t *len_out)
{
    FILE *f = fopen(path, "rb");
    if (!f) {
        return NULL;
    }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz < 0) {
        fclose(f);
        return NULL;
    }
    char *buf = malloc((size_t)sz + 1);
    if (!buf) {
        fclose(f);
        return NULL;
    }
    size_t got = fread(buf, 1, (size_t)sz, f);
    fclose(f);
    buf[got] = 0;
    if (len_out) {
        *len_out = got;
    }
    return buf;
}

static const duck_lib_t *lib_find(const char *name)
{
    for (int i = 0; i < store_lib_count(); i++) {
        const duck_lib_t *s = store_lib_at(i);
        if (!strcasecmp(s->name, name)) {
            return s;
        }
    }
    /* convenience: a bare name with no extension matches "<name>.txt" */
    if (!strchr(name, '.')) {
        char withext[80];
        snprintf(withext, sizeof(withext), "%s.txt", name);
        for (int i = 0; i < store_lib_count(); i++) {
            const duck_lib_t *s = store_lib_at(i);
            if (!strcasecmp(s->name, withext)) {
                return s;
            }
        }
    }
    return NULL;
}

char *store_load(const char *name, bool *from_sd)
{
    bool had_prefix = false;
    const char *base = strip_sd(name, &had_prefix);
    if (from_sd) {
        *from_sd = false;
    }

    /* SD first (an sd: prefix forces it) */
    if (board_sd_mounted()) {
        char path[160];
        if (sd_path(base, path, sizeof(path))) {
            char *txt = read_whole(path, NULL);
            if (txt) {
                if (from_sd) {
                    *from_sd = true;
                }
                return txt;
            }
        }
    }
    if (had_prefix) {
        return NULL;    /* sd: was explicit, do not fall back to the library */
    }

    /* embedded library */
    const duck_lib_t *s = lib_find(base);
    if (s) {
        return strdup(s->body);
    }
    return NULL;
}

bool store_save(const char *name, const char *content)
{
    if (!store_name_ok(name) || !board_sd_mounted()) {
        return false;
    }
    char path[160];
    if (!sd_path(name, path, sizeof(path))) {
        return false;
    }
    FILE *f = fopen(path, "wb");
    if (!f) {
        return false;
    }
    size_t len = strlen(content);
    bool ok = fwrite(content, 1, len, f) == len;
    fclose(f);
    return ok;
}

bool store_delete(const char *name)
{
    if (!store_name_ok(name) || !board_sd_mounted()) {
        return false;
    }
    char path[160];
    if (!sd_path(name, path, sizeof(path))) {
        return false;
    }
    return remove(path) == 0;
}

int store_read_file(const char *ref, char *out, size_t outlen)
{
    if (!board_sd_mounted()) {
        return -1;
    }
    char path[160];
    if (!sd_path(ref, path, sizeof(path))) {
        return -1;
    }
    FILE *f = fopen(path, "rb");
    if (!f) {
        return -1;
    }
    size_t got = fread(out, 1, outlen - 1, f);
    fclose(f);
    out[got] = 0;
    return (int)got;
}

bool store_write_file(const char *ref, const char *data, bool append)
{
    if (!board_sd_mounted()) {
        return false;
    }
    mkdir(BOARD_SD_MOUNT "/sentinel", 0777);
    mkdir(DUCK_DIR, 0777);
    char path[160];
    if (!sd_path(ref, path, sizeof(path))) {
        return false;
    }
    FILE *f = fopen(path, append ? "ab" : "wb");
    if (!f) {
        return false;
    }
    size_t len = strlen(data);
    bool ok = fwrite(data, 1, len, f) == len;
    fclose(f);
    return ok;
}

int store_lib_count(void)
{
    return duck_library_count;
}

const duck_lib_t *store_lib_at(int i)
{
    return &duck_library[i];
}

int store_list_sd(void (*cb)(const char *name, void *arg), void *arg)
{
    if (!board_sd_mounted()) {
        return 0;
    }
    DIR *d = opendir(DUCK_DIR);
    if (!d) {
        return 0;
    }
    int count = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        const char *dot = strrchr(e->d_name, '.');
        if (dot && (strcasecmp(dot, ".txt") == 0 || strcasecmp(dot, ".duck") == 0)) {
            if (cb) {
                cb(e->d_name, arg);
            }
            count++;
        }
    }
    closedir(d);
    return count;
}
