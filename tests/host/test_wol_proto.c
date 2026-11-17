#include <string.h>
#include "wol_proto.h"
#include "t.h"

static void test_parse(void)
{
    uint8_t m[6];
    CHECK(wol_parse_mac("aa:bb:cc:dd:ee:ff", m));
    CHECK(m[0] == 0xaa && m[1] == 0xbb && m[2] == 0xcc && m[3] == 0xdd && m[4] == 0xee && m[5] == 0xff);
    CHECK(wol_parse_mac("00-1A-2b-3C-4d-5E", m));
    CHECK(m[0] == 0x00 && m[1] == 0x1a && m[2] == 0x2b && m[3] == 0x3c && m[4] == 0x4d && m[5] == 0x5e);

    uint8_t keep[6] = {1, 2, 3, 4, 5, 6};
    memcpy(m, keep, 6);
    const char *bad[] = {
        "", "aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee:ff:00", "aa:bb:cc:dd:ee:fg", "aa:bb:cc:dd:ee:f",
        "aa:bb-cc:dd:ee:ff",        /* mixed separators */
        "aabbccddeeff",             /* no separators */
        "aa.bb.cc.dd.ee.ff", "aabb.ccdd.eeff", " aa:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff ",
        "aa:bb:cc:dd:ee:ff\n", "a:b:c:d:e:f", "aa:bb:cc:dd:ee:ff:", "0x:bb:cc:dd:ee:ff",
        "aa::bb:cc:dd:ee:ff", "+a:bb:cc:dd:ee:ff",
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        CHECK(!wol_parse_mac(bad[i], m));
    }
    CHECK(!wol_parse_mac(NULL, m));
    CHECK(!memcmp(m, keep, 6));         /* a failed parse leaves the output alone */
}

static void test_normalise(void)
{
    char out[WOL_MAC_STR_LEN];
    CHECK(wol_normalise_mac("AA-BB-CC-DD-EE-0F", out));
    CHECK(!strcmp(out, "aa:bb:cc:dd:ee:0f"));
    CHECK(wol_normalise_mac("02:00:5e:00:00:01", out));
    CHECK(!strcmp(out, "02:00:5e:00:00:01"));
    strcpy(out, "untouched");
    CHECK(!wol_normalise_mac("nonsense", out));
    CHECK(!strcmp(out, "untouched"));
    /* what is stored parses back to the same bytes */
    uint8_t a[6], b[6];
    CHECK(wol_parse_mac("DE:AD:BE:EF:00:42", a));
    wol_format_mac(a, out);
    CHECK(wol_parse_mac(out, b) && !memcmp(a, b, 6));
}

static void test_packet(void)
{
    const uint8_t mac[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    uint8_t p[WOL_PACKET_LEN + 1];
    memset(p, 0x5A, sizeof(p));
    wol_build_packet(mac, p);
    CHECK(WOL_PACKET_LEN == 102);
    for (int i = 0; i < 6; i++) {
        CHECK(p[i] == 0xFF);
    }
    for (int r = 0; r < 16; r++) {
        CHECK(!memcmp(p + 6 + 6 * r, mac, 6));
    }
    CHECK(p[WOL_PACKET_LEN] == 0x5A);   /* nothing written past the end */
}

int main(void)
{
    test_parse();
    test_normalise();
    test_packet();
    return DONE();
}
