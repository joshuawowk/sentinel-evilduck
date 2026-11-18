/*
 * EvilDuck console commands: `duck run|stop|status|send|list|show|log|save|delete` and
 * `attackmode`. Reachable over USB-Serial-JTAG, the CDC port and the authenticated network
 * console — the Sentinel console replaces the original's serial CLI and /ws terminal.
 */
#include "cmds_duck.h"
#include "duck_run.h"
#include "store.h"
#include "attackmode.h"
#include "sapp_console.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

/* Join argv[from..argc-1] with single spaces into buf. */
static void join_args(int argc, char **argv, int from, char *buf, size_t len)
{
    size_t o = 0;
    buf[0] = 0;
    for (int i = from; i < argc && o + 1 < len; i++) {
        int w = snprintf(buf + o, len - o, "%s%s", i > from ? " " : "", argv[i]);
        if (w < 0) {
            break;
        }
        o += (size_t)w;
    }
}

/* First REM line of a script body, as a one-line description ("" if none). */
static void first_rem(const char *body, char *out, size_t len)
{
    out[0] = 0;
    const char *p = body;
    while (*p) {
        while (*p == ' ' || *p == '\t') {
            p++;
        }
        if (!strncasecmp(p, "REM ", 4)) {
            const char *s = p + 4;
            const char *e = strchr(s, '\n');
            size_t n = e ? (size_t)(e - s) : strlen(s);
            if (n >= len) {
                n = len - 1;
            }
            memcpy(out, s, n);
            out[n] = 0;
            return;
        }
        const char *nl = strchr(p, '\n');
        if (!nl) {
            return;
        }
        p = nl + 1;
    }
}

static void print_sd(const char *name, void *arg)
{
    (void)arg;
    console_line("sd:%s", name);
}

static void cmd_duck(int argc, char **argv)
{
    const char *sub = argc > 1 ? argv[1] : "";

    if (!strcmp(sub, "run") && argc > 2) {
        if (duck_run_start(argv[2])) {
            console_ok("running %s", argv[2]);
        } else {
            console_err("not found or already running");
        }
    } else if (!strcmp(sub, "stop")) {
        duck_run_stop();
        console_ok("stopped");
    } else if (!strcmp(sub, "status")) {
        char script[64], err[64];
        uint32_t line;
        bool running;
        duck_status(script, sizeof(script), &line, err, sizeof(err), &running);
        console_line("running=%s", running ? "yes" : "no");
        console_line("script=%s line=%u", script[0] ? script : "-", (unsigned)line);
        console_line("attackmode=%s sd=%s", attackmode_str(), store_sd_ready() ? "ready" : "none");
        if (err[0]) {
            console_line("last_error=%s", err);
        }
        console_ok("status");
    } else if (!strcmp(sub, "send") && argc > 2) {
        char line[512];
        join_args(argc, argv, 2, line, sizeof(line));
        if (duck_run_send(line)) {
            console_ok("sent");
        } else {
            console_err("parse/exec failed");
        }
    } else if (!strcmp(sub, "list")) {
        char desc[80];
        for (int i = 0; i < store_lib_count(); i++) {
            const duck_lib_t *s = store_lib_at(i);
            first_rem(s->body, desc, sizeof(desc));
            console_line("%s [%s] %s", s->name, s->category, desc);
        }
        int n = store_list_sd(print_sd, NULL);
        console_ok("%d library, %d on SD", store_lib_count(), n);
    } else if (!strcmp(sub, "show") && argc > 2) {
        char *txt = store_load(argv[2], NULL);
        if (!txt) {
            console_err("not found");
            return;
        }
        for (char *p = txt, *nl; p && *p; p = nl ? nl + 1 : NULL) {
            nl = strchr(p, '\n');
            if (nl) {
                *nl = 0;
            }
            console_line("%s", p);
        }
        free(txt);
        console_ok("%s", argv[2]);
    } else if (!strcmp(sub, "log")) {
        char buf[4096];
        duck_log_text(buf, sizeof(buf));
        for (char *p = buf, *nl; p && *p; p = nl ? nl + 1 : NULL) {
            nl = strchr(p, '\n');
            if (nl) {
                *nl = 0;
            }
            console_line("%s", p);
        }
        console_ok("log");
    } else if (!strcmp(sub, "save") && argc > 3) {
        char content[512];
        join_args(argc, argv, 3, content, sizeof(content));
        if (store_save(argv[2], content)) {
            console_ok("saved sd:%s", argv[2]);
        } else {
            console_err("save failed (name must end .txt/.duck and an SD card must be present)");
        }
    } else if (!strcmp(sub, "delete") && argc > 2) {
        console_ok("%s", store_delete(argv[2]) ? "deleted" : "not deleted");
    } else {
        console_err("usage: duck run|stop|status|send|list|show|log|save|delete ...");
    }
}

static void cmd_attackmode(int argc, char **argv)
{
    if (argc > 1) {
        char args[64];
        join_args(argc, argv, 1, args, sizeof(args));
        attackmode_apply(args);
    }
    console_ok("attackmode %s", attackmode_str());
}

void duck_register_cmds(void)
{
    console_register("duck", "duck run|stop|status|send|list|show|log|save|delete ...: DuckScript payloads", cmd_duck);
    console_register("attackmode", "attackmode [hid|off|...]: show or set USB attack mode", cmd_attackmode);
}
