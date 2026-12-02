#include "hid_locale.h"
#include "hid_keys.h"
#include "t.h"

/* one-chord expectation */
static int one(const char *loc, uint32_t cp, uint8_t usage, uint8_t mods)
{
    hk_chord_t c[2];
    return hk_locale_chords(loc, cp, c) == 1 && c[0].usage == usage && c[0].mods == mods;
}
/* two-chord (dead-accent) expectation */
static int two(const char *loc, uint32_t cp, uint8_t u0, uint8_t m0, uint8_t u1, uint8_t m1)
{
    hk_chord_t c[2];
    return hk_locale_chords(loc, cp, c) == 2 &&
           c[0].usage == u0 && c[0].mods == m0 && c[1].usage == u1 && c[1].mods == m1;
}
/* not typable */
static int none(const char *loc, uint32_t cp)
{
    hk_chord_t c[2];
    return hk_locale_chords(loc, cp, c) == 0;
}

int main(void)
{
    /* ---- UTF-8 decoder ---- */
    uint32_t cp;
    CHECK(hk_utf8_next("A", &cp) == 1 && cp == 'A');
    CHECK(hk_utf8_next("\xC3\xA4", &cp) == 2 && cp == 0x00E4);      /* ä */
    CHECK(hk_utf8_next("\xE2\x82\xAC", &cp) == 3 && cp == 0x20AC);  /* € */
    CHECK(hk_utf8_next("", &cp) == 0);
    {
        const char *s = "a\xC3\xA4z";        /* a, ä, z */
        int n;
        n = hk_utf8_next(s, &cp); CHECK(n == 1 && cp == 'a'); s += n;
        n = hk_utf8_next(s, &cp); CHECK(n == 2 && cp == 0x00E4); s += n;
        n = hk_utf8_next(s, &cp); CHECK(n == 1 && cp == 'z'); s += n;
        CHECK(hk_utf8_next(s, &cp) == 0);
    }

    /* ---- known names ---- */
    CHECK(hk_locale_known("us") && hk_locale_known("DE") && hk_locale_known("gb"));
    CHECK(!hk_locale_known("xx") && !hk_locale_known(NULL));

    /* ---- US (and NULL == US): hk_ascii baseline ---- */
    CHECK(one("us", 'a', 0x04, 0));
    CHECK(one("us", 'A', 0x04, HK_MOD_LSHIFT));
    CHECK(one("us", '1', 0x1E, 0));
    CHECK(one("us", '@', 0x1F, HK_MOD_LSHIFT));   /* US @ = Shift+2 */
    CHECK(one(NULL, 'z', 0x1D, 0));               /* US z on its own key */
    CHECK(none("us", 0x00E4));                    /* US cannot type ä */
    CHECK(none("us", 0x20AC));                    /* nor € */

    /* ---- German QWERTZ ---- */
    CHECK(one("de", 'z', 0x1C, 0));               /* z sits on the US-y key */
    CHECK(one("de", 'Z', 0x1C, HK_MOD_LSHIFT));
    CHECK(one("de", 'y', 0x1D, 0));               /* y sits on the US-z key */
    CHECK(one("de", 'a', 0x04, 0));               /* unchanged letters fall through to US */
    CHECK(one("de", '5', 0x22, 0));
    CHECK(one("de", 0x00E4, 0x34, 0));            /* ä */
    CHECK(one("de", 0x00F6, 0x33, 0));            /* ö */
    CHECK(one("de", 0x00FC, 0x2F, 0));            /* ü */
    CHECK(one("de", 0x00DF, 0x2D, 0));            /* ß */
    CHECK(one("de", '@', 0x14, HK_MOD_RALT));     /* @ = AltGr+Q */
    CHECK(one("de", 0x20AC, 0x08, HK_MOD_RALT));  /* € = AltGr+E */
    CHECK(one("de", '/', 0x24, HK_MOD_LSHIFT));   /* / = Shift+7 */
    CHECK(one("de", '-', 0x38, 0));               /* - on the US-/ key */
    CHECK(one("de", '_', 0x38, HK_MOD_LSHIFT));
    CHECK(one("de", '=', 0x27, HK_MOD_LSHIFT));   /* = Shift+0 */
    CHECK(one("de", '+', 0x30, 0));
    CHECK(one("de", '"', 0x1F, HK_MOD_LSHIFT));   /* " = Shift+2 */
    CHECK(two("de", '^', 0x35, 0, 0x2C, 0));      /* dead circumflex then space */
    CHECK(two("de", '`', 0x2E, HK_MOD_LSHIFT, 0x2C, 0));

    /* ---- United Kingdom ---- */
    CHECK(one("gb", 'a', 0x04, 0));               /* letters unchanged */
    CHECK(one("gb", '3', 0x20, 0));
    CHECK(one("gb", '"', 0x1F, HK_MOD_LSHIFT));   /* Shift+2 */
    CHECK(one("gb", '@', 0x34, HK_MOD_LSHIFT));   /* Shift+' */
    CHECK(one("gb", 0x00A3, 0x20, HK_MOD_LSHIFT));/* £ = Shift+3 */
    CHECK(one("gb", '#', 0x31, 0));
    CHECK(one("gb", '~', 0x31, HK_MOD_LSHIFT));
    CHECK(one("gb", '\\', 0x64, 0));
    CHECK(one("gb", '|', 0x64, HK_MOD_LSHIFT));
    CHECK(one("gb", 0x20AC, 0x21, HK_MOD_RALT));  /* € = AltGr+4 */

    /* ---- known names (FR/ES/IT) ---- */
    CHECK(hk_locale_known("fr") && hk_locale_known("ES") && hk_locale_known("it"));

    /* ---- French (AZERTY) ---- */
    CHECK(one("fr", 'a', 0x14, 0));               /* a<->q swap */
    CHECK(one("fr", 'q', 0x04, 0));
    CHECK(one("fr", 'z', 0x1A, 0));               /* z<->w swap */
    CHECK(one("fr", 'w', 0x1D, 0));
    CHECK(one("fr", 'm', 0x33, 0));               /* m moved off its US key */
    CHECK(one("fr", 'b', 0x05, 0));               /* unremapped letter falls through to US */
    CHECK(one("fr", '1', 0x1E, HK_MOD_LSHIFT));   /* digits need Shift */
    CHECK(one("fr", '&', 0x1E, 0));
    CHECK(one("fr", '2', 0x1F, HK_MOD_LSHIFT));
    CHECK(one("fr", 0x00E9, 0x1F, 0));            /* é direct on 2-key */
    CHECK(one("fr", 0x00E8, 0x24, 0));            /* è */
    CHECK(one("fr", 0x00E7, 0x26, 0));            /* ç */
    CHECK(one("fr", 0x00E0, 0x27, 0));            /* à */
    CHECK(one("fr", '@', 0x27, HK_MOD_RALT));     /* @ = AltGr+0-key */
    CHECK(one("fr", 0x20AC, 0x08, HK_MOD_RALT));  /* € = AltGr+e */
    CHECK(two("fr", 0x00E2, 0x2F, 0, 0x14, 0));   /* â = dead ^ then a(0x14) */
    CHECK(two("fr", 0x00EB, 0x2F, HK_MOD_LSHIFT, 0x08, 0)); /* ë = dead ¨ then e */
    CHECK(two("fr", '~', 0x1F, HK_MOD_RALT, 0x2C, 0));      /* dead ~ then space */
    CHECK(none("fr", 0x0153));                    /* œ not provided */

    /* ---- Spanish (Spain) ---- */
    CHECK(one("es", 'a', 0x04, 0));               /* letters unchanged from US */
    CHECK(one("es", 0x00F1, 0x33, 0));            /* ñ */
    CHECK(one("es", 0x00D1, 0x33, HK_MOD_LSHIFT));/* Ñ */
    CHECK(one("es", 0x00E7, 0x31, 0));            /* ç */
    CHECK(one("es", '@', 0x1F, HK_MOD_RALT));     /* @ = AltGr+2 */
    CHECK(one("es", 0x00A1, 0x2E, 0));            /* ¡ */
    CHECK(one("es", 0x00BF, 0x2E, HK_MOD_LSHIFT));/* ¿ */
    CHECK(one("es", 0x20AC, 0x08, HK_MOD_RALT));  /* € = AltGr+e */
    CHECK(two("es", 0x00E1, 0x34, 0, 0x04, 0));   /* á = dead ´ then a */
    CHECK(two("es", 0x00E9, 0x34, 0, 0x08, 0));   /* é = dead ´ then e */
    CHECK(two("es", 0x00E0, 0x2F, 0, 0x04, 0));   /* à = dead ` then a */

    /* ---- Italian (no dead keys) ---- */
    CHECK(one("it", 'a', 0x04, 0));               /* letters unchanged from US */
    CHECK(one("it", 0x00F2, 0x33, 0));            /* ò */
    CHECK(one("it", 0x00E8, 0x2F, 0));            /* è */
    CHECK(one("it", 0x00E9, 0x2F, HK_MOD_LSHIFT));/* é */
    CHECK(one("it", 0x00E0, 0x34, 0));            /* à */
    CHECK(one("it", 0x00F9, 0x31, 0));            /* ù */
    CHECK(one("it", 0x00EC, 0x2E, 0));            /* ì */
    CHECK(one("it", '@', 0x33, HK_MOD_RALT));     /* @ = AltGr+ò-key */
    CHECK(one("it", '#', 0x34, HK_MOD_RALT));     /* # = AltGr+à-key */
    CHECK(one("it", '[', 0x2F, HK_MOD_RALT));
    CHECK(one("it", '{', 0x2F, HK_MOD_RALT | HK_MOD_LSHIFT));
    CHECK(one("it", 0x20AC, 0x08, HK_MOD_RALT));  /* € = AltGr+e */
    CHECK(none("it", 0x00E4));                    /* ä untypable: IT has no dead keys */

    return DONE();
}
