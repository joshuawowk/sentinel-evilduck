/* h264_sps: the no-reorder rewrite of an SPS and of a whole access unit.
 *   test_h264_sps IN.h264 OUT.h264
 * rewrites IN (a key frame from the KVM's encoder) into OUT, which CTest then hands to
 * ffmpeg: its own SPS parser must read max_num_reorder_frames = 0, and the picture must
 * decode exactly as before. */
#include <stdlib.h>
#include <string.h>

#include "h264_sps.h"
#include "t.h"

static size_t unhex(const char *h, uint8_t *out)
{
    size_t n = 0;
    for (; h[0] && h[1]; h += 2) {
        unsigned v;
        sscanf(h, "%2x", &v);
        out[n++] = (uint8_t)v;
    }
    return n;
}

/* Rewrite, then rewrite the result again: the second pass must find the restriction and
 * leave it (0), which also proves our own parser reads what we wrote to its end. */
static int round_trip(const char *hex)
{
    uint8_t in[128], out[160], again[160];
    size_t n = unhex(hex, in);
    int k = h264_sps_no_reorder(in, n, out, sizeof(out));
    if (k <= 0) {
        return k;
    }
    CHECK(out[0] == in[0]);
    CHECK(h264_sps_no_reorder(out, (size_t)k, again, sizeof(again)) == 0);
    return k;
}

int main(int argc, char **argv)
{
    /* What the P4's encoder sends: Constrained Baseline, VUI with timing, no restriction. */
    CHECK(round_trip("6742c01f95a014016c84000003000400000300f210") > 0);
    /* The same without any VUI: one gets added. */
    CHECK(round_trip("6742c01f95a014016c40") > 0);
    /* x264 (high and high 4:4:4) already writes a restriction: nothing to do, which also
     * walks the high-profile fields. */
    CHECK(round_trip("6764000cacd94141fb0110000003001000000300a0f1429960") == 0);
    CHECK(round_trip("67f4000c919b28283f6022000003000200000300141e28532c") == 0);
    /* Not an SPS, too short, truncated in the middle. */
    uint8_t pps[] = {0x68, 0xce, 0x38, 0x80}, out[160];
    CHECK(h264_sps_no_reorder(pps, sizeof(pps), out, sizeof(out)) == -1);
    CHECK(h264_sps_no_reorder(pps, 2, out, sizeof(out)) == -1);
    uint8_t cut[16];
    size_t n = unhex("6742c01f95a014016c8400", cut);
    CHECK(h264_sps_no_reorder(cut, n, out, sizeof(out)) == -1);
    /* No room: refused, not overrun. */
    uint8_t dev[64];
    n = unhex("6742c01f95a014016c84000003000400000300f210", dev);
    CHECK(h264_sps_no_reorder(dev, n, out, 8) == -1);

    /* An access unit with no SPS is left alone. */
    uint8_t p_au[] = {0, 0, 0, 1, 0x41, 0x9a, 0x00, 0x10};
    CHECK(h264_au_no_reorder(p_au, sizeof(p_au), out, sizeof(out)) == 0);

    if (argc == 3) {
        FILE *f = fopen(argv[1], "rb");
        CHECK(f != NULL);
        if (f) {
            static uint8_t au[256 * 1024], o[256 * 1024 + 32];
            size_t len = fread(au, 1, sizeof(au), f);
            fclose(f);
            size_t m = h264_au_no_reorder(au, len, o, sizeof(o));
            CHECK(m > len && m < len + 32);
            /* Only the SPS changed: the slice data that follows is byte for byte the same. */
            CHECK(m > 0 && memcmp(o + m - (len - 40), au + 40, len - 40) == 0);
            FILE *g = fopen(argv[2], "wb");
            CHECK(g != NULL);
            if (g) {
                fwrite(o, 1, m, g);
                fclose(g);
            }
        }
    }
    return DONE();
}
