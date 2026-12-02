#include "duck_run.h"
#include "duckscript.h"
#include "store.h"
#include "attackmode.h"
#include "usb_dev.h"
#include "sapp_settings.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_log.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *TAG = "evilduck.run";

#define LOG_LINES 48
#define LOG_LINE_MAX 112

static SemaphoreHandle_t s_lock;
static volatile bool s_running;
static volatile bool s_stop;
static TaskHandle_t s_task;

static char s_script[64];
static volatile uint32_t s_line;
static char s_err[64];
static int s_color = -1;            /* 0xRRGGBB, or -1 off */

static char s_log[LOG_LINES][LOG_LINE_MAX];
static int s_log_head;
static int s_log_count;

static void log_push(int level, const char *msg)
{
    static const char *tag[] = {"INFO", "WARN", "ERR"};
    if (level < 0 || level > 2) {
        level = 0;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int i = (s_log_head + s_log_count) % LOG_LINES;
    if (s_log_count < LOG_LINES) {
        s_log_count++;
    } else {
        s_log_head = (s_log_head + 1) % LOG_LINES;
    }
    snprintf(s_log[i], LOG_LINE_MAX, "[%s] %s", tag[level], msg);
    xSemaphoreGive(s_lock);
}

static bool led_disabled(void)
{
    return cfg_get_int("disable_led", 0) != 0;
}

static void set_color(int r, int g, int b)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (led_disabled() || r < 0) {
        s_color = -1;
    } else {
        s_color = ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (b & 0xFF);
    }
    xSemaphoreGive(s_lock);
}

static void set_idle_color(void)
{
    if (led_disabled()) {
        set_color(-1, -1, -1);
        return;
    }
    int c = cfg_get_int("led_color", 0x000028);
    set_color((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF);
}

/* ---- device io ---- */

static void dev_type(void *ctx, const char *t)
{
    (void)ctx;
    kvm_type(t);
}

static void dev_combo(void *ctx, const uint8_t *u, int n)
{
    (void)ctx;
    for (int i = 0; i < n; i++) {
        kvm_key(u[i], true);
    }
    for (int i = n - 1; i >= 0; i--) {
        kvm_key(u[i], false);
    }
}

static void dev_keycode(void *ctx, uint8_t mods, const uint8_t *keys, int n)
{
    (void)ctx;
    for (int b = 0; b < 8; b++) {
        if (mods & (1u << b)) {
            kvm_key((uint8_t)(0xE0 + b), true);
        }
    }
    for (int i = 0; i < n; i++) {
        kvm_key(keys[i], true);
    }
    kvm_release_all();
}

static void dev_delay(void *ctx, uint32_t ms)
{
    (void)ctx;
    /* chunked so a stop takes effect within ~50 ms even during a long DELAY */
    while (ms > 0 && !s_stop) {
        uint32_t step = ms < 50 ? ms : 50;
        vTaskDelay(pdMS_TO_TICKS(step));
        ms -= step;
    }
}

static void dev_led(void *ctx, int r, int g, int b)
{
    (void)ctx;
    set_color(r, g, b);
}

static bool dev_setloc(void *ctx, const char *name)
{
    (void)ctx;
    if (kvm_set_locale(name)) {
        return true;
    }
    ESP_LOGW(TAG, "LOCALE %s not supported in this build; using %s", name, kvm_locale());
    char msg[64];
    snprintf(msg, sizeof(msg), "LOCALE %s unsupported, using %s", name, kvm_locale());
    log_push(1, msg);
    return true;        /* lenient: keep running on the current layout */
}

static bool dev_hid(void *ctx)        { (void)ctx; return attackmode_hid(); }
static void dev_attack(void *ctx, const char *a) { (void)ctx; attackmode_apply(a); }
static int  dev_read(void *ctx, const char *ref, char *o, size_t l) { (void)ctx; return store_read_file(ref, o, l); }
static bool dev_write(void *ctx, const char *ref, const char *d, bool a) { (void)ctx; return store_write_file(ref, d, a); }
static void dev_log(void *ctx, int lv, const char *m) { (void)ctx; log_push(lv, m); }
static void dev_line(void *ctx, uint32_t n) { (void)ctx; s_line = n; }
static bool dev_stopped(void *ctx)    { (void)ctx; return s_stop; }

static const duck_io_t DEV_IO = {
    .ctx = NULL,
    .type = dev_type, .combo = dev_combo, .keycode = dev_keycode, .delay_ms = dev_delay,
    .led = dev_led, .set_locale = dev_setloc, .hid_enabled = dev_hid, .attackmode = dev_attack,
    .read_file = dev_read, .write_file = dev_write, .log = dev_log, .line = dev_line, .stopped = dev_stopped,
};

void duck_run_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    s_log_head = s_log_count = 0;
    set_idle_color();
}

static void duck_task(void *arg)
{
    char *text = arg;
    char msg[96];
    snprintf(msg, sizeof(msg), "Started %s", s_script);
    log_push(0, msg);
    set_color(35, 0, 45);           /* running: dim purple */
    kvm_set_locale("us");           /* each run starts on US until the script declares a LOCALE */

    char err[64] = "";
    int rc = duckscript_run(text, &DEV_IO, err, sizeof(err));
    free(text);
    kvm_release_all();

    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_running = false;
    strncpy(s_err, err, sizeof(s_err) - 1);
    s_err[sizeof(s_err) - 1] = 0;
    xSemaphoreGive(s_lock);

    if (s_stop) {
        log_push(0, "Stopped");
        set_idle_color();
    } else if (rc == 2) {
        log_push(2, err[0] ? err : "error");
        set_color(50, 0, 0);        /* error: dim red */
    } else {
        log_push(0, "Finished");
        set_idle_color();
    }
    s_task = NULL;
    vTaskDelete(NULL);
}

bool duck_run_start(const char *name)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (s_running) {
        xSemaphoreGive(s_lock);
        return false;
    }
    char *text = store_load(name, NULL);
    if (!text) {
        xSemaphoreGive(s_lock);
        return false;
    }
    strncpy(s_script, name, sizeof(s_script) - 1);
    s_script[sizeof(s_script) - 1] = 0;
    s_line = 0;
    s_err[0] = 0;
    s_stop = false;
    s_running = true;
    xSemaphoreGive(s_lock);

    if (xTaskCreate(duck_task, "duckrun", 16384, text, 5, &s_task) != pdPASS) {
        free(text);
        xSemaphoreTake(s_lock, portMAX_DELAY);
        s_running = false;
        xSemaphoreGive(s_lock);
        return false;
    }
    return true;
}

bool duck_run_send(const char *line)
{
    /* one line, synchronously on the caller's task */
    return duckscript_run(line, &DEV_IO, NULL, 0) == 0;
}

void duck_run_stop(void)
{
    s_stop = true;
    kvm_stop_typing();
    kvm_release_all();
}

bool duck_running(void)
{
    return s_running;
}

void duck_status(char *script, size_t slen, uint32_t *line, char *err, size_t elen, bool *running)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (script && slen) {
        strncpy(script, s_script, slen - 1);
        script[slen - 1] = 0;
    }
    if (line) {
        *line = s_line;
    }
    if (err && elen) {
        strncpy(err, s_err, elen - 1);
        err[elen - 1] = 0;
    }
    if (running) {
        *running = s_running;
    }
    xSemaphoreGive(s_lock);
}

int duck_log_text(char *out, size_t outlen)
{
    size_t o = 0;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    for (int i = 0; i < s_log_count && o + 1 < outlen; i++) {
        const char *ln = s_log[(s_log_head + i) % LOG_LINES];
        int w = snprintf(out + o, outlen - o, "%s\n", ln);
        if (w < 0) {
            break;
        }
        o += (size_t)w;
    }
    xSemaphoreGive(s_lock);
    if (outlen) {
        out[o < outlen ? o : outlen - 1] = 0;
    }
    return (int)o;
}

int duck_status_color(void)
{
    return s_color;
}
