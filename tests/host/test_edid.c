#include <stdio.h>
#include <string.h>
#include "t.h"
#include "tc358743_edid.h"

static int sum(const uint8_t *b)
{
    int s = 0;
    for (int i = 0; i < 128; i++) {
        s += b[i];
    }
    return s & 0xFF;
}

int main(int argc, char **argv)
{
    uint8_t e[256];
    CHECK(tc358743_build_edid(e, "Sentinel KVM") == 256);
    static const uint8_t header[8] = {0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00};
    CHECK(!memcmp(e, header, 8));
    CHECK(sum(e) == 0);
    CHECK(sum(e + 128) == 0);
    CHECK(e[126] == 1 && e[128] == 0x02);
    /* the preferred mode decodes back to 1920x1080 */
    int ha = e[56] | (e[58] >> 4) << 8, va = e[59] | (e[61] >> 4) << 8;
    CHECK(ha == 1920 && va == 1080);
    CHECK((e[54] | e[55] << 8) == 14850);
    CHECK(!memcmp(e + 95, "Sentinel KVM\n", 13));
    /* a long name is cut to 12 characters */
    tc358743_build_edid(e, "A very long display name");
    CHECK(e[95 + 12] == 0x0A && sum(e) == 0);
    if (argc > 1) {
        tc358743_build_edid(e, "Sentinel KVM");
        FILE *f = fopen(argv[1], "wb");
        CHECK(f && fwrite(e, 1, 256, f) == 256);
        if (f) {
            fclose(f);
        }
    }
    return DONE();
}
