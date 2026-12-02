/*
 * Clean-room keyboard-locale tables. See hid_locale.h.
 *
 * Each non-US layout lists only the keys that differ from the US layout; anything not
 * listed falls through to hid_keys.c::hk_ascii (the US mapping), which is correct for the
 * keys those layouts share with US. Usages are USB HID page-0x07 codes; AltGr is RALT.
 */
#include "hid_locale.h"
#include "hid_keys.h"
#include <strings.h>

#define SH HK_MOD_LSHIFT
#define AG HK_MOD_RALT
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))

/* A codepoint typed by one key + modifiers. */
typedef struct {
    uint32_t cp;
    uint8_t usage;
    uint8_t mods;
} map_t;

/* A codepoint typed by a dead-accent key then a base key (two keystrokes). */
typedef struct {
    uint32_t cp;
    uint8_t d_usage, d_mods;    /* the dead-accent key */
    uint8_t b_usage, b_mods;    /* the base key (letter, or Space for a lone accent) */
} dead_t;

/* Key usages referenced below (US physical positions):
 *   letters a..z = 0x04..0x1D; digits 1..0 = 0x1E..0x27; Space = 0x2C
 *   0x2D -_  0x2E =+  0x2F [{  0x30 ]}  0x31 \|  0x33 ;:  0x34 '"  0x35 `~
 *   0x36 ,<  0x37 .>  0x38 /?  0x64 = the ISO key between Left-Shift and Z    */
#define SP 0x2C

/* ---------------- German (QWERTZ) ---------------- */
static const map_t DE_DIRECT[] = {
    {'z', 0x1C, 0}, {'Z', 0x1C, SH}, {'y', 0x1D, 0}, {'Y', 0x1D, SH},
    {'"', 0x1F, SH}, {0x00A7, 0x20, SH},             /* § */
    {'&', 0x23, SH}, {'/', 0x24, SH}, {'(', 0x25, SH}, {')', 0x26, SH}, {'=', 0x27, SH},
    {0x00DF, 0x2D, 0}, {'?', 0x2D, SH}, {'\\', 0x2D, AG},   /* ß ? backslash */
    {0x00FC, 0x2F, 0}, {0x00DC, 0x2F, SH},           /* ü Ü */
    {'[', 0x25, AG}, {'{', 0x24, AG},
    {'+', 0x30, 0}, {'*', 0x30, SH}, {'~', 0x30, AG},
    {']', 0x26, AG}, {'}', 0x27, AG},
    {'#', 0x31, 0}, {'\'', 0x31, SH},
    {0x00F6, 0x33, 0}, {0x00D6, 0x33, SH}, {';', 0x36, SH}, {':', 0x37, SH},  /* ö Ö */
    {0x00E4, 0x34, 0}, {0x00C4, 0x34, SH},           /* ä Ä */
    {'-', 0x38, 0}, {'_', 0x38, SH},
    {'@', 0x14, AG}, {0x20AC, 0x08, AG}, {0x00B5, 0x10, AG},  /* @ € µ */
    {'<', 0x64, 0}, {'>', 0x64, SH}, {'|', 0x64, AG},
    {0x00B0, 0x35, SH},                              /* ° */
};
static const dead_t DE_DEAD[] = {
    {'^',    0x35, 0,  SP, 0},   /* dead circumflex + space */
    {'`',    0x2E, SH, SP, 0},   /* dead grave + space */
    {0x00B4, 0x2E, 0,  SP, 0},   /* ´ dead acute + space */
};

/* ---------------- United Kingdom (ISO) ---------------- */
static const map_t GB_DIRECT[] = {
    {'"', 0x1F, SH},            /* Shift+2 */
    {'@', 0x34, SH},            /* Shift+' */
    {0x00A3, 0x20, SH},         /* £  Shift+3 */
    {'#', 0x31, 0}, {'~', 0x31, SH},
    {'\\', 0x64, 0}, {'|', 0x64, SH},
    {0x00AC, 0x35, SH},         /* ¬  Shift+` */
    {0x20AC, 0x21, AG},         /* €  AltGr+4 */
};

/* ---------------- French (AZERTY) ---------------- */
static const map_t FR_DIRECT[] = {
    /* letters AZERTY remaps */
    {'a', 0x14, 0}, {'A', 0x14, SH}, {'q', 0x04, 0}, {'Q', 0x04, SH},
    {'z', 0x1A, 0}, {'Z', 0x1A, SH}, {'w', 0x1D, 0}, {'W', 0x1D, SH},
    {'m', 0x33, 0}, {'M', 0x33, SH},
    /* number row: digits take Shift; symbols/accents sit unshifted */
    {'1', 0x1E, SH}, {'&', 0x1E, 0},
    {'2', 0x1F, SH}, {0x00E9, 0x1F, 0},                 /* é */
    {'3', 0x20, SH}, {'"', 0x20, 0}, {'#', 0x20, AG},
    {'4', 0x21, SH}, {'\'', 0x21, 0}, {'{', 0x21, AG},
    {'5', 0x22, SH}, {'(', 0x22, 0}, {'[', 0x22, AG},
    {'6', 0x23, SH}, {'-', 0x23, 0}, {'|', 0x23, AG},
    {'7', 0x24, SH}, {0x00E8, 0x24, 0},                 /* è */
    {'8', 0x25, SH}, {'_', 0x25, 0}, {'\\', 0x25, AG},
    {'9', 0x26, SH}, {0x00E7, 0x26, 0},                 /* ç */
    {'0', 0x27, SH}, {0x00E0, 0x27, 0}, {'@', 0x27, AG},/* à */
    {')', 0x2D, 0}, {0x00B0, 0x2D, SH}, {']', 0x2D, AG},/* ) ° ] */
    {'=', 0x2E, 0}, {'+', 0x2E, SH}, {'}', 0x2E, AG},
    {'$', 0x30, 0}, {0x00A3, 0x30, SH},                 /* $ £ */
    {'*', 0x31, 0}, {0x00B5, 0x31, SH},                 /* * µ */
    {0x00F9, 0x34, 0}, {'%', 0x34, SH},                 /* ù % */
    {',', 0x10, 0}, {'?', 0x10, SH},
    {';', 0x36, 0}, {'.', 0x36, SH},
    {':', 0x37, 0}, {'/', 0x37, SH},
    {'!', 0x38, 0}, {0x00A7, 0x38, SH},                 /* ! § */
    {'<', 0x64, 0}, {'>', 0x64, SH},
    {0x20AC, 0x08, AG},                                 /* € = AltGr+e */
};
static const dead_t FR_DEAD[] = {
    {0x00E2, 0x2F, 0, 0x14, 0}, {0x00EA, 0x2F, 0, 0x08, 0}, {0x00EE, 0x2F, 0, 0x0C, 0},
    {0x00F4, 0x2F, 0, 0x12, 0}, {0x00FB, 0x2F, 0, 0x18, 0},          /* â ê î ô û (dead ^) */
    {0x00EB, 0x2F, SH, 0x08, 0}, {0x00EF, 0x2F, SH, 0x0C, 0}, {0x00FC, 0x2F, SH, 0x18, 0},
    {0x00E4, 0x2F, SH, 0x14, 0}, {0x00F6, 0x2F, SH, 0x12, 0},        /* ë ï ü ä ö (dead ¨) */
    {'^', 0x2F, 0, SP, 0}, {0x00A8, 0x2F, SH, SP, 0},               /* literal ^ ¨ */
    {'~', 0x1F, AG, SP, 0}, {'`', 0x24, AG, SP, 0},                 /* AltGr dead ~ ` + space */
};

/* ---------------- Spanish (Spain) ---------------- */
static const map_t ES_DIRECT[] = {
    {'"', 0x1F, SH}, {0x00B7, 0x20, SH},                /* " · */
    {'&', 0x23, SH}, {'/', 0x24, SH}, {'(', 0x25, SH}, {')', 0x26, SH}, {'=', 0x27, SH},
    {'|', 0x1E, AG}, {'@', 0x1F, AG}, {'#', 0x20, AG},  /* AltGr 1/2/3 */
    {'\'', 0x2D, 0}, {'?', 0x2D, SH},
    {0x00A1, 0x2E, 0}, {0x00BF, 0x2E, SH},              /* ¡ ¿ */
    {'[', 0x2F, AG},
    {'+', 0x30, 0}, {'*', 0x30, SH}, {']', 0x30, AG},
    {0x00E7, 0x31, 0}, {0x00C7, 0x31, SH}, {'}', 0x31, AG},  /* ç Ç } */
    {0x00F1, 0x33, 0}, {0x00D1, 0x33, SH},              /* ñ Ñ */
    {'{', 0x34, AG},
    {0x00BA, 0x35, 0}, {0x00AA, 0x35, SH}, {'\\', 0x35, AG},  /* º ª \ */
    {';', 0x36, SH}, {':', 0x37, SH},
    {'-', 0x38, 0}, {'_', 0x38, SH},
    {'<', 0x64, 0}, {'>', 0x64, SH},
    {0x20AC, 0x08, AG},
};
static const dead_t ES_DEAD[] = {
    {0x00E1, 0x34, 0, 0x04, 0}, {0x00E9, 0x34, 0, 0x08, 0}, {0x00ED, 0x34, 0, 0x0C, 0},
    {0x00F3, 0x34, 0, 0x12, 0}, {0x00FA, 0x34, 0, 0x18, 0},          /* á é í ó ú (dead ´) */
    {0x00FC, 0x34, SH, 0x18, 0},                                     /* ü (dead ¨) */
    {0x00E0, 0x2F, 0, 0x04, 0}, {0x00E8, 0x2F, 0, 0x08, 0},          /* à è (dead `) */
    {0x00B4, 0x34, 0, SP, 0}, {0x00A8, 0x34, SH, SP, 0},             /* literal ´ ¨ */
    {'`', 0x2F, 0, SP, 0}, {'^', 0x2F, SH, SP, 0},                  /* literal ` ^ */
    {'~', 0x21, AG, SP, 0},                                          /* AltGr+4 dead ~ + space */
};

/* ---------------- Italian ---------------- */
static const map_t IT_DIRECT[] = {
    {'"', 0x1F, SH}, {0x00A3, 0x20, SH},                /* " £ */
    {'&', 0x23, SH}, {'/', 0x24, SH}, {'(', 0x25, SH}, {')', 0x26, SH}, {'=', 0x27, SH},
    {'\'', 0x2D, 0}, {'?', 0x2D, SH},
    {0x00EC, 0x2E, 0}, {'^', 0x2E, SH},                 /* ì ^ */
    {0x00E8, 0x2F, 0}, {0x00E9, 0x2F, SH}, {'[', 0x2F, AG}, {'{', 0x2F, AG | SH},  /* è é [ { */
    {'+', 0x30, 0}, {'*', 0x30, SH}, {']', 0x30, AG}, {'}', 0x30, AG | SH},
    {0x00F9, 0x31, 0}, {0x00A7, 0x31, SH},              /* ù § */
    {0x00F2, 0x33, 0}, {0x00E7, 0x33, SH}, {'@', 0x33, AG},  /* ò ç @ */
    {0x00E0, 0x34, 0}, {0x00B0, 0x34, SH}, {'#', 0x34, AG},  /* à ° # */
    {'\\', 0x35, 0}, {'|', 0x35, SH},
    {';', 0x36, SH}, {':', 0x37, SH},
    {'-', 0x38, 0}, {'_', 0x38, SH},
    {'<', 0x64, 0}, {'>', 0x64, SH},
    {0x20AC, 0x08, AG},
};

typedef struct {
    const char *name;
    const map_t *direct;
    size_t n_direct;
    const dead_t *dead;
    size_t n_dead;
} layout_t;

static const layout_t LOCALES[] = {
    {"us", NULL, 0, NULL, 0},
    {"de", DE_DIRECT, ARRAY_SIZE(DE_DIRECT), DE_DEAD, ARRAY_SIZE(DE_DEAD)},
    {"gb", GB_DIRECT, ARRAY_SIZE(GB_DIRECT), NULL, 0},
    {"fr", FR_DIRECT, ARRAY_SIZE(FR_DIRECT), FR_DEAD, ARRAY_SIZE(FR_DEAD)},
    {"es", ES_DIRECT, ARRAY_SIZE(ES_DIRECT), ES_DEAD, ARRAY_SIZE(ES_DEAD)},
    {"it", IT_DIRECT, ARRAY_SIZE(IT_DIRECT), NULL, 0},
};

static const layout_t *find_locale(const char *name)
{
    if (!name) {
        return NULL;
    }
    for (size_t i = 0; i < ARRAY_SIZE(LOCALES); i++) {
        if (!strcasecmp(name, LOCALES[i].name)) {
            return &LOCALES[i];
        }
    }
    return NULL;
}

int hk_utf8_next(const char *s, uint32_t *cp)
{
    const unsigned char *u = (const unsigned char *)s;
    if (!u[0]) {
        return 0;
    }
    if (u[0] < 0x80) {
        *cp = u[0];
        return 1;
    }
    if ((u[0] & 0xE0) == 0xC0 && (u[1] & 0xC0) == 0x80) {
        uint32_t c = ((uint32_t)(u[0] & 0x1F) << 6) | (u[1] & 0x3F);
        if (c >= 0x80) {
            *cp = c;
            return 2;
        }
    } else if ((u[0] & 0xF0) == 0xE0 && (u[1] & 0xC0) == 0x80 && (u[2] & 0xC0) == 0x80) {
        uint32_t c = ((uint32_t)(u[0] & 0x0F) << 12) | ((uint32_t)(u[1] & 0x3F) << 6) | (u[2] & 0x3F);
        if (c >= 0x800) {
            *cp = c;
            return 3;
        }
    } else if ((u[0] & 0xF8) == 0xF0 && (u[1] & 0xC0) == 0x80 && (u[2] & 0xC0) == 0x80 && (u[3] & 0xC0) == 0x80) {
        uint32_t c = ((uint32_t)(u[0] & 0x07) << 18) | ((uint32_t)(u[1] & 0x3F) << 12) |
                     ((uint32_t)(u[2] & 0x3F) << 6) | (u[3] & 0x3F);
        if (c >= 0x10000 && c <= 0x10FFFF) {
            *cp = c;
            return 4;
        }
    }
    *cp = 0xFFFD;       /* ill-formed: emit the replacement char, consume one byte */
    return 1;
}

bool hk_locale_known(const char *name)
{
    return find_locale(name) != NULL;
}

int hk_locale_chords(const char *name, uint32_t cp, hk_chord_t out[2])
{
    const layout_t *L = find_locale(name);
    if (L) {
        for (size_t i = 0; i < L->n_direct; i++) {
            if (L->direct[i].cp == cp) {
                out[0].usage = L->direct[i].usage;
                out[0].mods = L->direct[i].mods;
                return 1;
            }
        }
        for (size_t i = 0; i < L->n_dead; i++) {
            if (L->dead[i].cp == cp) {
                out[0].usage = L->dead[i].d_usage;
                out[0].mods = L->dead[i].d_mods;
                out[1].usage = L->dead[i].b_usage;
                out[1].mods = L->dead[i].b_mods;
                return 2;
            }
        }
    }
    if (cp < 0x80) {
        uint8_t u, m;
        if (hk_ascii((char)cp, &u, &m)) {
            out[0].usage = u;
            out[0].mods = m;
            return 1;
        }
    }
    return 0;
}
