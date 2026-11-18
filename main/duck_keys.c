#include "duck_keys.h"
#include "hid_keys.h"
#include <ctype.h>
#include <string.h>

/* Names DuckScript accepts that hk_by_name() does not already map. Everything hk_by_name
 * knows (single characters, F1-F24, enter/esc/tab/arrows-as-up/down/left/right, the
 * modifier aliases ctrl/alt/gui/win/cmd/..., and bare numeric usages) is left to it. */
static const struct {
    const char *name;
    uint8_t usage;
} ALIASES[] = {
    /* arrow long names (hk_by_name has up/down/left/right) */
    {"uparrow", 0x52}, {"downarrow", 0x51}, {"leftarrow", 0x50}, {"rightarrow", 0x4F},
    /* a couple of key aliases */
    {"break", 0x48}, {"app", 0x65},
    /* punctuation by name (US layout) */
    {"comma", 0x36}, {"period", 0x37}, {"dot", 0x37}, {"semicolon", 0x33},
    {"slash", 0x38}, {"backslash", 0x31}, {"quote", 0x34}, {"apostrophe", 0x34},
    {"grave", 0x35}, {"backtick", 0x35}, {"lbrace", 0x2F}, {"leftbrace", 0x2F},
    {"rbrace", 0x30}, {"rightbrace", 0x30},
    /* numeric keypad */
    {"num_0", 0x62}, {"num_1", 0x59}, {"num_2", 0x5A}, {"num_3", 0x5B}, {"num_4", 0x5C},
    {"num_5", 0x5D}, {"num_6", 0x5E}, {"num_7", 0x5F}, {"num_8", 0x60}, {"num_9", 0x61},
    {"num_dot", 0x63}, {"num_slash", 0x54}, {"num_asterisk", 0x55}, {"num_asterix", 0x55},
    {"num_minus", 0x56}, {"num_plus", 0x57}, {"num_enter", 0x58},
    /* modifier aliases hk_by_name lacks */
    {"windows", 0xE3}, {"command", 0xE3}, {"rightwindows", 0xE7},
};

uint8_t duck_key_usage(const char *name)
{
    if (!name || !*name) {
        return 0;
    }
    char low[24];
    size_t n = strlen(name);
    if (n < sizeof(low)) {
        for (size_t i = 0; i <= n; i++) {
            low[i] = (char)tolower((unsigned char)name[i]);
        }
        for (size_t i = 0; i < sizeof(ALIASES) / sizeof(ALIASES[0]); i++) {
            if (!strcmp(low, ALIASES[i].name)) {
                return ALIASES[i].usage;
            }
        }
    }
    return hk_by_name(name);
}
