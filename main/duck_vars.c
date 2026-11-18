#include "duck_vars.h"
#include <ctype.h>
#include <string.h>

static void trim(const char *in, char *out, size_t outlen)
{
    while (*in == ' ' || *in == '\t' || *in == '\r' || *in == '\n') {
        in++;
    }
    size_t n = strlen(in);
    while (n > 0) {
        char c = in[n - 1];
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
            n--;
        } else {
            break;
        }
    }
    if (n >= outlen) {
        n = outlen ? outlen - 1 : 0;
    }
    memcpy(out, in, n);
    out[n] = 0;
}

void duck_vars_clear(duck_vars_t *v)
{
    v->count = 0;
}

static int find(const duck_vars_t *v, const char *key)
{
    for (int i = 0; i < v->count; i++) {
        if (!strcmp(v->name[i], key)) {
            return i;
        }
    }
    return -1;
}

bool duck_vars_set(duck_vars_t *v, const char *name, const char *value)
{
    char key[DUCK_VAR_NAME_MAX];
    trim(name, key, sizeof(key));
    if (key[0] != '$') {
        return false;
    }
    int i = find(v, key);
    if (i < 0) {
        if (v->count >= DUCK_VARS_MAX) {
            return false;
        }
        i = v->count++;
        strcpy(v->name[i], key);
    }
    size_t n = strlen(value);
    if (n >= DUCK_VAR_VAL_MAX) {
        n = DUCK_VAR_VAL_MAX - 1;
    }
    memcpy(v->value[i], value, n);
    v->value[i][n] = 0;
    return true;
}

bool duck_vars_get(const duck_vars_t *v, const char *name, char *out, size_t outlen)
{
    char key[DUCK_VAR_NAME_MAX];
    trim(name, key, sizeof(key));
    int i = find(v, key);
    if (i < 0) {
        if (outlen) {
            out[0] = 0;
        }
        return false;
    }
    if (outlen) {
        size_t n = strlen(v->value[i]);
        if (n >= outlen) {
            n = outlen - 1;
        }
        memcpy(out, v->value[i], n);
        out[n] = 0;
    }
    return true;
}

void duck_vars_expand(const duck_vars_t *v, const char *in, char *out, size_t outlen)
{
    size_t o = 0;
    if (!outlen) {
        return;
    }
    for (size_t i = 0; in[i] && o + 1 < outlen;) {
        if (in[i] == '$') {
            size_t j = i + 1;
            while (in[j] && (isalnum((unsigned char)in[j]) || in[j] == '_')) {
                j++;
            }
            if (j > i + 1) {
                char key[DUCK_VAR_NAME_MAX];
                size_t klen = j - i;
                if (klen < sizeof(key)) {
                    memcpy(key, in + i, klen);
                    key[klen] = 0;
                    int idx = find(v, key);
                    if (idx >= 0) {
                        for (size_t k = 0; v->value[idx][k] && o + 1 < outlen; k++) {
                            out[o++] = v->value[idx][k];
                        }
                        i = j;
                        continue;
                    }
                }
            }
        }
        out[o++] = in[i++];
    }
    out[o] = 0;
}

bool duck_vars_truthy(const duck_vars_t *v, const char *name)
{
    char val[DUCK_VAR_VAL_MAX];
    if (!duck_vars_get(v, name, val, sizeof(val))) {
        return false;
    }
    char t[DUCK_VAR_VAL_MAX];
    trim(val, t, sizeof(t));
    for (char *p = t; *p; p++) {
        *p = (char)tolower((unsigned char)*p);
    }
    if (!strcmp(t, "1") || !strcmp(t, "true") || !strcmp(t, "yes")) {
        return true;
    }
    return t[0] != 0 && strcmp(t, "0") != 0 && strcmp(t, "false") != 0;
}
