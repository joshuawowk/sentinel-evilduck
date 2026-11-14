#include <string.h>
#include "hid_keys.h"
#include "t.h"

static void test_state(void)
{
    hk_state_t s;
    uint8_t r[8];
    hk_clear(&s);
    CHECK(hk_press(&s, 0x04));          /* a */
    CHECK(!hk_press(&s, 0x04));         /* already down: no change */
    CHECK(hk_press(&s, 0xE1));          /* left shift */
    hk_report(&s, r);
    CHECK(r[0] == HK_MOD_LSHIFT && r[1] == 0 && r[2] == 0x04 && r[3] == 0);
    for (uint8_t u = 0x05; u < 0x0A; u++) {
        CHECK(hk_press(&s, u));         /* fills slots 2..6 */
    }
    CHECK(!hk_press(&s, 0x0A));         /* a seventh key is ignored */
    CHECK(hk_release(&s, 0x05));
    hk_report(&s, r);
    CHECK(r[2] == 0x04 && r[3] == 0x06 && r[6] == 0x09 && r[7] == 0);   /* order kept, no gap */
    CHECK(!hk_release(&s, 0x05));
    CHECK(hk_release(&s, 0xE1));
    CHECK(!hk_release(&s, 0xE1));
    hk_report(&s, r);
    CHECK(r[0] == 0);
    CHECK(!hk_press(&s, 0));
}

static void test_ascii(void)
{
    uint8_t u, m;
    CHECK(hk_ascii('a', &u, &m) && u == 0x04 && m == 0);
    CHECK(hk_ascii('Z', &u, &m) && u == 0x1D && m == HK_MOD_LSHIFT);
    CHECK(hk_ascii('1', &u, &m) && u == 0x1E && m == 0);
    CHECK(hk_ascii('0', &u, &m) && u == 0x27 && m == 0);
    CHECK(hk_ascii('!', &u, &m) && u == 0x1E && m == HK_MOD_LSHIFT);
    CHECK(hk_ascii(')', &u, &m) && u == 0x27 && m == HK_MOD_LSHIFT);
    CHECK(hk_ascii('\n', &u, &m) && u == 0x28 && m == 0);
    CHECK(hk_ascii(' ', &u, &m) && u == 0x2C);
    CHECK(hk_ascii('"', &u, &m) && u == 0x34 && m == HK_MOD_LSHIFT);
    CHECK(hk_ascii('~', &u, &m) && u == 0x35 && m == HK_MOD_LSHIFT);
    CHECK(hk_ascii('?', &u, &m) && u == 0x38 && m == HK_MOD_LSHIFT);
    CHECK(!hk_ascii((char)0xE9, &u, &m));
    /* every printable ASCII character is typeable */
    for (int c = 0x20; c < 0x7F; c++) {
        CHECK(hk_ascii((char)c, &u, &m));
    }
}

static void test_names(void)
{
    CHECK(hk_by_name("enter") == 0x28);
    CHECK(hk_by_name("ENTER") == 0x28);
    CHECK(hk_by_name("f1") == 0x3A);
    CHECK(hk_by_name("F12") == 0x45);
    CHECK(hk_by_name("f13") == 0x68);
    CHECK(hk_by_name("f24") == 0x73);
    CHECK(hk_by_name("f25") == 0);
    CHECK(hk_by_name("a") == 0x04);
    CHECK(hk_by_name("A") == 0x04);
    CHECK(hk_by_name("!") == 0x1E);     /* the key, not the shift */
    CHECK(hk_by_name("ctrl") == 0xE0);
    CHECK(hk_by_name("altgr") == 0xE6);
    CHECK(hk_by_name("0x29") == 0x29);
    CHECK(hk_by_name("41") == 41);
    CHECK(hk_by_name("nonsense") == 0);
    CHECK(hk_by_name("") == 0);
    CHECK(hk_by_name("averyveryverylongname") == 0);
}

static void test_combo(void)
{
    uint8_t u[8];
    CHECK(hk_parse_combo("ctrl+alt+del", u, 8) == 3 && u[0] == 0xE0 && u[1] == 0xE2 && u[2] == 0x4C);
    CHECK(hk_parse_combo("gui+r", u, 8) == 2 && u[0] == 0xE3 && u[1] == 0x15);
    CHECK(hk_parse_combo("shift++", u, 8) == 2 && u[0] == 0xE1 && u[1] == 0x2E);
    CHECK(hk_parse_combo("ctrl+bogus", u, 8) == 0);
    CHECK(hk_parse_combo("a+b+c", u, 2) == 0);      /* too many for the buffer */
    CHECK(hk_parse_combo("f5", u, 8) == 1 && u[0] == 0x3E);
}

int main(void)
{
    test_state();
    test_ascii();
    test_names();
    test_combo();
    return DONE();
}
