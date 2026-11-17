#include <string.h>
#include "vnc_proto.h"
#include "t.h"
#ifdef HAVE_MBEDTLS_DES
#include "vnc_auth.h"
#endif

static void test_version(void)
{
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.008\n") == 8);
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.889\n") == 8);     /* Apple */
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.007\n") == 7);
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.003\n") == 3);
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.005\n") == 3);
    CHECK(vp_client_minor((const uint8_t *)"RFB 004.000\n") == -1);
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.00x\n") == -1);
    CHECK(vp_client_minor((const uint8_t *)"RFB 003.008 ") == -1);
    CHECK(vp_client_minor((const uint8_t *)"GET / HTTP/1") == -1);
}

static void test_msgs(void)
{
    CHECK(vp_msg_len(0) == 19 && vp_msg_len(2) == 3 && vp_msg_len(3) == 9);
    CHECK(vp_msg_len(4) == 7 && vp_msg_len(5) == 5 && vp_msg_len(6) == 7);
    CHECK(vp_msg_len(1) == -1 && vp_msg_len(150) == -1 && vp_msg_len(255) == -1);
    vp_enc_t e;
    int32_t a[] = {16, 7, -26, -32, -223, 0};
    vp_encodings(a, 6, &e);
    CHECK(e.tight && e.desktop_size && e.quality == 6);
    int32_t b[] = {0, 1, -224};
    vp_encodings(b, 3, &e);
    CHECK(!e.tight && !e.desktop_size && e.quality == -1);
    int32_t c[] = {-33, -22, 7};
    vp_encodings(c, 3, &e);
    CHECK(e.tight && e.quality == -1);
    int32_t many[VP_ENC_MAX + 2];
    for (int i = 0; i < VP_ENC_MAX + 2; i++) {
        many[i] = 0;
    }
    many[VP_ENC_MAX] = 7;           /* beyond the entries looked at */
    vp_encodings(many, VP_ENC_MAX + 2, &e);
    CHECK(!e.tight);
}

static void test_compact(void)
{
    uint8_t o[3];
    CHECK(vp_compact_len(0, o) == 1 && o[0] == 0);
    CHECK(vp_compact_len(127, o) == 1 && o[0] == 127);
    CHECK(vp_compact_len(128, o) == 2 && o[0] == 0x80 && o[1] == 0x01);
    CHECK(vp_compact_len(16383, o) == 2 && o[0] == 0xFF && o[1] == 0x7F);
    CHECK(vp_compact_len(16384, o) == 3 && o[0] == 0x80 && o[1] == 0x80 && o[2] == 0x01);
    CHECK(vp_compact_len(40386, o) == 3 && o[0] == 0xC2 && o[1] == 0xBB && o[2] == 0x02);
    CHECK(vp_compact_len(VP_TIGHT_MAX, o) == 3 && o[0] == 0xFF && o[1] == 0xFF && o[2] == 0xFF);
    CHECK(vp_compact_len(VP_TIGHT_MAX + 1, o) == 0);
    /* decode every length back the way a client does */
    for (uint32_t len = 0; len <= VP_TIGHT_MAX; len += 997) {
        int n = vp_compact_len(len, o);
        uint32_t v = o[0] & 0x7F;
        if (o[0] & 0x80) {
            v |= (uint32_t)(o[1] & 0x7F) << 7;
            if (o[1] & 0x80) {
                v |= (uint32_t)o[2] << 14;
            }
        }
        if (v != len || n != (len < 128 ? 1 : len < 16384 ? 2 : 3)) {
            CHECK(!"compact length round trip");
            break;
        }
    }
}

static void test_auth(void)
{
    uint8_t k[8];
    vp_des_key("test1234", k);
    CHECK(!memcmp(k, "\x2e\xa6\xce\x2e\x8c\x4c\xcc\x2c", 8));
    vp_des_key("password-longer", k);      /* the first 8 characters only */
    CHECK(!memcmp(k, "\x0e\x86\xce\xce\xee\xf6\x4e\x26", 8));
    vp_des_key("a", k);
    CHECK(!memcmp(k, "\x86\0\0\0\0\0\0\0", 8));
    vp_des_key("", k);
    CHECK(!memcmp(k, "\0\0\0\0\0\0\0\0", 8));
    CHECK(vp_equal_ct((const uint8_t *)"abcd", (const uint8_t *)"abcd", 4));
    CHECK(!vp_equal_ct((const uint8_t *)"abcd", (const uint8_t *)"abce", 4));
    CHECK(!vp_equal_ct((const uint8_t *)"xbcd", (const uint8_t *)"abcd", 4));
#ifdef HAVE_MBEDTLS_DES
    /* known answers from an independent DES (Python cryptography), challenge 00..0f */
    uint8_t ch[16], r[16];
    for (int i = 0; i < 16; i++) {
        ch[i] = (uint8_t)i;
    }
    CHECK(vnc_auth_response("test1234", ch, r) == 0);
    CHECK(!memcmp(r, "\x6c\xc4\xe1\x8b\x1f\xca\x17\x78\x61\xbb\xa3\xc6\x8e\xbc\x91\x8f", 16));
    CHECK(vnc_auth_response("password-longer", ch, r) == 0);
    CHECK(!memcmp(r, "\xb8\x66\x92\x41\x25\xc8\xee\xbb\x9d\xeb\xc1\xdb\x61\xc5\x38\xe2", 16));
    CHECK(vnc_auth_response("a", ch, r) == 0);
    CHECK(!memcmp(r, "\x44\x94\x07\xfb\x6f\x71\xbd\x51\x7a\xca\x76\x86\x65\x68\xa4\xe2", 16));
#else
    printf("note: no mbedTLS source found, DES known answers skipped\n");
#endif
}

static void test_keysyms(void)
{
    int s;
    CHECK(vp_keysym_usage('a', &s) == 0x04 && s == 0);
    CHECK(vp_keysym_usage('A', &s) == 0x04 && s == 0);         /* case follows Shift/Caps */
    CHECK(vp_keysym_usage('1', &s) == 0x1E && s == -1);
    CHECK(vp_keysym_usage('!', &s) == 0x1E && s == 1);
    CHECK(vp_keysym_usage('/', &s) == 0x38 && s == -1);
    CHECK(vp_keysym_usage('?', &s) == 0x38 && s == 1);
    CHECK(vp_keysym_usage(' ', &s) == 0x2C && s == 0);
    CHECK(vp_keysym_usage('~', &s) == 0x35 && s == 1);
    CHECK(vp_keysym_usage(0x01000041, &s) == 0x04);             /* Unicode 'A' */
    CHECK(vp_keysym_usage(0xFF0D, &s) == 0x28 && s == 0);       /* Return */
    CHECK(vp_keysym_usage(0xFF08, &s) == 0x2A);
    CHECK(vp_keysym_usage(0xFFFF, &s) == 0x4C);
    CHECK(vp_keysym_usage(0xFFBE, &s) == 0x3A);                 /* F1 */
    CHECK(vp_keysym_usage(0xFFC9, &s) == 0x45);                 /* F12 */
    CHECK(vp_keysym_usage(0xFFCA, &s) == 0x68);                 /* F13 */
    CHECK(vp_keysym_usage(0xFFD5, &s) == 0x73);                 /* F24 */
    CHECK(vp_keysym_usage(0xFFD6, &s) == 0);                    /* F25 */
    CHECK(vp_keysym_usage(0xFFB0, &s) == 0x62);                 /* KP_0 */
    CHECK(vp_keysym_usage(0xFFB1, &s) == 0x59);
    CHECK(vp_keysym_usage(0xFFB9, &s) == 0x61);                 /* KP_9 */
    CHECK(vp_keysym_usage(0xFFE1, &s) == 0xE1 && vp_keysym_usage(0xFFE2, &s) == 0xE5);
    CHECK(vp_keysym_usage(0xFFE3, &s) == 0xE0 && vp_keysym_usage(0xFFEA, &s) == 0xE6);
    CHECK(vp_keysym_usage(0xFFEB, &s) == 0xE3 && vp_keysym_usage(0xFFEC, &s) == 0xE7);
    CHECK(vp_keysym_usage(0xFF51, &s) == 0x50 && vp_keysym_usage(0xFF54, &s) == 0x51);
    CHECK(vp_keysym_usage(0xE9, &s) == 0);                      /* e-acute: not on a US layout */
    CHECK(vp_keysym_usage(0x1F, &s) == 0 && vp_keysym_usage(0x7F, &s) == 0);
    CHECK(vp_keysym_usage(0xFFFFFFFF, &s) == 0);
}

static int ev(vp_keys_t *k, uint32_t sym, int down, vp_hid_t o[VP_KEY_OUT_MAX])
{
    return vp_key_event(k, sym, down != 0, o);
}

#define IS(o, i, u, d) ((o)[i].usage == (u) && (o)[i].down == (d))

static void test_key_events(void)
{
    vp_keys_t k;
    vp_hid_t o[VP_KEY_OUT_MAX];
    vp_keys_clear(&k);
    /* plain tap */
    CHECK(ev(&k, 'a', 1, o) == 1 && IS(o, 0, 0x04, true));
    CHECK(ev(&k, 'a', 1, o) == 0);                  /* auto-repeat */
    CHECK(ev(&k, 'a', 0, o) == 1 && IS(o, 0, 0x04, false));
    CHECK(ev(&k, 'a', 0, o) == 0 && k.n == 0);      /* up of a key not held */
    /* Shift held by the client, 'A' down, Shift up, 'a' up: the key is released */
    CHECK(ev(&k, 0xFFE1, 1, o) == 1 && IS(o, 0, 0xE1, true));
    CHECK(ev(&k, 'A', 1, o) == 1 && IS(o, 0, 0x04, true));
    CHECK(ev(&k, 0xFFE1, 0, o) == 1 && IS(o, 0, 0xE1, false));
    CHECK(ev(&k, 'a', 0, o) == 1 && IS(o, 0, 0x04, false) && k.n == 0);
    /* '!' without Shift from the client: Shift around the key-down only */
    CHECK(ev(&k, '!', 1, o) == 3 && IS(o, 0, 0xE1, true) && IS(o, 1, 0x1E, true) && IS(o, 2, 0xE1, false));
    CHECK(ev(&k, 'b', 1, o) == 1 && IS(o, 0, 0x05, true));     /* overlapping key: no Shift */
    CHECK(ev(&k, '!', 0, o) == 1 && IS(o, 0, 0x1E, false));
    CHECK(ev(&k, 'b', 0, o) == 1 && IS(o, 0, 0x05, false));
    /* '!' with the client's Shift: nothing added */
    ev(&k, 0xFFE2, 1, o);
    CHECK(ev(&k, '!', 1, o) == 1 && IS(o, 0, 0x1E, true));
    /* '1' up while Shift is still held: the usage is released */
    CHECK(ev(&k, '1', 0, o) == 1 && IS(o, 0, 0x1E, false));
    /* '/' while the client holds Shift (a non-US client layout): Shift lifted for it */
    CHECK(ev(&k, '/', 1, o) == 3 && IS(o, 0, 0xE5, false) && IS(o, 1, 0x38, true) && IS(o, 2, 0xE5, true));
    CHECK(ev(&k, '/', 0, o) == 1 && IS(o, 0, 0x38, false));
    ev(&k, 0xFFE1, 1, o);
    CHECK(ev(&k, '/', 1, o) == 5 && IS(o, 0, 0xE1, false) && IS(o, 1, 0xE5, false) && IS(o, 2, 0x38, true) &&
          IS(o, 3, 0xE1, true) && IS(o, 4, 0xE5, true));
    ev(&k, '/', 0, o);
    ev(&k, 0xFFE1, 0, o);
    CHECK(ev(&k, 0xFFE2, 0, o) == 1 && IS(o, 0, 0xE5, false) && k.n == 0);
    /* two keysyms on one usage: released when the last goes */
    CHECK(ev(&k, 0xFF8D, 1, o) == 1 && IS(o, 0, 0x58, true));
    CHECK(ev(&k, 0xFF0D, 1, o) == 1 && IS(o, 0, 0x28, true));
    CHECK(ev(&k, 0xFF09, 1, o) == 1);
    CHECK(ev(&k, 0xFE20, 1, o) == 0);               /* same usage as Tab, already down */
    CHECK(ev(&k, 0xFF09, 0, o) == 0);
    CHECK(ev(&k, 0xFE20, 0, o) == 1 && IS(o, 0, 0x2B, false));
    vp_keys_clear(&k);
    /* Shift+7 on a non-US viewer: '/' down, Shift up, '7' up. '7' is another usage (0x24),
     * so nothing pairs: every non-modifier key is released, Ctrl stays. */
    ev(&k, 0xFFE3, 1, o);                           /* Control_L */
    ev(&k, 0xFFE1, 1, o);                           /* Shift_L */
    CHECK(ev(&k, '/', 1, o) == 3 && IS(o, 1, 0x38, true));
    CHECK(ev(&k, 0xFFE1, 0, o) == 1 && IS(o, 0, 0xE1, false));
    CHECK(ev(&k, '7', 0, o) == 1 && IS(o, 0, 0x38, false) && k.n == 1 && k.held[0].usage == 0xE0);
    CHECK(ev(&k, '/', 0, o) == 0);                  /* its own up later: already released */
    ev(&k, 0xFFE3, 0, o);
    CHECK(k.n == 0);
    /* an unknown keysym's up releases held keys too */
    ev(&k, 'q', 1, o);
    ev(&k, 'w', 1, o);
    CHECK(ev(&k, 0x12345678, 1, o) == 0);
    CHECK(ev(&k, 0x12345678, 0, o) == 2 && !o[0].down && !o[1].down && k.n == 0);
    /* 16 unpaired downs cannot wedge the table: one unmatched up empties it */
    for (int i = 0; i < VP_HELD_MAX; i++) {
        CHECK(ev(&k, 0xFFBE + (uint32_t)i, 1, o) == 1);
    }
    CHECK(ev(&k, 'z', 1, o) == 0 && k.n == VP_HELD_MAX);    /* full: dropped */
    CHECK(ev(&k, 0xFFBE, 0, o) == 1 && k.n == VP_HELD_MAX - 1);
    CHECK(ev(&k, 'z', 0, o) == VP_HELD_MAX - 1 && k.n == 0);
    CHECK(ev(&k, 'z', 1, o) == 1);                  /* typing works again */
}

static void test_pointer(void)
{
    vp_ptr_t p;
    vp_pointer(0, 0, 0, 0, 1920, 1080, &p);
    CHECK(p.x == 0 && p.y == 0 && p.buttons == 0 && p.wheel == 0 && p.pan == 0);
    vp_pointer(0, 1, 1919, 1079, 1920, 1080, &p);
    CHECK(p.x == 32767 && p.y == 32767 && p.buttons == 0x01);
    vp_pointer(0, 0, 60000, 60000, 1920, 1080, &p);        /* outside: clamped */
    CHECK(p.x == 32767 && p.y == 32767);
    vp_pointer(0, 0, 959, 0, 1919, 1, &p);
    CHECK(p.x == 16383 && p.y == 0);
    vp_pointer(0, 0, 5, 5, 0, 1, &p);                       /* degenerate framebuffer */
    CHECK(p.x == 0 && p.y == 0);
    vp_pointer(0, 2, 0, 0, 100, 100, &p);
    CHECK(p.buttons == 0x04);                               /* VNC middle */
    vp_pointer(0, 4, 0, 0, 100, 100, &p);
    CHECK(p.buttons == 0x02);                               /* VNC right */
    vp_pointer(0, 0x08, 0, 0, 100, 100, &p);
    CHECK(p.wheel == 1 && p.buttons == 0);
    vp_pointer(0x08, 0x08, 0, 0, 100, 100, &p);
    CHECK(p.wheel == 0);                                    /* held, not pressed again */
    vp_pointer(0x08, 0x10, 0, 0, 100, 100, &p);
    CHECK(p.wheel == -1);
    vp_pointer(0, 0x20, 0, 0, 100, 100, &p);
    CHECK(p.pan == -1);
    vp_pointer(0, 0x40 | 1, 0, 0, 100, 100, &p);
    CHECK(p.pan == 1 && p.buttons == 0x01);
}

int main(void)
{
    test_version();
    test_msgs();
    test_compact();
    test_auth();
    test_keysyms();
    test_key_events();
    test_pointer();
    return DONE();
}
