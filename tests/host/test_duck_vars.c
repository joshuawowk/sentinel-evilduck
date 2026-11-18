#include <string.h>
#include "duck_vars.h"
#include "t.h"

static void test_set_get(void)
{
    duck_vars_t v;
    duck_vars_clear(&v);
    char out[64];
    CHECK(duck_vars_set(&v, "$x", "hello"));
    CHECK(duck_vars_get(&v, "$x", out, sizeof(out)) && !strcmp(out, "hello"));
    CHECK(!duck_vars_get(&v, "$y", out, sizeof(out)) && out[0] == 0);
    /* overwrite keeps one slot */
    CHECK(duck_vars_set(&v, "$x", "world"));
    CHECK(duck_vars_get(&v, "$x", out, sizeof(out)) && !strcmp(out, "world"));
    CHECK(v.count == 1);
    /* a name must start with $ */
    CHECK(!duck_vars_set(&v, "x", "nope"));
}

static void test_overflow(void)
{
    duck_vars_t v;
    duck_vars_clear(&v);
    char name[8];
    for (int i = 0; i < DUCK_VARS_MAX; i++) {
        snprintf(name, sizeof(name), "$v%d", i);
        CHECK(duck_vars_set(&v, name, "1"));
    }
    CHECK(!duck_vars_set(&v, "$overflow", "1"));    /* table full */
    /* but an existing one still updates */
    CHECK(duck_vars_set(&v, "$v0", "2"));
}

static void test_expand(void)
{
    duck_vars_t v;
    duck_vars_clear(&v);
    duck_vars_set(&v, "$user", "root");
    duck_vars_set(&v, "$n", "42");
    char out[128];
    duck_vars_expand(&v, "hi $user you are $n", out, sizeof(out));
    CHECK(!strcmp(out, "hi root you are 42"));
    /* unknown token passes through unchanged */
    duck_vars_expand(&v, "a $missing b", out, sizeof(out));
    CHECK(!strcmp(out, "a $missing b"));
    /* a lone $ is literal */
    duck_vars_expand(&v, "cost $ 5", out, sizeof(out));
    CHECK(!strcmp(out, "cost $ 5"));
    /* token boundary: $user_ is a different (unknown) name, not $user + "_" */
    duck_vars_expand(&v, "$user_x", out, sizeof(out));
    CHECK(!strcmp(out, "$user_x"));
}

static void test_truthy(void)
{
    duck_vars_t v;
    duck_vars_clear(&v);
    duck_vars_set(&v, "$a", "1");
    duck_vars_set(&v, "$b", "true");
    duck_vars_set(&v, "$c", "YES");
    duck_vars_set(&v, "$d", "0");
    duck_vars_set(&v, "$e", "false");
    duck_vars_set(&v, "$f", "anything");
    CHECK(duck_vars_truthy(&v, "$a"));
    CHECK(duck_vars_truthy(&v, "$b"));
    CHECK(duck_vars_truthy(&v, "$c"));
    CHECK(!duck_vars_truthy(&v, "$d"));
    CHECK(!duck_vars_truthy(&v, "$e"));
    CHECK(duck_vars_truthy(&v, "$f"));
    CHECK(!duck_vars_truthy(&v, "$unset"));
}

static void test_truncation(void)
{
    duck_vars_t v;
    duck_vars_clear(&v);
    char big[DUCK_VAR_VAL_MAX + 100];
    memset(big, 'A', sizeof(big) - 1);
    big[sizeof(big) - 1] = 0;
    CHECK(duck_vars_set(&v, "$big", big));
    char out[DUCK_VAR_VAL_MAX + 100];
    CHECK(duck_vars_get(&v, "$big", out, sizeof(out)));
    CHECK(strlen(out) == DUCK_VAR_VAL_MAX - 1);     /* truncated, still NUL-terminated */
}

int main(void)
{
    test_set_get();
    test_overflow();
    test_expand();
    test_truthy();
    test_truncation();
    return DONE();
}
