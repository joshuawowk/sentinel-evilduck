#include "duckscript.h"
#include "duck_vars.h"
#include "duck_keys.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

/* A script line and the buffers derived from it. 512 matches the original's line cap
 * (DUCKSCRIPT_MAX_LINE_LEN); it also keeps the interpreter's stack small enough to run a
 * one-off `duck send` line safely on the 8 KB console task. A STRING that expands past
 * this is truncated. */
#define LINE_MAX 512

typedef struct {
    const duck_io_t *io;
    duck_vars_t vars;
    uint32_t default_delay;
    char last_exec[LINE_MAX];   /* last executable line, for REPEAT/REPLAY */
    bool skip_block;
    bool if_branch_taken;
    bool in_while;
    int  while_pc;
    char while_key[64];
} ds_t;

/* ---- small string helpers ---- */

static void str_trim(const char *in, char *out, size_t outlen)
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
    if (outlen == 0) {
        return;
    }
    if (n >= outlen) {
        n = outlen - 1;
    }
    memcpy(out, in, n);
    out[n] = 0;
}

static bool sw_nocase(const char *s, const char *pfx)
{
    return strncasecmp(s, pfx, strlen(pfx)) == 0;
}

/* the integer argument after the first space (0 if none) */
static uint32_t delay_arg(const char *line)
{
    const char *sp = strchr(line, ' ');
    if (!sp) {
        return 0;
    }
    return (uint32_t)strtoul(sp + 1, NULL, 10);
}

/* a KEYCODE token: hex if it starts 0x, else decimal, truncated to a byte */
static uint8_t num_token(const char *tok)
{
    char t[16];
    str_trim(tok, t, sizeof(t));
    if (t[0] == '0' && (t[1] == 'x' || t[1] == 'X')) {
        return (uint8_t)strtoul(t, NULL, 16);
    }
    return (uint8_t)strtoul(t, NULL, 10);
}

static void strip_quotes(char *s)
{
    size_t n = strlen(s);
    if (n >= 2 && s[0] == '"' && s[n - 1] == '"') {
        memmove(s, s + 1, n - 2);
        s[n - 2] = 0;
    }
}

/* ---- io wrappers (a NULL callback is a no-op / sensible default) ---- */

static bool io_hid(ds_t *s)      { return s->io->hid_enabled ? s->io->hid_enabled(s->io->ctx) : true; }
static bool io_stopped(ds_t *s)  { return s->io->stopped ? s->io->stopped(s->io->ctx) : false; }
static void io_type(ds_t *s, const char *t)  { if (s->io->type) s->io->type(s->io->ctx, t); }
static void io_delay(ds_t *s, uint32_t ms)   { if (s->io->delay_ms) s->io->delay_ms(s->io->ctx, ms); }
static void io_led(ds_t *s, int r, int g, int b) { if (s->io->led) s->io->led(s->io->ctx, r, g, b); }
static void io_combo(ds_t *s, const uint8_t *u, int n) { if (s->io->combo) s->io->combo(s->io->ctx, u, n); }
static void io_keycode(ds_t *s, uint8_t m, const uint8_t *k, int n) { if (s->io->keycode) s->io->keycode(s->io->ctx, m, k, n); }
static void io_attack(ds_t *s, const char *a) { if (s->io->attackmode) s->io->attackmode(s->io->ctx, a); }
static void io_log(ds_t *s, int lv, const char *m) { if (s->io->log) s->io->log(s->io->ctx, lv, m); }
static int  io_read(ds_t *s, const char *ref, char *o, size_t l) { return s->io->read_file ? s->io->read_file(s->io->ctx, ref, o, l) : -1; }
static bool io_write(ds_t *s, const char *ref, const char *d, bool a) { return s->io->write_file ? s->io->write_file(s->io->ctx, ref, d, a) : false; }
static bool io_setloc(ds_t *s, const char *n)
{
    if (s->io->set_locale) {
        return s->io->set_locale(s->io->ctx, n);
    }
    return strcasecmp(n, "us") == 0;    /* default build: US only */
}

/* ---- commands ---- */

/* Type a line of space-separated key names / modifiers as one or more combos; an
 * unrecognised token is flushed-then-typed as literal text. Mirrors the original
 * duck_keys::pressLineTokens plus com.cpp's fallback. */
static void press_key_line(ds_t *s, const char *line)
{
    uint8_t pending[8];     /* modifiers first, then up to 6 keys */
    int nmods = 0, nkeys = 0;
    char tok[64];
    const char *p = line;

    while (*p) {
        while (*p == ' ') {
            p++;
        }
        if (!*p) {
            break;
        }
        const char *sp = strchr(p, ' ');
        size_t n = sp ? (size_t)(sp - p) : strlen(p);
        if (n >= sizeof(tok)) {
            n = sizeof(tok) - 1;
        }
        memcpy(tok, p, n);
        tok[n] = 0;
        p += sp ? n + 1 : n;

        uint8_t u = duck_key_usage(tok);
        if (u && duck_key_is_modifier(u)) {
            if (nmods + nkeys < (int)sizeof(pending)) {
                /* keep modifiers ahead of keys */
                memmove(&pending[nmods + 1], &pending[nmods], (size_t)nkeys);
                pending[nmods++] = u;
            }
        } else if (u) {
            if (nkeys < 6 && nmods + nkeys < (int)sizeof(pending)) {
                pending[nmods + nkeys] = u;
                nkeys++;
            }
        } else {
            if (nmods + nkeys > 0) {
                io_combo(s, pending, nmods + nkeys);
                nmods = nkeys = 0;
            }
            io_type(s, tok);
        }
    }
    if (nmods + nkeys > 0) {
        io_combo(s, pending, nmods + nkeys);
    }
}

static bool exec_keycode(ds_t *s, const char *rest)
{
    uint8_t mods = 0, keys[6];
    int nkeys = 0;
    bool got_mod = false;
    char r[LINE_MAX];
    str_trim(rest, r, sizeof(r));

    char *save = NULL;
    for (char *tok = strtok_r(r, " ", &save); tok; tok = strtok_r(NULL, " ", &save)) {
        uint8_t val = num_token(tok);
        if (!got_mod) {
            mods = val;
            got_mod = true;
        } else if (nkeys < 6) {
            keys[nkeys++] = val;
        }
    }
    if (!got_mod && nkeys == 0) {
        return false;
    }
    if (io_hid(s)) {
        io_keycode(s, mods, keys, nkeys);
    }
    return true;
}

/* SAVE/APPEND <ref> STRING <payload> */
static bool parse_file_payload(ds_t *s, const char *line, const char *cmd, char *ref, size_t reflen,
                               char *payload, size_t paylen)
{
    char rest[LINE_MAX];
    str_trim(line + strlen(cmd), rest, sizeof(rest));
    /* find " STRING " case-insensitively */
    char *at = NULL;
    for (char *q = rest; *q; q++) {
        if (q[0] == ' ' && strncasecmp(q + 1, "STRING ", 7) == 0) {
            at = q;
            break;
        }
    }
    if (!at) {
        return false;
    }
    *at = 0;
    str_trim(rest, ref, reflen);
    char expanded[LINE_MAX];
    duck_vars_expand(&s->vars, at + 8, expanded, sizeof(expanded));
    strip_quotes(expanded);
    /* the original does not trim the payload — keep it as written */
    strncpy(payload, expanded, paylen - 1);
    payload[paylen - 1] = 0;
    return ref[0] != 0;
}

/* Returns true on success. `remember` controls whether REPEAT can replay this line. */
static bool exec_line(ds_t *s, const char *raw, bool remember)
{
    char line[LINE_MAX];
    str_trim(raw, line, sizeof(line));
    if (!line[0]) {
        return true;
    }
    if (sw_nocase(line, "REM") || (line[0] == '/' && line[1] == '/')) {
        return true;
    }
    if (sw_nocase(line, "DELAY ") || sw_nocase(line, "WAIT ")) {
        io_delay(s, delay_arg(line));
        return true;
    }
    if (sw_nocase(line, "DEFAULT_DELAY ") || sw_nocase(line, "DEFAULTDELAY ")) {
        s->default_delay = delay_arg(line);
        return true;
    }
    if (sw_nocase(line, "REPEAT ") || sw_nocase(line, "REPLAY ")) {
        uint32_t n = delay_arg(line);
        if (!s->last_exec[0]) {
            return false;
        }
        for (uint32_t i = 0; i < n; i++) {
            if (io_stopped(s)) {
                break;
            }
            if (!exec_line(s, s->last_exec, false)) {
                return false;
            }
            if (s->default_delay > 0) {
                io_delay(s, s->default_delay);
            }
        }
        return true;
    }
    if (sw_nocase(line, "LOCALE ")) {
        char name[32];
        str_trim(line + 7, name, sizeof(name));
        return io_setloc(s, name);
    }
    if (sw_nocase(line, "LED ")) {
        char rest[64];
        str_trim(line + 4, rest, sizeof(rest));
        if (strcasecmp(rest, "OFF") == 0) {
            io_led(s, -1, -1, -1);
            return true;
        }
        int r = 0, g = 0, b = 0;
        sscanf(rest, "%d %d %d", &r, &g, &b);
        io_led(s, r, g, b);
        return true;
    }
    if (sw_nocase(line, "VAR ") || sw_nocase(line, "DEFINE ")) {
        int cmdlen = sw_nocase(line, "VAR ") ? 4 : 7;
        char rest[LINE_MAX];
        str_trim(line + cmdlen, rest, sizeof(rest));
        char *eq = strchr(rest, '=');
        if (!eq) {
            return false;
        }
        *eq = 0;
        char name[DUCK_VAR_NAME_MAX];
        str_trim(rest, name, sizeof(name));
        char valraw[LINE_MAX], val[LINE_MAX];
        str_trim(eq + 1, valraw, sizeof(valraw));
        duck_vars_expand(&s->vars, valraw, val, sizeof(val));
        strip_quotes(val);
        return duck_vars_set(&s->vars, name, val);
    }
    if (sw_nocase(line, "READ ")) {
        char rest[LINE_MAX];
        str_trim(line + 5, rest, sizeof(rest));
        char *sp = strrchr(rest, ' ');
        if (!sp) {
            return false;
        }
        *sp = 0;
        char ref[256], var[DUCK_VAR_NAME_MAX];
        str_trim(rest, ref, sizeof(ref));
        str_trim(sp + 1, var, sizeof(var));
        char data[DUCK_VAR_VAL_MAX];
        if (io_read(s, ref, data, sizeof(data)) < 0) {
            return false;
        }
        return duck_vars_set(&s->vars, var, data);
    }
    if (sw_nocase(line, "SAVE ")) {
        char ref[256], payload[LINE_MAX];
        if (!parse_file_payload(s, line, "SAVE", ref, sizeof(ref), payload, sizeof(payload))) {
            return false;
        }
        return io_write(s, ref, payload, false);
    }
    if (sw_nocase(line, "APPEND ")) {
        char ref[256], payload[LINE_MAX];
        if (!parse_file_payload(s, line, "APPEND", ref, sizeof(ref), payload, sizeof(payload))) {
            return false;
        }
        return io_write(s, ref, payload, true);
    }
    if (sw_nocase(line, "ATTACKMODE ")) {
        char args[64];
        str_trim(line + 11, args, sizeof(args));
        io_attack(s, args);
        return true;
    }
    if (sw_nocase(line, "KEYCODE ")) {
        if (!exec_keycode(s, line + 8)) {
            return false;
        }
        if (remember) {
            strncpy(s->last_exec, line, sizeof(s->last_exec) - 1);
        }
        if (s->default_delay > 0) {
            io_delay(s, s->default_delay);
        }
        return true;
    }
    if (sw_nocase(line, "STRINGLN ")) {
        if (!io_hid(s)) {
            return true;
        }
        char exp[LINE_MAX];
        duck_vars_expand(&s->vars, line + 9, exp, sizeof(exp));
        io_type(s, exp);
        io_type(s, "\n");
        if (remember) {
            strncpy(s->last_exec, line, sizeof(s->last_exec) - 1);
        }
        if (s->default_delay > 0) {
            io_delay(s, s->default_delay);
        }
        return true;
    }
    if (sw_nocase(line, "STRING ")) {
        if (!io_hid(s)) {
            return true;
        }
        char exp[LINE_MAX];
        duck_vars_expand(&s->vars, line + 7, exp, sizeof(exp));
        io_type(s, exp);
        if (remember) {
            strncpy(s->last_exec, line, sizeof(s->last_exec) - 1);
        }
        if (s->default_delay > 0) {
            io_delay(s, s->default_delay);
        }
        return true;
    }

    /* a named key / key-combo line (ENTER, GUI r, CTRL ALT DELETE, ...) */
    if (!io_hid(s)) {
        return true;
    }
    press_key_line(s, line);
    if (remember) {
        strncpy(s->last_exec, line, sizeof(s->last_exec) - 1);
    }
    if (s->default_delay > 0) {
        io_delay(s, s->default_delay);
    }
    return true;
}

/* ---- control flow ---- */

bool duckscript_eval_condition(struct duck_vars *vars_opaque, const char *expr)
{
    duck_vars_t *vars = (duck_vars_t *)vars_opaque;
    char e0[LINE_MAX], e[LINE_MAX];
    str_trim(expr, e0, sizeof(e0));
    duck_vars_expand(vars, e0, e, sizeof(e));
    char t[LINE_MAX];
    str_trim(e, t, sizeof(t));
    char *eq = strstr(t, "==");
    if (eq && eq > t) {
        *eq = 0;
        char left[LINE_MAX], right[LINE_MAX];
        str_trim(t, left, sizeof(left));
        str_trim(eq + 2, right, sizeof(right));
        return strcmp(left, right) == 0;
    }
    if (t[0] == '$') {
        return duck_vars_truthy(vars, t);
    }
    return t[0] != 0 && strcmp(t, "0") != 0 && strcmp(t, "false") != 0;
}

int duckscript_run(const char *text, const duck_io_t *io, char *err, size_t errlen)
{
    if (err && errlen) {
        err[0] = 0;
    }
    ds_t *s = calloc(1, sizeof(ds_t));
    if (!s) {
        return -2;
    }
    s->io = io;
    duck_vars_clear(&s->vars);

    /* copy and split into lines */
    size_t len = strlen(text);
    char *buf = malloc(len + 1);
    if (!buf) {
        free(s);
        return -2;
    }
    memcpy(buf, text, len + 1);
    int nlines = 1;
    for (size_t i = 0; i < len; i++) {
        if (buf[i] == '\n') {
            nlines++;
        }
    }
    char **lines = malloc((size_t)nlines * sizeof(char *));
    if (!lines) {
        free(buf);
        free(s);
        return -2;
    }
    int idx = 0;
    lines[idx++] = buf;
    for (size_t i = 0; i < len; i++) {
        if (buf[i] == '\n') {
            buf[i] = 0;
            if (idx < nlines) {
                lines[idx++] = &buf[i + 1];
            }
        }
    }
    /* strip a trailing '\r' on each line */
    for (int i = 0; i < nlines; i++) {
        size_t n = strlen(lines[i]);
        if (n && lines[i][n - 1] == '\r') {
            lines[i][n - 1] = 0;
        }
    }

    int rc = 0;
    int pc = 0;
    while (pc < nlines) {
        if (io_stopped(s)) {
            rc = 1;     /* stopped */
            break;
        }
        const char *raw = lines[pc];
        uint32_t lineno = (uint32_t)(pc + 1);
        if (s->io->line) {
            s->io->line(s->io->ctx, lineno);
        }
        pc++;

        char t[LINE_MAX];
        str_trim(raw, t, sizeof(t));

        if (!t[0]) {
            continue;
        }
        if (sw_nocase(t, "ENDIF") || sw_nocase(t, "END IF")) {
            s->skip_block = false;
            s->if_branch_taken = false;
            continue;
        }
        if (sw_nocase(t, "ENDWHILE") || sw_nocase(t, "END WHILE")) {
            if (s->in_while && s->while_key[0] && duck_vars_truthy(&s->vars, s->while_key)) {
                pc = s->while_pc;       /* loop back to the first body line */
                continue;
            }
            /* Deliberate fix vs. the original: also clear skip_block, so a WHILE whose
             * condition is false from the start skips only its body, not the rest of the
             * script. See docs/evilduck/design.md. */
            s->in_while = false;
            s->while_key[0] = 0;
            s->skip_block = false;
            continue;
        }
        if (sw_nocase(t, "ELSE")) {
            s->skip_block = s->if_branch_taken;
            continue;
        }
        if (sw_nocase(t, "IF ")) {
            bool cond = duckscript_eval_condition((struct duck_vars *)&s->vars, t + 3);
            s->if_branch_taken = cond;
            s->skip_block = !cond;
            continue;
        }
        if (sw_nocase(t, "WHILE ")) {
            str_trim(t + 6, s->while_key, sizeof(s->while_key));
            s->while_pc = pc;           /* resume at the line after WHILE */
            s->in_while = true;
            s->skip_block = !duck_vars_truthy(&s->vars, s->while_key);
            continue;
        }
        if (s->skip_block) {
            continue;
        }
        if (!exec_line(s, t, true)) {
            char msg[64];
            snprintf(msg, sizeof(msg), "Error at line %u", (unsigned)lineno);
            io_log(s, 2, msg);
            if (err && errlen) {
                strncpy(err, msg, errlen - 1);
                err[errlen - 1] = 0;
            }
            rc = 2;
            break;
        }
    }

    free(lines);
    free(buf);
    free(s);
    return rc;
}
