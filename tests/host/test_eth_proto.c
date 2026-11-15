#include <stdlib.h>
#include <string.h>
#include "eth_proto.h"
#include "t.h"

/* ---- descriptor builder */
static uint8_t g_cfg[512];
static size_t g_n;
static void put(const uint8_t *d, size_t n) { memcpy(g_cfg + g_n, d, n); g_n += n; }
#define PUT(...) do { const uint8_t d_[] = {__VA_ARGS__}; put(d_, sizeof(d_)); } while (0)
static void cfg_begin(uint8_t value) { g_n = 0; PUT(9, 0x02, 0, 0, 2, value, 0, 0x80, 50); }
static size_t cfg_end(void) { g_cfg[2] = (uint8_t)g_n; g_cfg[3] = (uint8_t)(g_n >> 8); return g_n; }

/* An RTL8153 in its CDC-ECM configuration, as lsusb shows such adapters */
static size_t ecm_cfg(bool with_union)
{
    cfg_begin(2);
    PUT(9, 0x04, 0, 0, 1, 0x02, 0x06, 0x00, 0);         /* comm interface 0, ECM */
    PUT(5, 0x24, 0x00, 0x10, 0x01);                     /* CDC header */
    if (with_union) {
        PUT(5, 0x24, 0x06, 0, 1);                       /* union: master 0, slave 1 */
    }
    PUT(13, 0x24, 0x0F, 3, 0, 0, 0, 0, 0xEA, 0x05, 0, 0, 0);    /* ethernet: iMAC 3, seg 1514 */
    PUT(7, 0x05, 0x83, 0x03, 16, 0, 8);                 /* interrupt IN 0x83, 16 bytes */
    PUT(9, 0x04, 1, 0, 0, 0x0A, 0, 0, 0);               /* data interface 1, alt 0: no endpoints */
    PUT(9, 0x04, 1, 1, 2, 0x0A, 0, 0, 0);               /* alt 1 */
    PUT(7, 0x05, 0x81, 0x02, 0x00, 0x02, 0);            /* bulk IN 512 */
    PUT(7, 0x05, 0x02, 0x02, 0x00, 0x02, 0);            /* bulk OUT 512 */
    return cfg_end();
}

static void test_find_ecm(void)
{
    ethp_func_t f;
    size_t n = ecm_cfg(true);
    CHECK(ethp_find_function(g_cfg, n, &f));
    CHECK(f.proto == ETHP_ECM && f.config_value == 2);
    CHECK(f.ctrl_if == 0 && f.data_if == 1 && f.data_alt == 1);
    CHECK(f.in_ep == 0x81 && f.out_ep == 0x02 && f.in_mps == 512 && f.out_mps == 512);
    CHECK(f.notify_ep == 0x83 && f.notify_mps == 16);
    CHECK(f.mac_str == 3 && f.max_segment == 1514);

    n = ecm_cfg(false);                     /* no union: the data interface is the next one */
    CHECK(ethp_find_function(g_cfg, n, &f) && f.data_if == 1 && f.in_ep == 0x81);

    /* truncated anywhere: never a crash, never a half-filled success */
    n = ecm_cfg(true);
    for (size_t cut = 0; cut < n; cut++) {
        bool ok = ethp_find_function(g_cfg, cut, &f);
        CHECK(!ok || (f.in_ep && f.out_ep));
    }
    /* wTotalLength shorter than the buffer limits the walk */
    g_cfg[2] = 40;
    g_cfg[3] = 0;
    CHECK(!ethp_find_function(g_cfg, n, &f));
}

static void test_find_ncm_after_other(void)
{
    ethp_func_t f;
    cfg_begin(1);
    PUT(9, 0x04, 0, 0, 2, 0x08, 0x06, 0x50, 0);         /* a mass-storage interface first */
    PUT(7, 0x05, 0x85, 0x02, 0x00, 0x02, 0);
    PUT(7, 0x05, 0x06, 0x02, 0x00, 0x02, 0);
    PUT(9, 0x04, 1, 0, 1, 0x02, 0x0D, 0x00, 0);         /* comm interface 1, NCM */
    PUT(5, 0x24, 0x00, 0x10, 0x01);
    PUT(5, 0x24, 0x06, 1, 2);
    PUT(13, 0x24, 0x0F, 4, 0, 0, 0, 0, 0xEA, 0x05, 0, 0, 0);
    PUT(6, 0x24, 0x1A, 0x00, 0x01, 0x21);               /* NCM functional, caps 0x21 */
    PUT(7, 0x05, 0x87, 0x03, 8, 0, 9);
    PUT(9, 0x04, 2, 0, 0, 0x0A, 0, 0x01, 0);
    PUT(9, 0x04, 2, 1, 2, 0x0A, 0, 0x01, 0);
    PUT(7, 0x05, 0x02, 0x02, 0x00, 0x02, 0);            /* OUT first this time */
    PUT(7, 0x05, 0x81, 0x02, 0x00, 0x02, 0);
    size_t n = cfg_end();
    CHECK(ethp_find_function(g_cfg, n, &f));
    CHECK(f.proto == ETHP_NCM && f.ctrl_if == 1 && f.data_if == 2 && f.data_alt == 1);
    CHECK(f.in_ep == 0x81 && f.out_ep == 0x02 && f.notify_ep == 0x87 && f.ncm_caps == 0x21 && f.mac_str == 4);
}

static void test_find_none(void)
{
    ethp_func_t f;
    cfg_begin(1);                                       /* vendor-specific, as in vendor mode */
    PUT(9, 0x04, 0, 0, 3, 0xFF, 0xFF, 0x00, 0);
    PUT(7, 0x05, 0x81, 0x02, 0x00, 0x02, 0);
    PUT(7, 0x05, 0x02, 0x02, 0x00, 0x02, 0);
    PUT(7, 0x05, 0x83, 0x03, 2, 0, 8);
    size_t n = cfg_end();
    CHECK(!ethp_find_function(g_cfg, n, &f) && f.proto == 0);

    cfg_begin(2);                                       /* ECM whose data interface lacks OUT */
    PUT(9, 0x04, 0, 0, 0, 0x02, 0x06, 0x00, 0);
    PUT(5, 0x24, 0x06, 0, 1);
    PUT(9, 0x04, 1, 1, 1, 0x0A, 0, 0, 0);
    PUT(7, 0x05, 0x81, 0x02, 0x00, 0x02, 0);
    n = cfg_end();
    CHECK(!ethp_find_function(g_cfg, n, &f));

    uint8_t zero[16] = {9, 0x02, 16, 0, 1, 1, 0, 0, 0, 0};     /* a zero bLength stops the walk */
    CHECK(!ethp_find_function(zero, sizeof(zero), &f));
}

static void str_desc(uint8_t *out, const char *s)
{
    size_t n = strlen(s);
    out[0] = (uint8_t)(2 + 2 * n);
    out[1] = 0x03;
    for (size_t i = 0; i < n; i++) {
        out[2 + 2 * i] = (uint8_t)s[i];
        out[3 + 2 * i] = 0;
    }
}

static void test_mac(void)
{
    uint8_t d[64], mac[6];
    str_desc(d, "0050B6123456");
    CHECK(ethp_parse_mac(d, d[0], mac));
    CHECK(mac[0] == 0x00 && mac[1] == 0x50 && mac[2] == 0xB6 && mac[3] == 0x12 && mac[4] == 0x34 && mac[5] == 0x56);
    str_desc(d, "a0cec8abcdef");
    CHECK(ethp_parse_mac(d, d[0], mac) && mac[0] == 0xA0 && mac[5] == 0xEF);
    str_desc(d, "0050B612345G");
    CHECK(!ethp_parse_mac(d, d[0], mac));
    str_desc(d, "000000000000");
    CHECK(!ethp_parse_mac(d, d[0], mac));
    str_desc(d, "0150B6123456");                        /* multicast bit */
    CHECK(!ethp_parse_mac(d, d[0], mac));
    str_desc(d, "0050B612");
    CHECK(!ethp_parse_mac(d, d[0], mac));
}

static void test_ntb_params(void)
{
    const uint8_t p[28] = {28, 0, 0x01, 0, 0x00, 0x40, 0, 0, 4, 0, 0, 0, 4, 0, 0, 0,
                           0x00, 0x40, 0, 0, 4, 0, 2, 0, 8, 0, 0, 0};
    ethp_ntb_params_t prm;
    CHECK(ethp_parse_ntb_params(p, sizeof(p), &prm));
    CHECK(prm.in_max == 16384 && prm.out_max == 16384 && prm.out_divisor == 4 && prm.out_remainder == 2);
    CHECK(prm.out_align == 8 && prm.in_align == 4);
    uint8_t q[28];
    memcpy(q, p, 28);
    q[2] = 0x02;                                        /* NTB32 only */
    CHECK(!ethp_parse_ntb_params(q, 28, &prm));
    CHECK(!ethp_parse_ntb_params(p, 27, &prm));
}

struct got { int n; size_t len[8]; const uint8_t *p[8]; };
static void on_dgram(const uint8_t *f, size_t len, void *ctx)
{
    struct got *g = ctx;
    if (g->n < 8) {
        g->p[g->n] = f;
        g->len[g->n] = len;
    }
    g->n++;
}

static void test_ncm_roundtrip(void)
{
    uint8_t frame[1514], ntb[2048];
    for (size_t i = 0; i < sizeof(frame); i++) {
        frame[i] = (uint8_t)(i * 7 + 3);
    }
    const uint16_t divs[] = {0, 1, 4, 4, 8, 32}, rems[] = {0, 0, 0, 2, 6, 14}, aligns[] = {0, 4, 4, 8, 16, 3};
    for (int k = 0; k < 6; k++) {
        ethp_ntb_params_t prm = {.formats = 1, .out_max = 4096, .out_divisor = divs[k], .out_remainder = rems[k],
                                 .out_align = aligns[k]};
        for (size_t len = 14; len <= sizeof(frame); len += 250) {
            size_t n = ethp_ncm_build(ntb, sizeof(ntb), frame, len, (uint16_t)k, &prm);
            CHECK(n >= len + 28);
            struct got g = {0};
            CHECK(ethp_ncm_parse(ntb, n, on_dgram, &g) == 1);
            CHECK(g.n == 1 && g.len[0] == len && !memcmp(g.p[0], frame, len));
            size_t off = (size_t)(g.p[0] - ntb);
            if (divs[k] > 1) {
                CHECK(off % divs[k] == rems[k]);
            }
            uint16_t ndp = (uint16_t)(ntb[10] | ntb[11] << 8);
            CHECK(ndp % 4 == 0);
        }
    }
    ethp_ntb_params_t prm = {.formats = 1, .out_max = 1000};
    CHECK(ethp_ncm_build(ntb, sizeof(ntb), frame, 1000, 0, &prm) == 0);      /* over dwNtbOutMaxSize */
    prm.out_max = 0;
    CHECK(ethp_ncm_build(ntb, 100, frame, 100, 0, &prm) == 0);              /* over the buffer */
    CHECK(ethp_ncm_build(ntb, sizeof(ntb), frame, 0, 0, &prm) == 0);
}

static void le16w(uint8_t *p, unsigned v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }

static void test_ncm_parse_device_blocks(void)
{
    /* Two datagrams in one NDP, the NDP at the end (as some devices send) */
    uint8_t b[400];
    memset(b, 0, sizeof(b));
    memcpy(b, "NCMH", 4);
    le16w(b + 4, 12);
    le16w(b + 6, 1);
    le16w(b + 8, 300);              /* wBlockLength */
    le16w(b + 10, 240);             /* wNdpIndex */
    memset(b + 20, 0xAA, 60);       /* datagram 1 at 20, 60 bytes */
    memset(b + 100, 0xBB, 120);     /* datagram 2 at 100, 120 bytes */
    memcpy(b + 240, "NCM0", 4);
    le16w(b + 244, 8 + 3 * 4);
    le16w(b + 246, 0);
    le16w(b + 248, 20);
    le16w(b + 250, 60);
    le16w(b + 252, 100);
    le16w(b + 254, 120);
    /* 256..259: terminator */
    struct got g = {0};
    CHECK(ethp_ncm_parse(b, 300, on_dgram, &g) == 2);
    CHECK(g.len[0] == 60 && g.p[0][0] == 0xAA && g.len[1] == 120 && g.p[1][0] == 0xBB);

    /* a pointer past the block is skipped, the others still arrive */
    le16w(b + 252, 290);
    g.n = 0;
    CHECK(ethp_ncm_parse(b, 300, on_dgram, &g) == 1 && g.len[0] == 60);
    le16w(b + 252, 100);

    /* wBlockLength beyond what arrived, bad signatures, bad NDP index: nothing delivered */
    g.n = 0;
    CHECK(ethp_ncm_parse(b, 299, on_dgram, &g) == -1 && g.n == 0);
    b[3] = 'X';
    CHECK(ethp_ncm_parse(b, 300, on_dgram, &g) == -1);
    b[3] = 'H';
    le16w(b + 10, 242);             /* unaligned */
    CHECK(ethp_ncm_parse(b, 300, on_dgram, &g) == -1);
    le16w(b + 10, 296);             /* NDP header would run past the block */
    CHECK(ethp_ncm_parse(b, 300, on_dgram, &g) == -1);
    le16w(b + 10, 240);
    b[243] = '1';                   /* NCM1 (with CRC): not used by us */
    CHECK(ethp_ncm_parse(b, 300, on_dgram, &g) == -1 && g.n == 0);
    b[243] = '0';

    /* a chained NDP pointing back at itself stops after a bounded number of hops */
    le16w(b + 246, 240);
    g.n = 0;
    int n = ethp_ncm_parse(b, 300, on_dgram, &g);
    CHECK(n == 16 && g.n == 16);
}

static uint32_t rng = 12345;
static uint32_t rnd(void) { rng = rng * 1103515245u + 12345u; return rng >> 8; }

static void test_fuzz(void)
{
    uint8_t buf[600];
    ethp_func_t f;
    struct got g;
    for (int it = 0; it < 30000; it++) {
        size_t n = rnd() % sizeof(buf);
        for (size_t i = 0; i < n; i++) {
            buf[i] = (uint8_t)rnd();
        }
        if (it & 1) {               /* make headers plausible half the time */
            if (n >= 12) {
                memcpy(buf, "NCMH", 4);
                buf[4] = 12;
                buf[5] = 0;
                le16w(buf + 8, (unsigned)(rnd() % (n + 1)));
                le16w(buf + 10, (unsigned)(rnd() % (n + 1)) & ~3u);
            }
            if (n >= 9) {
                buf[1] = 0x02;
            }
        }
        g.n = 0;
        ethp_ncm_parse(buf, n, on_dgram, &g);
        if (ethp_find_function(buf, n, &f)) {
            CHECK(f.in_ep & 0x80 && !(f.out_ep & 0x80));
        }
    }
}

int main(void)
{
    test_find_ecm();
    test_find_ncm_after_other();
    test_find_none();
    test_mac();
    test_ntb_params();
    test_ncm_roundtrip();
    test_ncm_parse_device_blocks();
    test_fuzz();
    return DONE();
}
