/* The shared login lockout; see auth_guard.h. */
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "auth_guard.h"

#define FAILS 5
#define WINDOW_US (60 * 1000000LL)
#define BLOCK_US (60 * 1000000LL)

static const char *TAG = "auth";
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static int64_t s_fail_us[FAILS];       /* times of the last wrong passwords, 0 = none */
static int s_fail_n;
static int64_t s_blocked_until_us;

bool auth_guard_blocked(void)
{
    int64_t now = esp_timer_get_time();
    portENTER_CRITICAL(&s_mux);
    bool b = now < s_blocked_until_us;
    portEXIT_CRITICAL(&s_mux);
    return b;
}

void auth_guard_fail(const char *who)
{
    int64_t now = esp_timer_get_time();
    int recent = 0;
    portENTER_CRITICAL(&s_mux);
    s_fail_us[s_fail_n++ % FAILS] = now;
    for (int i = 0; i < FAILS; i++) {
        recent += s_fail_us[i] && now - s_fail_us[i] < WINDOW_US;
    }
    if (recent >= FAILS) {
        s_blocked_until_us = now + BLOCK_US;
        memset(s_fail_us, 0, sizeof(s_fail_us));
    }
    portEXIT_CRITICAL(&s_mux);
    if (recent >= FAILS) {
        ESP_LOGW(TAG, "five wrong passwords in a minute (the last from %s): logins blocked for a minute",
                 who ? who : "?");
    }
}

void auth_guard_ok(void)
{
    portENTER_CRITICAL(&s_mux);
    memset(s_fail_us, 0, sizeof(s_fail_us));
    portEXIT_CRITICAL(&s_mux);
}
