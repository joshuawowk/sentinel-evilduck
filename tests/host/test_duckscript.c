/* The DuckScript interpreter driven against a recording mock io: each side effect appends
 * a token to a transcript the test asserts on. */
#include <ctype.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>
#include "duckscript.h"
#include "t.h"

typedef struct {
    char buf[8192];
    size_t n;
    bool hid;
    char fname[64];
    char fdata[2048];
} mock_t;

static void rec(mock_t *m, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    m->n += (size_t)vsnprintf(m->buf + m->n, sizeof(m->buf) - m->n, fmt, ap);
    va_end(ap);
}

static void m_type(void *c, const char *t) { rec((mock_t *)c, "T<%s>", t); }
static void m_delay(void *c, uint32_t ms)  { rec((mock_t *)c, "D<%u>", (unsigned)ms); }
static void m_led(void *c, int r, int g, int b)
{
    if (r < 0) {
        rec((mock_t *)c, "L<off>");
    } else {
        rec((mock_t *)c, "L<%d,%d,%d>", r, g, b);
    }
}
static void m_combo(void *c, const uint8_t *u, int n)
{
    mock_t *m = c;
    rec(m, "C<");
    for (int i = 0; i < n; i++) {
        rec(m, "%02x", u[i]);
    }
    rec(m, ">");
}
static void m_keycode(void *c, uint8_t mods, const uint8_t *k, int n)
{
    mock_t *m = c;
    rec(m, "K<%02x", mods);
    for (int i = 0; i < n; i++) {
        rec(m, ",%02x", k[i]);
    }
    rec(m, ">");
}
static bool m_hid(void *c) { return ((mock_t *)c)->hid; }
static bool m_setloc(void *c, const char *name)
{
    rec((mock_t *)c, "O<%s>", name);
    return strcasecmp(name, "us") == 0;
}
static void m_attack(void *c, const char *args)
{
    mock_t *m = c;
    rec(m, "A<%s>", args);
    /* faithful to attackmode::applyFromString: OFF wins; else HID/KEYBOARD -> hid on;
     * neither matched -> hid defaults on */
    char up[64];
    size_t i = 0;
    for (; args[i] && i < sizeof(up) - 1; i++) {
        up[i] = (char)toupper((unsigned char)args[i]);
    }
    up[i] = 0;
    if (strstr(up, "OFF")) {
        m->hid = false;
    } else {
        m->hid = strstr(up, "HID") || strstr(up, "KEYBOARD") ? true
                 : (strstr(up, "STORAGE") || strstr(up, "MSC") || strstr(up, "DISK")) ? false : true;
    }
}
static int m_read(void *c, const char *ref, char *out, size_t len)
{
    mock_t *m = c;
    rec(m, "R<%s>", ref);
    if (strcmp(ref, m->fname) != 0) {
        return -1;
    }
    strncpy(out, m->fdata, len - 1);
    out[len - 1] = 0;
    return (int)strlen(out);
}
static bool m_write(void *c, const char *ref, const char *data, bool append)
{
    mock_t *m = c;
    rec(m, "W<%s%s>", ref, append ? "+" : "");
    strncpy(m->fname, ref, sizeof(m->fname) - 1);
    if (append) {
        strncat(m->fdata, data, sizeof(m->fdata) - strlen(m->fdata) - 1);
    } else {
        strncpy(m->fdata, data, sizeof(m->fdata) - 1);
    }
    return true;
}
static void m_log(void *c, int lv, const char *msg) { if (lv >= 2) rec((mock_t *)c, "E<%s>", msg); }

static mock_t M;

static int run(const char *script)
{
    memset(&M, 0, sizeof(M));
    M.hid = true;
    duck_io_t io = {
        .ctx = &M, .type = m_type, .combo = m_combo, .keycode = m_keycode, .delay_ms = m_delay,
        .led = m_led, .set_locale = m_setloc, .hid_enabled = m_hid, .attackmode = m_attack,
        .read_file = m_read, .write_file = m_write, .log = m_log,
    };
    return duckscript_run(script, &io, NULL, 0);
}

static void test_string_and_keys(void)
{
    CHECK(run("REM a comment\nSTRING hello $missing\nENTER") == 0);
    CHECK(!strcmp(M.buf, "T<hello $missing>C<28>"));

    /* GUI r -> modifier 0xE3 then key r(0x15), pressed together */
    CHECK(run("GUI r") == 0);
    CHECK(!strcmp(M.buf, "C<e315>"));

    /* CTRL ALT DELETE */
    CHECK(run("CTRL ALT DELETE") == 0);
    CHECK(!strcmp(M.buf, "C<e0e24c>"));

    /* STRINGLN appends an Enter via a trailing newline */
    CHECK(run("STRINGLN hi") == 0);
    CHECK(!strcmp(M.buf, "T<hi>T<\n>"));
}

static void test_vars(void)
{
    CHECK(run("VAR $u = admin\nSTRING user:$u") == 0);
    CHECK(!strcmp(M.buf, "T<user:admin>"));

    /* DEFINE alias, and quotes are stripped */
    CHECK(run("DEFINE $q = \"quoted value\"\nSTRING [$q]") == 0);
    CHECK(!strcmp(M.buf, "T<[quoted value]>"));
}

static void test_delay_default(void)
{
    CHECK(run("DELAY 250\nSTRING x") == 0);
    CHECK(!strcmp(M.buf, "D<250>T<x>"));

    /* DEFAULT_DELAY applies after each emitting command */
    CHECK(run("DEFAULTDELAY 100\nSTRING a\nSTRING b") == 0);
    CHECK(!strcmp(M.buf, "T<a>D<100>T<b>D<100>"));
}

static void test_repeat(void)
{
    CHECK(run("STRING z\nREPEAT 3") == 0);
    CHECK(!strcmp(M.buf, "T<z>T<z>T<z>T<z>"));   /* original + 3 replays */
    /* REPEAT with nothing to repeat is an error */
    CHECK(run("REPEAT 2") == 2);
}

static void test_if_else(void)
{
    CHECK(run("VAR $x = 5\nIF $x==5\nSTRING yes\nELSE\nSTRING no\nENDIF\nSTRING done") == 0);
    CHECK(!strcmp(M.buf, "T<yes>T<done>"));

    CHECK(run("VAR $x = 1\nIF $x==2\nSTRING yes\nELSE\nSTRING no\nENDIF") == 0);
    CHECK(!strcmp(M.buf, "T<no>"));

    /* truthy form */
    CHECK(run("VAR $f = 1\nIF $f\nSTRING on\nENDIF") == 0);
    CHECK(!strcmp(M.buf, "T<on>"));
}

static void test_while(void)
{
    /* runs the body once, clears the flag, exits cleanly, continues after */
    CHECK(run("VAR $go = 1\nWHILE $go\nSTRING x\nVAR $go = 0\nENDWHILE\nSTRING after") == 0);
    CHECK(!strcmp(M.buf, "T<x>T<after>"));

    /* zero-iteration WHILE: body skipped, rest of script still runs (the deliberate fix) */
    CHECK(run("VAR $go = 0\nWHILE $go\nSTRING never\nENDWHILE\nSTRING after") == 0);
    CHECK(!strcmp(M.buf, "T<after>"));
}

static void test_attackmode_gate(void)
{
    /* ATTACKMODE OFF suppresses keystroke commands but non-HID commands still run */
    CHECK(run("ATTACKMODE OFF\nSTRING nope\nLED 1 2 3") == 0);
    CHECK(!strcmp(M.buf, "A<OFF>L<1,2,3>"));

    /* back on */
    CHECK(run("ATTACKMODE HID\nSTRING yes") == 0);
    CHECK(!strcmp(M.buf, "A<HID>T<yes>"));
}

static void test_keycode_led_locale(void)
{
    CHECK(run("KEYCODE 0x01 0x04") == 0);
    CHECK(!strcmp(M.buf, "K<01,04>"));

    CHECK(run("LED 10 20 30\nLED OFF") == 0);
    CHECK(!strcmp(M.buf, "L<10,20,30>L<off>"));

    CHECK(run("LOCALE US") == 0);
    CHECK(!strcmp(M.buf, "O<US>"));
    /* an unsupported locale name is a line error (mock accepts only US) */
    CHECK(run("LOCALE DE") == 2);
}

static void test_file_io(void)
{
    CHECK(run("SAVE sd:loot.txt STRING first\n"
              "APPEND sd:loot.txt STRING second\n"
              "READ sd:loot.txt $data\n"
              "STRING [$data]") == 0);
    CHECK(strstr(M.buf, "W<sd:loot.txt>") != NULL);
    CHECK(strstr(M.buf, "W<sd:loot.txt+>") != NULL);
    CHECK(strstr(M.buf, "T<[firstsecond]>") != NULL);
}

int main(void)
{
    test_string_and_keys();
    test_vars();
    test_delay_default();
    test_repeat();
    test_if_else();
    test_while();
    test_attackmode_gate();
    test_keycode_led_locale();
    test_file_io();
    return DONE();
}
