/* The local view's zoom geometry, swept over picture sizes, zoom steps and pan extremes. */
#include <math.h>
#include <stdlib.h>
#include "kvm_view.h"
#include "t.h"

static const int SIZES[][2] = {{1920, 1080}, {1280, 720}, {1024, 768}, {800, 600}, {640, 480}, {1366, 768},
                               {2560, 1440}, {3840, 2160}, {1920, 1200}, {1600, 900}, {1280, 1024},
                               {720, 480}, {320, 240}, {1360, 768}, {1440, 900}, {1920, 1088}, {1279, 719}};
#define NSIZES ((int)(sizeof(SIZES) / sizeof(SIZES[0])))

static void test_fit(void)
{
    kv_geom_t g;
    kv_view_t v;
    float cx, cy;
    for (int i = 0; i < NSIZES; i++) {
        for (int rot = 1; rot <= 3; rot += 2) {
            kv_init(&g, SIZES[i][0], SIZES[i][1], 1280, 720, rot);
            cx = SIZES[i][0] / 2.0f;
            cy = SIZES[i][1] / 2.0f;
            kv_calc(&g, 1.0f, &cx, &cy, &v);
            CHECK(v.k == g.k_base && v.sx == 0 && v.sy == 0 && v.cw == SIZES[i][0] && v.ch == SIZES[i][1]);
            CHECK(v.ow <= 1280 && v.oh <= 720 && v.ox >= 0 && v.oy >= 0 && !kv_zoomed(&g, &v));
        }
    }
    /* what the view always showed: 1920x1080 at 10/16 = 1200x675, centred; 1280x720 fills */
    kv_init(&g, 1920, 1080, 1280, 720, 1);
    cx = 960;
    cy = 540;
    kv_calc(&g, 1.0f, &cx, &cy, &v);
    CHECK(v.k == 10 && v.ow == 1200 && v.oh == 675 && v.ox == 40 && v.oy == 22);
    /* the shapes it ships with are not refused by the check zoom applies */
    CHECK(kv_shape_ok(1920, 1080, 1200, 675, 1) && kv_shape_ok(1920, 1080, 1200, 675, 3));
    CHECK(kv_shape_ok(1280, 720, 1280, 720, 1) && kv_shape_ok(1280, 720, 1280, 720, 3));
    CHECK(!kv_shape_ok(1184, 6, 1184, 6, 1));       /* the strip that hung the PPA */
}

static void test_sweep(void)
{
    int worst_cut = 0, refused = 0, views = 0;
    for (int i = 0; i < NSIZES; i++) {
        for (int rot = 1; rot <= 3; rot += 2) {
            kv_geom_t g;
            kv_init(&g, SIZES[i][0], SIZES[i][1], 1280, 720, rot);
            int prev_k = 0;
            for (float z = 1.0f; z <= 8.0f; z += 0.05f) {
                for (int c = 0; c < 4; c++) {
                    /* centre far outside every side, and in the middle */
                    float cx = c == 0 ? -1e5f : c == 1 ? 1e5f : g.pic_w / 2.0f;
                    float cy = c == 2 ? -1e5f : c == 3 ? 1e5f : g.pic_h / 2.0f;
                    kv_view_t v;
                    kv_calc(&g, z, &cx, &cy, &v);
                    views++;
                    CHECK(v.cw >= 1 && v.ch >= 1 && v.sx >= 0 && v.sy >= 0);
                    CHECK(v.sx + v.cw <= g.pic_w && v.sy + v.ch <= g.pic_h);
                    CHECK(v.ow == v.cw * v.k / 16 && v.oh == v.ch * v.k / 16);
                    CHECK(v.ow >= 1 && v.oh >= 1 && v.ox >= 0 && v.oy >= 0 && v.ox + v.ow <= 1280 && v.oy + v.oh <= 720);
                    CHECK(v.k >= g.k_base && v.k <= 4095);
                    CHECK(cx >= v.cw / 2.0f - 0.01f && cx <= g.pic_w - v.cw / 2.0f + 0.01f);
                    CHECK(cy >= v.ch / 2.0f - 0.01f && cy <= g.pic_h - v.ch / 2.0f + 0.01f);
                    if (kv_zoomed(&g, &v)) {
                        CHECK(kv_shape_ok(v.cw, v.ch, v.ow, v.oh, rot));
                        /* a view this size would have been this big uncut */
                        int want = 1280 * 16 / v.k < g.pic_w ? 1280 * 16 / v.k : g.pic_w;
                        if (want - v.cw > worst_cut) {
                            worst_cut = want - v.cw;
                        }
                        want = 720 * 16 / v.k < g.pic_h ? 720 * 16 / v.k : g.pic_h;
                        if (want - v.ch > worst_cut) {
                            worst_cut = want - v.ch;
                        }
                    } else if (z > 1.5f) {
                        refused++;                  /* asked for 1.5x and got the whole picture */
                    }
                    if (c == 2) {
                        CHECK(v.k >= prev_k);       /* more zoom never means a smaller step */
                        prev_k = v.k;
                    }
                }
            }
        }
    }
    printf("%d views, the most a crop was cut for the PPA: %d px, refused above 1.5x: %d\n", views, worst_cut, refused);
    CHECK(refused == 0);
}

static void test_map(void)
{
    kv_geom_t g;
    kv_view_t v;
    uint16_t mx, my;
    kv_init(&g, 1280, 720, 1280, 720, 1);
    float cx = 640, cy = 360;
    kv_calc(&g, 1.0f, &cx, &cy, &v);
    kv_hid_at(&g, &v, 0, 0, &mx, &my);
    CHECK(mx == 0 && my == 0);
    kv_hid_at(&g, &v, 1279, 719, &mx, &my);
    CHECK(mx == 32767 && my == 32767);
    kv_hid_at(&g, &v, 5000, -50, &mx, &my);         /* outside the picture: its nearest edge */
    CHECK(mx == 32767 && my == 0);
    /* 1080p: the drawn rectangle's corners are the picture's corners */
    kv_init(&g, 1920, 1080, 1280, 720, 3);
    cx = 960;
    cy = 540;
    kv_calc(&g, 1.0f, &cx, &cy, &v);
    kv_hid_at(&g, &v, (float)v.ox, (float)v.oy, &mx, &my);
    CHECK(mx == 0 && my == 0);
    kv_hid_at(&g, &v, (float)(v.ox + v.ow - 1), (float)(v.oy + v.oh - 1), &mx, &my);
    CHECK(mx == 32767 && my == 32767);

    /* 2x on 1280x720, centred: the panel's centre is the picture's, its left edge a quarter in */
    kv_init(&g, 1280, 720, 1280, 720, 1);
    cx = 640;
    cy = 360;
    kv_calc(&g, 2.0f, &cx, &cy, &v);
    CHECK(kv_zoomed(&g, &v) && v.k == 32 && fabsf(kv_ratio(&g, &v) - 2.0f) < 1e-4f);
    kv_hid_at(&g, &v, 0, 0, &mx, &my);
    CHECK(abs((int)mx - 320 * 32767 / 1279) < 40 && abs((int)my - 180 * 32767 / 719) < 40);
    /* panning right by 100 panel px moves the view 50 px to the left in the picture; it stops at the edge */
    float px = cx;
    kv_pan(&v, 100, 0, &cx, &cy);
    CHECK(fabsf((px - cx) - 50.0f) < 1e-3f);
    kv_calc(&g, 2.0f, &cx, &cy, &v);
    CHECK(v.sx == 270);
    kv_pan(&v, 1e6f, 1e6f, &cx, &cy);
    kv_calc(&g, 2.0f, &cx, &cy, &v);
    CHECK(v.sx == 0 && v.sy == 0);
    kv_pan(&v, -10, 0, &cx, &cy);                   /* no pile-up: ten panel px move it at once */
    kv_calc(&g, 2.0f, &cx, &cy, &v);
    CHECK(v.sx == 5);
}

static void test_anchor(void)
{
    /* the picture point under the fingers stays under them while the zoom changes */
    kv_geom_t g;
    kv_view_t a, b;
    kv_init(&g, 1920, 1080, 1280, 720, 1);
    float cx = 960, cy = 540;
    kv_calc(&g, 1.0f, &cx, &cy, &a);
    float x = 900, y = 400, sx0, sy0, sx1, sy1;
    kv_src_at(&a, x, y, &sx0, &sy0);
    float zoom = 3.0f;
    kv_anchor(&g, &a, zoom, x, y, x, y, &cx, &cy);
    kv_calc(&g, zoom, &cx, &cy, &b);
    kv_src_at(&b, x, y, &sx1, &sy1);
    CHECK(kv_zoomed(&g, &b) && fabsf(sx1 - sx0) < 2.0f && fabsf(sy1 - sy0) < 2.0f);
    /* a view's own zoom asks for its step again */
    float z2 = kv_zoom_of(&g, &b), c2x = cx, c2y = cy;
    kv_view_t again;
    kv_calc(&g, z2, &c2x, &c2y, &again);
    CHECK(again.k == b.k);
    /* and when the fingers move while they spread */
    float x2 = 800, y2 = 300;
    kv_anchor(&g, &b, 4.0f, x2, y2, x, y, &cx, &cy);
    kv_calc(&g, 4.0f, &cx, &cy, &a);
    kv_src_at(&a, x2, y2, &sx1, &sy1);
    CHECK(fabsf(sx1 - sx0) < 2.0f && fabsf(sy1 - sy0) < 2.0f);
}

int main(void)
{
    test_fit();
    test_sweep();
    test_map();
    test_anchor();
    return DONE();
}
