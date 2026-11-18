/*
 * DuckScript variables: a small fixed table of $-prefixed named string values, with
 * $name expansion inside text and a truthiness test. Pure logic, no platform
 * dependency (unit-tested in tests/host). Ported from the original EvilDuck
 * duck_vars.cpp; the semantics (16 variables, first-definition-wins on overflow,
 * $name token = leading '$' then [A-Za-z0-9_]) are reproduced faithfully.
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>

#define DUCK_VARS_MAX      16
#define DUCK_VAR_NAME_MAX  32    /* including the leading '$' and the terminating NUL */
#define DUCK_VAR_VAL_MAX   512   /* a value is truncated to this many bytes */

typedef struct {
    char name[DUCK_VARS_MAX][DUCK_VAR_NAME_MAX];
    char value[DUCK_VARS_MAX][DUCK_VAR_VAL_MAX];
    int  count;
} duck_vars_t;

void duck_vars_clear(duck_vars_t *v);

/* Set $name = value. The name must begin with '$'. An existing name is overwritten;
 * otherwise a new slot is used. Returns false if the name is invalid or the table is
 * full. The value is truncated to DUCK_VAR_VAL_MAX-1 bytes. */
bool duck_vars_set(duck_vars_t *v, const char *name, const char *value);

/* Copy the value of $name into out (always NUL-terminated). Returns false if unset. */
bool duck_vars_get(const duck_vars_t *v, const char *name, char *out, size_t outlen);

/* Expand every $name token in `in` into `out` (bounded, always NUL-terminated). A token
 * is '$' followed by one or more [A-Za-z0-9_]; an unknown or malformed token is copied
 * through unchanged, exactly as the original does. */
void duck_vars_expand(const duck_vars_t *v, const char *in, char *out, size_t outlen);

/* Truthiness of $name: "1"/"true"/"yes", or any non-empty value that is not "0"/"false"
 * (case-insensitive). An unset variable is false. */
bool duck_vars_truthy(const duck_vars_t *v, const char *name);
