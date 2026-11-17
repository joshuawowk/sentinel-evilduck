/* The test card drawing (apps/kvm/main/testcard_draw.c): the layout, the colours, and a PPM
 * of every card and of the whole font in the output directory to look at. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "testcard_draw.h"
#include "t.h"

static uint32_t px(const tc_canvas_t *c, int x, int y)
{
    const uint8_t *p = c->px + (size_t)y * c->stride + (size_t)x * tc_bytes_per_px(c->fmt);
    if (c->fmt == TC_RGB565) {
        uint32_t v = (uint32_t)p[0] | ((uint32_t)p[1] << 8);
        uint32_t r = v >> 11, g = (v >> 5) & 63, b = v & 31;
        return ((r << 3 | r >> 2) << 16) | ((g << 2 | g >> 4) << 8) | (b << 3 | b >> 2);
    }
    return ((uint32_t)p[2] << 16) | ((uint32_t)p[1] << 8) | p[0];
}

static void write_ppm(const tc_canvas_t *c, const char *dir, const char *name)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/%s.ppm", dir, name);
    FILE *f = fopen(path, "wb");
    if (!f) {
        t_run++;
        t_fail++;
        printf("FAIL cannot write %s\n", path);
        return;
    }
    fprintf(f, "P6\n%d %d\n255\n", c->w, c->h);
    for (int y = 0; y < c->h; y++) {
        for (int x = 0; x < c->w; x++) {
            uint32_t v = px(c, x, y);
            uint8_t rgb[3] = {(uint8_t)(v >> 16), (uint8_t)(v >> 8), (uint8_t)v};
            fwrite(rgb, 1, 3, f);
        }
    }
    fclose(f);
}

/* How many pixels in the box differ from `bg`. */
static int ink(const tc_canvas_t *c, int x0, int y0, int x1, int y1, uint32_t bg)
{
    int n = 0;
    for (int y = y0; y < y1; y++) {
        for (int x = x0; x < x1; x++) {
            n += px(c, x, y) != bg;
        }
    }
    return n;
}

static void card(const char *dir, const char *name, int w, int h, tc_fmt_t fmt, const tc_card_t *cd)
{
    tc_canvas_t c = {.w = w, .h = h, .fmt = fmt, .stride = w * tc_bytes_per_px(fmt)};
    c.px = calloc((size_t)c.stride, (size_t)h);
    CHECK(c.px != NULL);
    tc_render(&c, cd);

    /* RGB565 keeps 5/6 bits, so the colours are compared after the same rounding. */
    uint32_t white = 0xFFFFFF, black = 0, bg = cd->bg;
    if (fmt == TC_RGB565) {
        tc_canvas_t t = c;
        uint8_t one[2];
        t.px = one;
        t.w = t.h = 1;
        t.stride = 2;
        tc_fill_rect(&t, 0, 0, 1, 1, cd->bg);
        bg = px(&t, 0, 0);
    }
    int by = h * 5 / 6 + (h - h * 5 / 6) / 2;
    static const uint32_t bar[8] = {0xFFFFFF, 0xFFFF00, 0x00FFFF, 0x00FF00, 0xFF00FF, 0xFF0000, 0x0000FF, 0x000000};
    for (int i = 0; i < 8; i++) {
        CHECK(px(&c, i * w / 8 + w / 16, by) == bar[i]);
    }
    CHECK(px(&c, w - 1, h - 1) == black);
    CHECK(px(&c, 0, h * 5 / 6 - 1) != bg);     /* the grid ends where the bars start */
    CHECK(px(&c, 1, h * 5 / 6 - 1 + 1) == white);
    /* off the grid lines, away from the circle and the text: the background */
    int cell = w / 16;
    CHECK(px(&c, w - cell / 2, cell / 2) == bg);
    CHECK(px(&c, 10, h * 5 / 6 - cell) == bg);
    /* a vertical grid line and a horizontal one */
    CHECK(px(&c, cell, cell / 2) != bg);
    CHECK(px(&c, cell / 2, cell) != bg);
    /* the circle's rim at the top, centre column */
    int ccx = w * cd->circle_x / 1000, ccy = h * 4 / 9, r = h * 5 / 18;
    CHECK(px(&c, ccx, ccy - r + 1) == white);
    CHECK(px(&c, ccx + r - 1, ccy) == white);
    /* title and subtitle drew something, and within the grid area */
    CHECK(ink(&c, w / 4, h / 3, 3 * w / 4, h / 2, bg) > 1000);
    CHECK(ink(&c, w / 4, h * 5 / 9, 3 * w / 4, h * 2 / 3, bg) > 300);
    write_ppm(&c, dir, name);
    free(c.px);
}

static void clipping(void)
{
    /* Drawing off the canvas must not touch memory outside it (ASan checks that). */
    tc_canvas_t c = {.w = 40, .h = 30, .fmt = TC_RGB888, .stride = 120};
    c.px = calloc(120, 30);
    tc_fill_rect(&c, -10, -10, 100, 100, 0x123456);
    CHECK(px(&c, 0, 0) == 0x123456 && px(&c, 39, 29) == 0x123456);
    tc_fill_rect(&c, 50, 50, 5, 5, 1);
    tc_fill_rect(&c, 10, 10, 0, 5, 1);
    tc_circle(&c, 0, 0, 25, 4, 0xFFFFFF);
    tc_circle(&c, 39, 29, 50, 4, 0xFFFFFF);
    tc_text(&c, -20, -3, 3, 0xFFFFFF, "Clip: 1.x -");
    tc_text(&c, 30, 20, 4, 0xFFFFFF, "Ab?");   /* '?' is not in the font */
    free(c.px);
    CHECK(tc_text_width("", 3) == 0);
    CHECK(tc_text_width("ab", 3) == (2 * 6 - 1) * 3);
}

/* Every character the cards use, large, to see that the font reads right. */
static void font_sheet(const char *dir)
{
    const char *lines[] = {"ABCDEFGHIJKLM", "NOPQRSTUVWXYZ", "abcdefghijklm", "nopqrstuvwxyz",
                           "0123456789 - : . x", "TEST 1 HD 2 4:2:0 1920x1080"};
    tc_canvas_t c = {.w = 1200, .h = 6 * 100, .fmt = TC_RGB888, .stride = 1200 * 3};
    c.px = calloc((size_t)c.stride, (size_t)c.h);
    tc_fill_rect(&c, 0, 0, c.w, c.h, 0x202080);
    for (int i = 0; i < 6; i++) {
        tc_text(&c, 20, 10 + i * 100, 9, 0xFFFFFF, lines[i]);
    }
    CHECK(ink(&c, 0, 0, c.w, c.h, 0x202080) > 5000);
    write_ppm(&c, dir, "font");
    free(c.px);
}

int main(int argc, char **argv)
{
    const char *dir = argc > 1 ? argv[1] : ".";
    static const tc_card_t sd[3] = {
        {"TEST 1", "Sentinel KVM - no capture device", 0x2140A0, 266},
        {"TEST 2", "Sentinel KVM - no capture device", 0x16774A, 500},
        {"TEST 3", "Sentinel KVM - no capture device", 0x9B302A, 734},
    };
    static const tc_card_t hd[2] = {
        {"HD 1", "Sentinel KVM - 1920x1080 4:2:0 test card", 0x213FA0, 271},
        {"HD 2", "Sentinel KVM - 1920x1080 4:2:2 test card", 0x78286E, 729},
    };
    card(dir, "test1", 1280, 720, TC_RGB888, &sd[0]);
    card(dir, "test2", 1280, 720, TC_RGB888, &sd[1]);
    card(dir, "test3", 1280, 720, TC_RGB888, &sd[2]);
    card(dir, "hd1", 1920, 1080, TC_RGB565, &hd[0]);
    card(dir, "hd2", 1920, 1080, TC_RGB565, &hd[1]);
    card(dir, "test1_565", 1280, 720, TC_RGB565, &sd[0]);
    clipping();
    font_sheet(dir);
    return DONE();
}
