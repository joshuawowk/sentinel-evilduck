/* The local view's touch recognizer: taps, holds, drags, scrolling, pinching, the trackpad. */
#include <math.h>
#include <string.h>
#include "touch_gesture.h"
#include "t.h"

static tg_t g;
static tg_action_t acts[1024];
static int nacts;

static void start(bool trackpad, float zoom)
{
    tg_init(&g);
    g.trackpad = trackpad;
    tg_set_zoom(&g, zoom);
    nacts = 0;
}

/* One poll at time t with n points (0, 1, 2 or 3 given). */
static void poll(uint32_t t, int n, int x0, int y0, int x1, int y1)
{
    tg_pt_t p[3] = {{x0, y0}, {x1, y1}, {x1 + 90, y1 + 90}};
    nacts += tg_update(&g, t, p, n, acts + nacts, (int)(sizeof(acts) / sizeof(acts[0])) - nacts);
}

static int count(tg_type_t type)
{
    int c = 0;
    for (int i = 0; i < nacts; i++) {
        c += acts[i].type == type;
    }
    return c;
}

/* How many times the buttons went from none to `mask` (a press of exactly that button). */
static int presses(uint8_t mask)
{
    int c = 0;
    uint8_t prev = 0;
    for (int i = 0; i < nacts; i++) {
        if (acts[i].type == TG_BUTTONS) {
            c += prev == 0 && acts[i].buttons == mask;
            prev = acts[i].buttons;
        }
    }
    return c;
}

static int sum_x(tg_type_t type)
{
    int s = 0;
    for (int i = 0; i < nacts; i++) {
        s += acts[i].type == type ? acts[i].x : 0;
    }
    return s;
}

static int sum_y(tg_type_t type)
{
    int s = 0;
    for (int i = 0; i < nacts; i++) {
        s += acts[i].type == type ? acts[i].y : 0;
    }
    return s;
}

static tg_action_t last_of(tg_type_t type)
{
    tg_action_t r = {.type = (tg_type_t)-1};
    for (int i = 0; i < nacts; i++) {
        if (acts[i].type == type) {
            r = acts[i];
        }
    }
    return r;
}

static bool buttons_up(void)
{
    return g.buttons == 0;
}

/* Finger(s) hold still from t0 to t1 every 30 ms. */
static void rest1(uint32_t t0, uint32_t t1, int x, int y)
{
    for (uint32_t t = t0; t <= t1; t += 30) {
        poll(t, 1, x, y, 0, 0);
    }
}

static void lift(uint32_t t)
{
    poll(t, 0, 0, 0, 0, 0);
    poll(t + 30, 0, 0, 0, 0, 0);
    poll(t + 70, 0, 0, 0, 0, 0);
}

static void test_tap_direct(void)
{
    start(false, 1);
    rest1(0, 120, 300, 200);
    CHECK(nacts == 1 && acts[0].type == TG_PTR && acts[0].x == 300 && acts[0].y == 200);
    poll(150, 0, 0, 0, 0, 0);               /* 30 ms without contact: still a flicker */
    CHECK(nacts == 1);
    lift(180);
    CHECK(count(TG_BUTTONS) == 2 && presses(1) == 1 && buttons_up());
    CHECK(acts[1].buttons == 1 && acts[2].buttons == 0);
    /* a 20 ms tap: one contact, then nothing */
    start(false, 1);
    poll(0, 1, 50, 60, 0, 0);
    lift(30);
    CHECK(presses(1) == 1);
    /* a small wobble is still a tap, at the landing point */
    start(false, 1);
    rest1(0, 90, 100, 100);
    poll(120, 1, 108, 105, 0, 0);
    lift(150);
    CHECK(presses(1) == 1 && count(TG_PTR) == 1);
    /* just short of a hold */
    start(false, 1);
    rest1(0, 480, 10, 10);
    lift(510);
    CHECK(presses(1) == 1 && presses(2) == 0);
}

static void test_hold_direct(void)
{
    start(false, 1);
    rest1(0, 480, 300, 200);
    CHECK(presses(2) == 0);
    rest1(510, 540, 300, 200);
    CHECK(presses(2) == 1 && buttons_up());     /* the right click comes while the finger is down */
    int n = nacts;
    rest1(570, 900, 300, 200);
    lift(930);
    CHECK(nacts == n && presses(1) == 0);       /* lifting does not click again */
    /* a flicker of 40 ms in the middle of a hold does not release it */
    start(false, 1);
    rest1(0, 240, 300, 200);
    poll(270, 0, 0, 0, 0, 0);
    poll(290, 0, 0, 0, 0, 0);                   /* 50 ms since the last contact */
    rest1(300, 540, 300, 200);
    lift(570);
    CHECK(presses(2) == 1 && presses(1) == 0);
    /* a hold that wanders off is a drag, not a right click */
    start(false, 1);
    rest1(0, 300, 300, 200);
    poll(330, 1, 330, 200, 0, 0);
    rest1(360, 900, 330, 200);
    lift(930);
    CHECK(presses(2) == 0 && presses(1) == 1);
}

static void test_drag_direct(void)
{
    start(false, 1);
    poll(0, 1, 100, 100, 0, 0);
    poll(30, 1, 105, 100, 0, 0);
    CHECK(count(TG_BUTTONS) == 0);                  /* under the threshold */
    poll(60, 1, 120, 100, 0, 0);
    CHECK(presses(1) == 1 && g.buttons == 1);
    /* the button goes down at the landing point, then the pointer follows */
    CHECK(acts[1].type == TG_BUTTONS && acts[2].type == TG_PTR && acts[2].x == 120);
    poll(90, 1, 200, 150, 0, 0);
    tg_action_t p = last_of(TG_PTR);
    CHECK(p.x == 200 && p.y == 150);
    lift(120);
    CHECK(buttons_up() && presses(1) == 1 && count(TG_BUTTONS) == 2);
    CHECK(presses(2) == 0);
}

static void test_second_finger(void)
{
    /* late second finger after a drag began: the drag lets go, nothing clicks afterwards */
    start(false, 1);
    poll(0, 1, 100, 100, 0, 0);
    poll(30, 1, 160, 100, 0, 0);
    CHECK(g.buttons == 1);
    poll(300, 2, 160, 100, 400, 100);
    CHECK(buttons_up());
    int n = nacts;
    poll(330, 2, 160, 100, 400, 100);
    lift(360);
    CHECK(presses(1) == 1);                         /* only the drag's own press */
    CHECK(nacts - n < 3 && count(TG_REL) == 0);
    /* a late second finger while the first rested: no click at all */
    start(false, 1);
    rest1(0, 270, 100, 100);
    poll(300, 2, 100, 100, 300, 100);
    poll(330, 2, 100, 100, 300, 100);
    lift(360);
    CHECK(count(TG_BUTTONS) == 0);
    /* both land in the same poll */
    start(false, 1);
    poll(0, 2, 100, 100, 300, 100);
    lift(30);
    CHECK(count(TG_BUTTONS) == 0 && count(TG_PTR) == 0);
    /* the second finger lifts first, the first keeps moving: nothing */
    start(false, 1);
    poll(0, 2, 100, 100, 300, 100);
    poll(30, 2, 100, 100, 300, 100);
    int m = nacts;
    for (int i = 0; i < 20; i++) {
        poll(60 + 30 * i, 1, 100 + 10 * i, 100, 0, 0);
    }
    lift(700);
    CHECK(nacts == m && count(TG_BUTTONS) == 0);
    /* the FIRST finger lifts first: the controller then reports the survivor as point 0 */
    start(false, 1);
    poll(0, 2, 100, 100, 300, 100);
    poll(30, 2, 100, 100, 300, 100);
    m = nacts;
    for (int i = 0; i < 20; i++) {
        poll(60 + 30 * i, 1, 300, 100 + 10 * i, 0, 0);
    }
    lift(700);
    CHECK(nacts == m && count(TG_BUTTONS) == 0);
    /* three fingers: ignored */
    start(false, 1);
    poll(0, 3, 100, 100, 300, 100);
    poll(30, 3, 100, 140, 300, 100);
    lift(60);
    CHECK(nacts == 0);
    /* a one-poll blink of one finger during a scroll goes on as before */
    start(false, 1);
    poll(0, 2, 100, 100, 200, 100);
    for (int i = 1; i <= 10; i++) {
        poll(30 * i, 2, 100, 100 + 10 * i, 200, 100 + 10 * i);
    }
    poll(330, 1, 100, 210, 0, 0);
    for (int i = 12; i <= 20; i++) {
        poll(30 * i, 2, 100, 100 + 10 * i, 200, 100 + 10 * i);
    }
    CHECK(sum_x(TG_WHEEL) == 4);                    /* 180 px / 40: what moved during the blink is lost */
}

static void swipe2(int x, int y, int gap, int dx, int dy, int steps, uint32_t t0, bool swap)
{
    for (int i = 0; i <= steps; i++) {
        int ox = dx * i / steps, oy = dy * i / steps;
        if (swap && (i & 1)) {
            poll(t0 + 20 * i, 2, x + gap + ox, y + oy, x + ox, y + oy);
        } else {
            poll(t0 + 20 * i, 2, x + ox, y + oy, x + gap + ox, y + oy);
        }
    }
}

static void test_scroll(void)
{
    start(false, 1);
    swipe2(400, 300, 100, 0, 100, 10, 0, false);
    CHECK(sum_x(TG_WHEEL) == 2 && sum_y(TG_WHEEL) == 0);        /* 100 px = 2 notches, fingers down = up */
    CHECK(acts[0].type == TG_PTR && acts[0].x == 450 && acts[0].y == 300);  /* under the fingers */
    CHECK(acts[1].type == TG_WHEEL);
    CHECK(count(TG_BUTTONS) == 0 && count(TG_ZOOM) == 0);
    /* the 20 px left over count towards the next notch: up 200 px = 5 more the other way */
    for (int i = 1; i <= 10; i++) {
        poll(300 + 20 * i, 2, 400, 400 - 20 * i, 500, 400 - 20 * i);
    }
    CHECK(sum_x(TG_WHEEL) == 2 - 4);
    lift(600);
    CHECK(count(TG_BUTTONS) == 0);
    /* sideways: fingers left = pan right; 80 px = 2 notches */
    start(false, 1);
    swipe2(400, 300, 100, -80, 0, 8, 0, false);
    CHECK(sum_x(TG_WHEEL) == 0 && sum_y(TG_WHEEL) == 2);
    /* diagonal: both axes */
    start(false, 1);
    swipe2(400, 300, 100, 80, 80, 8, 0, false);
    CHECK(sum_x(TG_WHEEL) == 2 && sum_y(TG_WHEEL) == -2);
    /* 30 px is under one notch */
    start(false, 1);
    swipe2(400, 300, 100, 0, 30, 6, 0, false);
    CHECK(count(TG_WHEEL) == 0);
    /* the controller may swap the two points between polls */
    start(false, 1);
    swipe2(400, 300, 100, 0, 200, 20, 0, true);
    CHECK(sum_x(TG_WHEEL) == 5);
    /* trackpad: the same, without moving the pointer */
    start(true, 1);
    swipe2(400, 300, 100, 0, 120, 12, 0, false);
    CHECK(sum_x(TG_WHEEL) == 3 && count(TG_PTR) == 0 && count(TG_REL) == 0);
    /* a small tremor is no scroll */
    start(false, 1);
    swipe2(400, 300, 100, 5, 5, 3, 0, false);
    lift(100);
    CHECK(nacts == 0);
}

static void test_pinch(void)
{
    start(false, 1);
    /* 100 -> 200 px apart about (350,300) */
    for (int i = 0; i <= 10; i++) {
        poll(20 * i, 2, 300 - 5 * i, 300, 400 + 5 * i, 300);
    }
    tg_action_t z = last_of(TG_ZOOM);
    CHECK(fabsf(z.zoom - 2.0f) < 0.01f && z.x == 350 && z.y == 300 && z.px == 350);
    CHECK(count(TG_WHEEL) == 0 && count(TG_PAN) == 0 && count(TG_BUTTONS) == 0);
    CHECK(fabsf(g.zoom - 2.0f) < 0.01f);
    /* every zoom step continues from the one before it */
    int first = -1;
    for (int i = 0; i < nacts; i++) {
        if (acts[i].type == TG_ZOOM) {
            first = i;
            break;
        }
    }
    CHECK(first >= 0 && acts[first].px == 350 && acts[first].zoom > 1.0f && acts[first].zoom < 1.5f);
    lift(300);
    /* from 3x, doubling the distance is capped at 8 */
    start(false, 3);
    for (int i = 0; i <= 10; i++) {
        poll(20 * i, 2, 300 - 5 * i, 300, 400 + 5 * i, 300);
    }
    CHECK(fabsf(last_of(TG_ZOOM).zoom - 6.0f) < 0.02f);
    for (int i = 0; i <= 10; i++) {
        poll(300 + 20 * i, 2, 250 - 10 * i, 300, 450 + 10 * i, 300);
    }
    CHECK(fabsf(last_of(TG_ZOOM).zoom - 8.0f) < 1e-4f);
    /* pinching in, down to 1 and no lower */
    start(false, 2);
    for (int i = 0; i <= 10; i++) {
        poll(20 * i, 2, 200 + 10 * i, 300, 500 - 10 * i, 300);     /* 300 -> 100 px */
    }
    CHECK(fabsf(last_of(TG_ZOOM).zoom - 1.0f) < 1e-4f);      /* 2 x 100/300 would be 0.67 */
    /* a 10 % change of the distance is not a pinch */
    start(false, 1);
    for (int i = 0; i <= 5; i++) {
        poll(20 * i, 2, 300 - i, 300, 400 + i, 300);
    }
    CHECK(count(TG_ZOOM) == 0);
    /* the midpoint moves with a pinch: the point under the old midpoint goes under the new one */
    start(false, 1);
    for (int i = 0; i <= 10; i++) {
        poll(20 * i, 2, 300 + 10 * i - 5 * i, 300, 400 + 10 * i + 5 * i, 300);
    }
    z = last_of(TG_ZOOM);
    CHECK(z.x == 450 && z.y == 300 && fabsf(z.zoom - 2.0f) < 0.01f);
    /* swapped point order between polls changes nothing */
    start(false, 1);
    for (int i = 0; i <= 10; i++) {
        if (i & 1) {
            poll(20 * i, 2, 400 + 5 * i, 300, 300 - 5 * i, 300);
        } else {
            poll(20 * i, 2, 300 - 5 * i, 300, 400 + 5 * i, 300);
        }
    }
    CHECK(fabsf(last_of(TG_ZOOM).zoom - 2.0f) < 0.01f);
}

static void test_pan(void)
{
    start(false, 2);
    swipe2(400, 300, 100, 60, 30, 6, 0, false);
    CHECK(sum_x(TG_PAN) == 60 && sum_y(TG_PAN) == 30);
    CHECK(count(TG_WHEEL) == 0 && count(TG_ZOOM) == 0);
    /* the whole travel counts, including the first pixels before it was decided */
    start(false, 1.005f);
    swipe2(400, 300, 100, 0, 60, 6, 0, false);
    CHECK(count(TG_PAN) == 0 && sum_x(TG_WHEEL) == 1);
}

static void test_trackpad(void)
{
    start(true, 1);
    poll(0, 1, 100, 100, 0, 0);
    for (int i = 1; i <= 7; i++) {
        poll(30 * i, 1, 100 + i, 100, 0, 0);
    }
    CHECK(count(TG_PTR) == 0 && sum_x(TG_REL) == 10 && sum_y(TG_REL) == 0);     /* 7 px x 1.5 */
    lift(300);
    CHECK(presses(1) == 1);                         /* 7 px of travel is still a tap */
    start(true, 1);
    poll(0, 1, 100, 100, 0, 0);
    for (int i = 1; i <= 14; i++) {
        poll(30 * i, 1, 100 + i, 100, 0, 0);
    }
    lift(500);
    CHECK(count(TG_BUTTONS) == 0 && sum_x(TG_REL) == 21);   /* 14 px: a move, no click */
    /* both signs, odd steps */
    start(true, 1);
    poll(0, 1, 100, 100, 0, 0);
    for (int i = 1; i <= 7; i++) {
        poll(30 * i, 1, 100 - i, 100 + 2 * i, 0, 0);
    }
    CHECK(sum_x(TG_REL) == -10 && sum_y(TG_REL) == 21);
    /* 10 px at once is 15 */
    start(true, 1);
    poll(0, 1, 100, 100, 0, 0);
    poll(30, 1, 110, 100, 0, 0);
    CHECK(sum_x(TG_REL) == 15);
    /* tap = left click, nothing else */
    start(true, 1);
    rest1(0, 120, 100, 100);
    lift(150);
    CHECK(count(TG_BUTTONS) == 2 && presses(1) == 1 && count(TG_REL) == 0 && count(TG_PTR) == 0);
    /* hold, lift: the right click comes with the lift */
    start(true, 1);
    rest1(0, 600, 100, 100);
    CHECK(count(TG_BUTTONS) == 0);
    lift(630);
    CHECK(presses(2) == 1 && presses(1) == 0);
    /* hold, then move: a drag with the left button, which ends with the touch */
    start(true, 1);
    rest1(0, 540, 100, 100);
    poll(570, 1, 104, 100, 0, 0);
    CHECK(count(TG_BUTTONS) == 0 && count(TG_REL) == 0);
    poll(600, 1, 130, 100, 0, 0);
    CHECK(presses(1) == 1 && g.buttons == 1 && sum_x(TG_REL) == 39);    /* 26 px from the last point x 1.5 */
    poll(630, 1, 140, 110, 0, 0);
    CHECK(sum_y(TG_REL) == 15);
    lift(660);
    CHECK(buttons_up() && presses(1) == 1 && presses(2) == 0);
    /* moving first, then resting, is neither a hold nor a click */
    start(true, 1);
    poll(0, 1, 100, 100, 0, 0);
    poll(30, 1, 150, 100, 0, 0);
    rest1(60, 700, 150, 100);
    lift(730);
    CHECK(count(TG_BUTTONS) == 0);
    /* switching mode while a button is held lets go of it */
    start(false, 1);
    poll(0, 1, 100, 100, 0, 0);
    poll(30, 1, 160, 100, 0, 0);
    CHECK(g.buttons == 1);
    tg_action_t a[TG_MAX_ACTIONS];
    int n = tg_set_trackpad(&g, true, a, TG_MAX_ACTIONS);
    CHECK(n == 1 && a[0].type == TG_BUTTONS && a[0].buttons == 0 && !tg_active(&g));
    CHECK(tg_set_trackpad(&g, true, a, TG_MAX_ACTIONS) == 0);
}

/* ---- Exit */

static tg_exit_t ex;
static const tg_rect_t PAD = {-8, -8, 200, 100};
static bool left_at;

static void ex_start(void)
{
    tg_exit_init(&ex);
    left_at = false;
}

/* One poll of the tracker with up to three points; true once it says leave. */
static bool ep(uint32_t t, int n, int x0, int y0, int x1, int y1, int x2, int y2)
{
    tg_pt_t p[3] = {{x0, y0}, {x1, y1}, {x2, y2}};
    bool l = tg_exit_update(&ex, PAD, t, p, n);
    left_at |= l;
    return l;
}

static void test_exit(void)
{
    /* a tap in the pad: leaves once the contact has been gone for TG_RELEASE_MS */
    ex_start();
    CHECK(!ep(0, 1, 70, 40, 0, 0, 0, 0) && ex.just_armed && tg_exit_lit(&ex, PAD));
    CHECK(!ep(30, 0, 0, 0, 0, 0, 0, 0));
    CHECK(!ep(50, 1, 72, 41, 0, 0, 0, 0));                  /* a blink of 20 ms is no lift */
    CHECK(!ep(80, 0, 0, 0, 0, 0, 0, 0) && !ep(100, 0, 0, 0, 0, 0, 0, 0));
    CHECK(ep(120, 0, 0, 0, 0, 0, 0, 0) && !tg_exit_lit(&ex, PAD));
    /* the picture finger rests; a second one taps Exit: it leaves, the first is still down */
    ex_start();
    ep(0, 1, 600, 400, 0, 0, 0, 0);
    CHECK(!ex.armed);
    ep(30, 2, 600, 400, 70, 40, 0, 0);
    CHECK(ex.just_armed);
    for (uint32_t t = 60; t < 300; t += 30) {
        ep(t, 2, 600, 400, 70, 40, 0, 0);
    }
    CHECK(!left_at);
    ep(300, 1, 601, 401, 0, 0, 0, 0);                        /* the Exit finger is up, the other not */
    CHECK(!left_at);
    CHECK(ep(360, 1, 601, 401, 0, 0, 0, 0));
    /* the controller packs its list: the survivor is point 0 whichever finger lifted first */
    ex_start();
    ep(0, 2, 70, 40, 600, 400, 0, 0);
    ep(30, 2, 70, 40, 600, 400, 0, 0);
    ep(60, 1, 600, 400, 0, 0, 0, 0);
    CHECK(ep(120, 1, 600, 400, 0, 0, 0, 0));
    /* the first finger on the letterbox, the second on Exit */
    ex_start();
    ep(0, 1, 1270, 710, 0, 0, 0, 0);
    ep(30, 2, 1270, 710, 70, 40, 0, 0);
    ep(60, 1, 1270, 710, 0, 0, 0, 0);
    CHECK(!left_at && ep(120, 1, 1270, 710, 0, 0, 0, 0));
    /* a finger that drifts into the pad, and a third contact lands elsewhere: nothing armed */
    ex_start();
    ep(0, 1, 300, 60, 0, 0, 0, 0);
    ep(30, 1, 250, 60, 0, 0, 0, 0);
    ep(60, 1, 201, 60, 0, 0, 0, 0);
    ep(90, 2, 190, 60, 700, 500, 0, 0);                      /* drifted in; the new one is elsewhere */
    CHECK(!ex.armed && !ex.just_armed);
    ep(120, 0, 0, 0, 0, 0, 0, 0);
    CHECK(!ep(240, 0, 0, 0, 0, 0, 0, 0) && !left_at);
    /* a contact that lands in the pad but is dragged out before it lifts: no exit */
    ex_start();
    ep(0, 1, 100, 50, 0, 0, 0, 0);
    for (int i = 1; i <= 10; i++) {
        ep(30 * i, 1, 100 + 30 * i, 50, 0, 0, 0, 0);
    }
    ep(400, 0, 0, 0, 0, 0, 0, 0);
    CHECK(!ep(500, 0, 0, 0, 0, 0, 0, 0) && !left_at && !ex.armed);
    /* and one that went down outside and slid in does not arm after the fact */
    ex_start();
    ep(0, 1, 400, 50, 0, 0, 0, 0);
    for (int i = 1; i <= 10; i++) {
        ep(30 * i, 1, 400 - 30 * i, 50, 0, 0, 0, 0);
    }
    ep(330, 0, 0, 0, 0, 0, 0, 0);
    CHECK(!ep(430, 0, 0, 0, 0, 0, 0, 0) && !left_at);
    /* a key-bar finger and a button finger rest elsewhere while Exit is tapped */
    ex_start();
    ep(0, 2, 500, 650, 300, 40, 0, 0);
    ep(30, 3, 500, 650, 300, 40, 70, 40);
    CHECK(ex.just_armed);
    ep(60, 2, 500, 650, 300, 40, 0, 0);
    CHECK(ep(120, 2, 500, 650, 300, 40, 0, 0));
}

int main(void)
{
    test_tap_direct();
    test_hold_direct();
    test_drag_direct();
    test_second_finger();
    test_scroll();
    test_pinch();
    test_pan();
    test_trackpad();
    test_exit();
    return DONE();
}
