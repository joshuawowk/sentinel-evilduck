#include "duck_keys.h"
#include "t.h"

int main(void)
{
    /* DuckScript-specific aliases this layer adds */
    CHECK(duck_key_usage("uparrow") == 0x52);
    CHECK(duck_key_usage("DOWNARROW") == 0x51);
    CHECK(duck_key_usage("leftarrow") == 0x50);
    CHECK(duck_key_usage("rightarrow") == 0x4F);
    CHECK(duck_key_usage("num_0") == 0x62);
    CHECK(duck_key_usage("num_1") == 0x59);
    CHECK(duck_key_usage("num_9") == 0x61);
    CHECK(duck_key_usage("num_enter") == 0x58);
    CHECK(duck_key_usage("num_slash") == 0x54);
    CHECK(duck_key_usage("num_asterisk") == 0x55);
    CHECK(duck_key_usage("comma") == 0x36);
    CHECK(duck_key_usage("period") == 0x37);
    CHECK(duck_key_usage("dot") == 0x37);
    CHECK(duck_key_usage("semicolon") == 0x33);
    CHECK(duck_key_usage("slash") == 0x38);
    CHECK(duck_key_usage("backslash") == 0x31);
    CHECK(duck_key_usage("windows") == 0xE3);
    CHECK(duck_key_usage("command") == 0xE3);
    CHECK(duck_key_usage("rightwindows") == 0xE7);
    CHECK(duck_key_usage("break") == 0x48);
    CHECK(duck_key_usage("app") == 0x65);

    /* fall-through to hk_by_name for everything it already knows */
    CHECK(duck_key_usage("enter") == 0x28);
    CHECK(duck_key_usage("GUI") == 0xE3);
    CHECK(duck_key_usage("ctrl") == 0xE0);
    CHECK(duck_key_usage("f5") == 0x3E);
    CHECK(duck_key_usage("a") == 0x04);
    CHECK(duck_key_usage("up") == 0x52);
    CHECK(duck_key_usage("0x29") == 0x29);          /* numeric usage */
    CHECK(duck_key_usage("nonsense") == 0);
    CHECK(duck_key_usage("") == 0);

    /* modifier classification */
    CHECK(duck_key_is_modifier(duck_key_usage("ctrl")));
    CHECK(duck_key_is_modifier(duck_key_usage("rightwindows")));
    CHECK(!duck_key_is_modifier(duck_key_usage("a")));
    CHECK(!duck_key_is_modifier(duck_key_usage("enter")));

    return DONE();
}
