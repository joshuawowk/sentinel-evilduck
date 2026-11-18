#include <ctype.h>
#include <stdlib.h>
#include <string.h>
#include "hid_keys.h"

void hk_clear(hk_state_t *s)
{
    memset(s, 0, sizeof(*s));
}

static bool is_mod(uint8_t u)
{
    return u >= 0xE0 && u <= 0xE7;
}

bool hk_press(hk_state_t *s, uint8_t usage)
{
    if (usage == 0) {
        return false;
    }
    if (is_mod(usage)) {
        uint8_t bit = (uint8_t)(1u << (usage - 0xE0));
        if (s->mods & bit) {
            return false;
        }
        s->mods |= bit;
        return true;
    }
    for (int i = 0; i < 6; i++) {
        if (s->keys[i] == usage) {
            return false;
        }
    }
    for (int i = 0; i < 6; i++) {
        if (s->keys[i] == 0) {
            s->keys[i] = usage;
            return true;
        }
    }
    return false;
}

bool hk_release(hk_state_t *s, uint8_t usage)
{
    if (is_mod(usage)) {
        uint8_t bit = (uint8_t)(1u << (usage - 0xE0));
        if (!(s->mods & bit)) {
            return false;
        }
        s->mods &= (uint8_t)~bit;
        return true;
    }
    for (int i = 0; i < 6; i++) {
        if (s->keys[i] == usage) {
            /* keep the remaining keys in press order, without gaps */
            memmove(&s->keys[i], &s->keys[i + 1], (size_t)(5 - i));
            s->keys[5] = 0;
            return true;
        }
    }
    return false;
}

void hk_report(const hk_state_t *s, uint8_t out[8])
{
    out[0] = s->mods;
    out[1] = 0;
    memcpy(&out[2], s->keys, 6);
}

bool hk_ascii(char c, uint8_t *usage, uint8_t *mods)
{
    *mods = 0;
    if (c >= 'a' && c <= 'z') {
        *usage = (uint8_t)(0x04 + (c - 'a'));
        return true;
    }
    if (c >= 'A' && c <= 'Z') {
        *usage = (uint8_t)(0x04 + (c - 'A'));
        *mods = HK_MOD_LSHIFT;
        return true;
    }
    if (c >= '1' && c <= '9') {
        *usage = (uint8_t)(0x1E + (c - '1'));
        return true;
    }
    /* unshifted, then shifted, per usage 0x1E.. for the digit row and 0x2C.. for the rest */
    static const struct {
        char plain, shifted;
        uint8_t usage;
    } T[] = {
        {'0', ')', 0x27}, {0, '!', 0x1E}, {0, '@', 0x1F}, {0, '#', 0x20}, {0, '$', 0x21}, {0, '%', 0x22},
        {0, '^', 0x23}, {0, '&', 0x24}, {0, '*', 0x25}, {0, '(', 0x26}, {'\n', 0, 0x28}, {'\t', 0, 0x2B},
        {' ', 0, 0x2C}, {'-', '_', 0x2D}, {'=', '+', 0x2E}, {'[', '{', 0x2F}, {']', '}', 0x30}, {'\\', '|', 0x31},
        {';', ':', 0x33}, {'\'', '"', 0x34}, {'`', '~', 0x35}, {',', '<', 0x36}, {'.', '>', 0x37}, {'/', '?', 0x38},
        {'\b', 0, 0x2A}, {0x1B, 0, 0x29},
    };
    for (size_t i = 0; i < sizeof(T) / sizeof(T[0]); i++) {
        if (T[i].plain && c == T[i].plain) {
            *usage = T[i].usage;
            return true;
        }
        if (T[i].shifted && c == T[i].shifted) {
            *usage = T[i].usage;
            *mods = HK_MOD_LSHIFT;
            return true;
        }
    }
    return false;
}

static const struct {
    const char *name;
    uint8_t usage;
} NAMES[] = {
    {"enter", 0x28}, {"return", 0x28}, {"esc", 0x29}, {"escape", 0x29}, {"backspace", 0x2A}, {"bs", 0x2A},
    {"tab", 0x2B}, {"space", 0x2C}, {"minus", 0x2D}, {"equal", 0x2E}, {"capslock", 0x39}, {"caps", 0x39},
    {"printscreen", 0x46}, {"prtsc", 0x46}, {"sysrq", 0x46}, {"scrolllock", 0x47}, {"pause", 0x48},
    {"insert", 0x49}, {"ins", 0x49}, {"home", 0x4A}, {"pageup", 0x4B}, {"pgup", 0x4B}, {"delete", 0x4C},
    {"del", 0x4C}, {"end", 0x4D}, {"pagedown", 0x4E}, {"pgdn", 0x4E}, {"right", 0x4F}, {"left", 0x50},
    {"down", 0x51}, {"up", 0x52}, {"numlock", 0x53}, {"menu", 0x65}, {"application", 0x65}, {"power", 0x66},
    {"ctrl", 0xE0}, {"control", 0xE0}, {"lctrl", 0xE0}, {"shift", 0xE1}, {"lshift", 0xE1}, {"alt", 0xE2},
    {"lalt", 0xE2}, {"option", 0xE2}, {"gui", 0xE3}, {"win", 0xE3}, {"super", 0xE3}, {"meta", 0xE3},
    {"cmd", 0xE3}, {"lgui", 0xE3}, {"rctrl", 0xE4}, {"rightctrl", 0xE4}, {"rshift", 0xE5},
    {"rightshift", 0xE5}, {"ralt", 0xE6}, {"rightalt", 0xE6}, {"altgr", 0xE6}, {"rgui", 0xE7}, {"rightgui", 0xE7},
};

uint8_t hk_by_name(const char *name)
{
    if (!name || !*name) {
        return 0;
    }
    if (isdigit((unsigned char)name[0]) && name[1]) {
        char *end;
        long v = strtol(name, &end, 0);
        if (!*end) {
            return v > 0 && v < 256 ? (uint8_t)v : 0;
        }
    }
    char low[16];
    size_t n = strlen(name);
    if (n >= sizeof(low)) {
        return 0;
    }
    for (size_t i = 0; i <= n; i++) {
        low[i] = (char)tolower((unsigned char)name[i]);
    }
    if (n == 1) {
        uint8_t u, m;
        if (hk_ascii(low[0], &u, &m)) {
            return u;               /* the key, without the shift a character may need */
        }
        return 0;
    }
    if (low[0] == 'f' && isdigit((unsigned char)low[1])) {
        int f = atoi(low + 1);
        if (f >= 1 && f <= 12) {
            return (uint8_t)(0x3A + f - 1);
        }
        if (f >= 13 && f <= 24) {
            return (uint8_t)(0x68 + f - 13);
        }
        return 0;
    }
    for (size_t i = 0; i < sizeof(NAMES) / sizeof(NAMES[0]); i++) {
        if (!strcmp(low, NAMES[i].name)) {
            return NAMES[i].usage;
        }
    }
    return 0;
}

int hk_parse_combo(const char *combo, uint8_t *usages, int max)
{
    char part[16];
    int count = 0;
    const char *p = combo;
    while (*p) {
        const char *plus = strchr(p, '+');
        size_t n = plus ? (size_t)(plus - p) : strlen(p);
        if (plus && n == 0 && plus[1] == 0) {
            n = 1;          /* a trailing "+" is the key itself, e.g. "shift++" */
        }
        if (n == 0 || n >= sizeof(part) || count >= max) {
            return 0;
        }
        memcpy(part, p, n);
        part[n] = 0;
        uint8_t u = hk_by_name(part);
        if (!u) {
            return 0;
        }
        usages[count++] = u;
        p += n;
        if (*p == '+') {
            p++;
        }
    }
    return count;
}
