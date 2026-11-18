/*
 * EvilDuck web interface. A single-page client (web/index.html, gzipped into the image) and
 * a JSON API under /api. Every endpoint except the client itself and /api/login requires a
 * session cookie obtained by posting the Sentinel app password to /api/login — there is no
 * unauthenticated surface (unlike the original, whose /storage and OTA endpoints were open).
 * The login shares the brute-force lockout (auth_guard) and the session model with the KVM.
 */
#include "web.h"
#include "duck_run.h"
#include "store.h"
#include "attackmode.h"
#include "auth_guard.h"
#include "sapp.h"
#include "sapp_auth.h"
#include "sapp_net.h"
#include "sapp_settings.h"
#include "esp_http_server.h"
#include "esp_timer.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "cJSON.h"
#include <stdlib.h>
#include <string.h>

static const char *TAG = "evilduck.web";

extern const uint8_t index_html_gz_start[] asm("_binary_index_html_gz_start");
extern const uint8_t index_html_gz_end[] asm("_binary_index_html_gz_end");

static httpd_handle_t s_httpd;

/* ------------------------------------------------------------ sessions */

#define MAX_SESSIONS 8
#define SESSION_IDLE_US (24LL * 3600 * 1000000)
#define COOKIE "sduck"

typedef struct {
    char token[33];
    int64_t last_us;
} session_t;

static session_t s_sessions[MAX_SESSIONS];
static SemaphoreHandle_t s_lock;

static bool cookie_token(httpd_req_t *req, char out[33])
{
    char buf[256];
    if (httpd_req_get_hdr_value_str(req, "Cookie", buf, sizeof(buf)) != ESP_OK) {
        return false;
    }
    char *p = strstr(buf, COOKIE "=");
    while (p && p != buf && p[-1] != ' ' && p[-1] != ';') {
        p = strstr(p + 1, COOKIE "=");
    }
    if (!p) {
        return false;
    }
    p += strlen(COOKIE) + 1;
    size_t n = strcspn(p, "; ");
    if (n != 32) {
        return false;
    }
    memcpy(out, p, 32);
    out[32] = 0;
    return true;
}

static bool session_valid(httpd_req_t *req)
{
    char tok[33];
    if (!cookie_token(req, tok)) {
        return false;
    }
    int64_t now = esp_timer_get_time();
    bool ok = false;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    for (int i = 0; i < MAX_SESSIONS; i++) {
        session_t *s = &s_sessions[i];
        if (s->token[0] && now - s->last_us > SESSION_IDLE_US) {
            s->token[0] = 0;
        }
        if (s->token[0] && !strcmp(s->token, tok)) {
            s->last_us = now;
            ok = true;
        }
    }
    xSemaphoreGive(s_lock);
    return ok;
}

static void session_new(char out[33])
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int pick = 0;
    for (int i = 0; i < MAX_SESSIONS; i++) {
        if (!s_sessions[i].token[0]) {
            pick = i;
            break;
        }
        if (s_sessions[i].last_us < s_sessions[pick].last_us) {
            pick = i;
        }
    }
    sapp_random_hex(s_sessions[pick].token, 16);
    s_sessions[pick].last_us = esp_timer_get_time();
    memcpy(out, s_sessions[pick].token, 33);
    xSemaphoreGive(s_lock);
}

static void session_end(httpd_req_t *req)
{
    char tok[33];
    if (!cookie_token(req, tok)) {
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    for (int i = 0; i < MAX_SESSIONS; i++) {
        if (!strcmp(s_sessions[i].token, tok)) {
            s_sessions[i].token[0] = 0;
        }
    }
    xSemaphoreGive(s_lock);
}

/* ------------------------------------------------------------ helpers */

static esp_err_t send_json(httpd_req_t *req, const char *status, const char *json)
{
    httpd_resp_set_status(req, status);
    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    return httpd_resp_sendstr(req, json);
}

/* Send and free a cJSON object as a 200 response. */
static esp_err_t send_cjson(httpd_req_t *req, cJSON *j)
{
    char *s = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    if (!s) {
        return send_json(req, "500 Internal Server Error", "{\"ok\":false}");
    }
    esp_err_t e = send_json(req, "200 OK", s);
    free(s);
    return e;
}

static esp_err_t need_session(httpd_req_t *req)
{
    if (session_valid(req)) {
        return ESP_OK;
    }
    send_json(req, "401 Unauthorized", "{\"ok\":false,\"error\":\"login required\"}");
    return ESP_FAIL;
}

/* Read the request body (bounded) and parse it as JSON; caller cJSON_Delete()s. */
static cJSON *body_json(httpd_req_t *req)
{
    int total = req->content_len;
    if (total <= 0 || total > 16384) {
        return NULL;
    }
    char *buf = malloc((size_t)total + 1);
    if (!buf) {
        return NULL;
    }
    int got = 0;
    while (got < total) {
        int r = httpd_req_recv(req, buf + got, total - got);
        if (r <= 0) {
            free(buf);
            return NULL;
        }
        got += r;
    }
    buf[got] = 0;
    cJSON *j = cJSON_Parse(buf);
    free(buf);
    return j;
}

/* percent-decode in place (also '+' -> space) */
static void url_decode(char *s)
{
    char *o = s;
    for (char *p = s; *p; p++) {
        if (*p == '%' && p[1] && p[2]) {
            char h[3] = {p[1], p[2], 0};
            char *end;
            long v = strtol(h, &end, 16);
            if (!*end) {
                *o++ = (char)v;
                p += 2;
                continue;
            }
        }
        *o++ = (*p == '+') ? ' ' : *p;
    }
    *o = 0;
}

static bool get_query(httpd_req_t *req, const char *key, char *out, size_t outlen)
{
    char q[256];
    if (httpd_req_get_url_query_str(req, q, sizeof(q)) != ESP_OK) {
        return false;
    }
    if (httpd_query_key_value(q, key, out, outlen) != ESP_OK) {
        return false;
    }
    url_decode(out);
    return true;
}

/* ------------------------------------------------------------ handlers */

static esp_err_t h_index(httpd_req_t *req)
{
    httpd_resp_set_type(req, "text/html");
    httpd_resp_set_hdr(req, "Content-Encoding", "gzip");
    httpd_resp_set_hdr(req, "Cache-Control", "no-cache");
    return httpd_resp_send(req, (const char *)index_html_gz_start, index_html_gz_end - index_html_gz_start);
}

static esp_err_t h_login(httpd_req_t *req)
{
    cJSON *j = body_json(req);
    const cJSON *pw = j ? cJSON_GetObjectItem(j, "password") : NULL;
    esp_err_t r;
    if (auth_guard_blocked()) {
        r = send_json(req, "429 Too Many Requests", "{\"ok\":false,\"error\":\"too many attempts, wait a minute\"}");
    } else if (!cJSON_IsString(pw) || !sapp_auth_check(pw->valuestring)) {
        auth_guard_fail("web");
        r = send_json(req, "401 Unauthorized", "{\"ok\":false,\"error\":\"wrong password\"}");
    } else {
        auth_guard_ok();
        char tok[33];
        session_new(tok);
        char cookie[96];
        snprintf(cookie, sizeof(cookie), "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=86400", COOKIE, tok);
        httpd_resp_set_hdr(req, "Set-Cookie", cookie);
        r = send_json(req, "200 OK", "{\"ok\":true}");
    }
    cJSON_Delete(j);
    return r;
}

static esp_err_t h_logout(httpd_req_t *req)
{
    session_end(req);
    httpd_resp_set_hdr(req, "Set-Cookie", COOKIE "=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0");
    return send_json(req, "200 OK", "{\"ok\":true}");
}

static esp_err_t h_password(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *j = body_json(req);
    const cJSON *old = j ? cJSON_GetObjectItem(j, "old") : NULL;
    const cJSON *nw = j ? cJSON_GetObjectItem(j, "new") : NULL;
    esp_err_t r;
    if (auth_guard_blocked()) {
        r = send_json(req, "429 Too Many Requests", "{\"ok\":false,\"error\":\"too many attempts\"}");
    } else if (!cJSON_IsString(old) || !cJSON_IsString(nw) || !sapp_auth_check(old->valuestring)) {
        auth_guard_fail("web");
        r = send_json(req, "403 Forbidden", "{\"ok\":false,\"error\":\"the current password is wrong\"}");
    } else if (sapp_auth_set(nw->valuestring) != ESP_OK) {
        r = send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"the new password must be 6-64 characters\"}");
    } else {
        auth_guard_ok();
        ESP_LOGW(TAG, "app password changed from the web");
        r = send_json(req, "200 OK", "{\"ok\":true}");
    }
    cJSON_Delete(j);
    return r;
}

static esp_err_t h_status(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    char script[64], err[64];
    uint32_t line;
    bool running;
    duck_status(script, sizeof(script), &line, err, sizeof(err), &running);

    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddBoolToObject(o, "running", running);
    cJSON_AddStringToObject(o, "script", script);
    cJSON_AddNumberToObject(o, "line", line);
    cJSON_AddStringToObject(o, "lastError", err);
    cJSON_AddStringToObject(o, "attackmode", attackmode_str());
    cJSON_AddBoolToObject(o, "hid", attackmode_hid());
    cJSON_AddBoolToObject(o, "sdReady", store_sd_ready());
    int color = duck_status_color();
    if (color < 0) {
        cJSON_AddNullToObject(o, "led");
    } else {
        char hex[8];
        snprintf(hex, sizeof(hex), "#%06x", color & 0xFFFFFF);
        cJSON_AddStringToObject(o, "led", hex);
    }
    char ip[16];
    net_ip(ip);
    cJSON_AddStringToObject(o, "ip", ip);
    return send_cjson(req, o);
}

static void sd_cb(const char *name, void *arg)
{
    cJSON_AddItemToArray((cJSON *)arg, cJSON_CreateString(name));
}

/* first REM line of a body, as a description */
static void first_rem(const char *body, char *out, size_t len)
{
    out[0] = 0;
    const char *p = body;
    while (*p) {
        while (*p == ' ' || *p == '\t') {
            p++;
        }
        if (!strncasecmp(p, "REM ", 4)) {
            const char *s = p + 4, *e = strchr(s, '\n');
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

static esp_err_t h_scripts(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON *lib = cJSON_AddArrayToObject(o, "library");
    char desc[80];
    for (int i = 0; i < store_lib_count(); i++) {
        const duck_lib_t *s = store_lib_at(i);
        first_rem(s->body, desc, sizeof(desc));
        cJSON *e = cJSON_CreateObject();
        cJSON_AddStringToObject(e, "name", s->name);
        cJSON_AddStringToObject(e, "category", s->category);
        cJSON_AddStringToObject(e, "desc", desc);
        cJSON_AddItemToArray(lib, e);
    }
    cJSON *sd = cJSON_AddArrayToObject(o, "sd");
    cJSON_AddBoolToObject(o, "sdReady", store_sd_ready());
    store_list_sd(sd_cb, sd);
    return send_cjson(req, o);
}

static esp_err_t h_script_get(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    char name[80];
    if (!get_query(req, "name", name, sizeof(name))) {
        return send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"name required\"}");
    }
    char *txt = store_load(name, NULL);
    if (!txt) {
        return send_json(req, "404 Not Found", "{\"ok\":false,\"error\":\"not found\"}");
    }
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "name", name);
    cJSON_AddStringToObject(o, "body", txt);
    free(txt);
    return send_cjson(req, o);
}

static esp_err_t h_script_save(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *j = body_json(req);
    const cJSON *name = j ? cJSON_GetObjectItem(j, "name") : NULL;
    const cJSON *content = j ? cJSON_GetObjectItem(j, "content") : NULL;
    esp_err_t r;
    if (!cJSON_IsString(name) || !cJSON_IsString(content)) {
        r = send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"name and content required\"}");
    } else if (!store_name_ok(name->valuestring)) {
        r = send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"name must end .txt or .duck, no slashes\"}");
    } else if (!store_sd_ready()) {
        r = send_json(req, "409 Conflict", "{\"ok\":false,\"error\":\"insert an SD card to save scripts\"}");
    } else if (!store_save(name->valuestring, content->valuestring)) {
        r = send_json(req, "500 Internal Server Error", "{\"ok\":false,\"error\":\"save failed\"}");
    } else {
        r = send_json(req, "200 OK", "{\"ok\":true}");
    }
    cJSON_Delete(j);
    return r;
}

static esp_err_t h_delete(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *j = body_json(req);
    const cJSON *name = j ? cJSON_GetObjectItem(j, "name") : NULL;
    esp_err_t r;
    if (!cJSON_IsString(name)) {
        r = send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"name required\"}");
    } else {
        bool ok = store_delete(name->valuestring);
        r = send_json(req, ok ? "200 OK" : "500 Internal Server Error",
                      ok ? "{\"ok\":true}" : "{\"ok\":false}");
    }
    cJSON_Delete(j);
    return r;
}

static esp_err_t h_run(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *j = body_json(req);
    const cJSON *name = j ? cJSON_GetObjectItem(j, "name") : NULL;
    const cJSON *cmd = j ? cJSON_GetObjectItem(j, "cmd") : NULL;
    esp_err_t r;
    if (cJSON_IsString(cmd)) {
        bool ok = duck_run_send(cmd->valuestring);
        r = send_json(req, ok ? "200 OK" : "400 Bad Request", ok ? "{\"ok\":true}" : "{\"ok\":false}");
    } else if (cJSON_IsString(name)) {
        r = duck_run_start(name->valuestring)
                ? send_json(req, "200 OK", "{\"ok\":true}")
                : send_json(req, "409 Conflict", "{\"ok\":false,\"error\":\"not found or already running\"}");
    } else {
        r = send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"name or cmd required\"}");
    }
    cJSON_Delete(j);
    return r;
}

static esp_err_t h_stop(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    duck_run_stop();
    return send_json(req, "200 OK", "{\"ok\":true}");
}

static esp_err_t h_send(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *j = body_json(req);
    const cJSON *line = j ? cJSON_GetObjectItem(j, "line") : NULL;
    esp_err_t r;
    if (!cJSON_IsString(line)) {
        r = send_json(req, "400 Bad Request", "{\"ok\":false,\"error\":\"line required\"}");
    } else {
        bool ok = duck_run_send(line->valuestring);
        r = send_json(req, ok ? "200 OK" : "400 Bad Request", ok ? "{\"ok\":true}" : "{\"ok\":false}");
    }
    cJSON_Delete(j);
    return r;
}

static esp_err_t h_log(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    char buf[4096];
    duck_log_text(buf, sizeof(buf));
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "log", buf);
    return send_cjson(req, o);
}

static esp_err_t h_settings_get(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    char s[64];
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cfg_get_str("autorun", s, sizeof(s));
    cJSON_AddStringToObject(o, "autorun", s);
    cJSON_AddBoolToObject(o, "stealth", cfg_get_int("stealth", 0) != 0);
    cJSON_AddBoolToObject(o, "disableLed", cfg_get_int("disable_led", 0) != 0);
    char hex[8];
    snprintf(hex, sizeof(hex), "#%06x", (unsigned)(cfg_get_int("led_color", 0x000028) & 0xFFFFFF));
    cJSON_AddStringToObject(o, "ledColor", hex);
    cJSON_AddNumberToObject(o, "autorunDelayMin", cfg_get_int("ar_dly_min", 0));
    cJSON_AddNumberToObject(o, "autorunDelayMax", cfg_get_int("ar_dly_max", 0));
    cfg_get_str("locale", s, sizeof(s));
    cJSON_AddStringToObject(o, "locale", s[0] ? s : "US");
    cJSON_AddStringToObject(o, "hostname", net_hostname());
    char ssid[64];
    cfg_get_str("wifi_ssid", ssid, sizeof(ssid));
    cJSON_AddStringToObject(o, "wifiSsid", ssid);
    return send_cjson(req, o);
}

/* hex color "#RRGGBB" -> 0xRRGGBB, or -1 */
static int parse_hex_color(const char *s)
{
    if (*s == '#') {
        s++;
    }
    if (strlen(s) != 6) {
        return -1;
    }
    char *end;
    long v = strtol(s, &end, 16);
    return *end ? -1 : (int)v;
}

static esp_err_t h_settings_set(httpd_req_t *req)
{
    if (need_session(req) != ESP_OK) {
        return ESP_OK;
    }
    cJSON *j = body_json(req);
    if (!j) {
        return send_json(req, "400 Bad Request", "{\"ok\":false}");
    }
    const cJSON *v;
    if ((v = cJSON_GetObjectItem(j, "autorun")) && cJSON_IsString(v)) {
        if (v->valuestring[0] == 0 || store_name_ok(v->valuestring)) {
            cfg_set_str("autorun", v->valuestring);
        }
    }
    if ((v = cJSON_GetObjectItem(j, "stealth")) && cJSON_IsBool(v)) {
        cfg_set_int("stealth", cJSON_IsTrue(v) ? 1 : 0);
    }
    if ((v = cJSON_GetObjectItem(j, "disableLed")) && cJSON_IsBool(v)) {
        cfg_set_int("disable_led", cJSON_IsTrue(v) ? 1 : 0);
    }
    if ((v = cJSON_GetObjectItem(j, "ledColor")) && cJSON_IsString(v)) {
        int c = parse_hex_color(v->valuestring);
        if (c >= 0) {
            cfg_set_int("led_color", c);
        }
    }
    if ((v = cJSON_GetObjectItem(j, "autorunDelayMin")) && cJSON_IsNumber(v)) {
        cfg_set_int("ar_dly_min", (int)v->valuedouble);
    }
    if ((v = cJSON_GetObjectItem(j, "autorunDelayMax")) && cJSON_IsNumber(v)) {
        cfg_set_int("ar_dly_max", (int)v->valuedouble);
    }
    if ((v = cJSON_GetObjectItem(j, "locale")) && cJSON_IsString(v)) {
        cfg_set_str("locale", v->valuestring);
    }
    cJSON_Delete(j);
    return send_json(req, "200 OK", "{\"ok\":true}");
}

/* ------------------------------------------------------------ start */

esp_err_t web_start(void)
{
    s_lock = xSemaphoreCreateMutex();
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.max_uri_handlers = 20;
    cfg.lru_purge_enable = true;
    cfg.stack_size = 8192;
    esp_err_t e = httpd_start(&s_httpd, &cfg);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "httpd start failed: %s", esp_err_to_name(e));
        return e;
    }
    const httpd_uri_t uris[] = {
        {.uri = "/", .method = HTTP_GET, .handler = h_index},
        {.uri = "/index.html", .method = HTTP_GET, .handler = h_index},
        {.uri = "/api/login", .method = HTTP_POST, .handler = h_login},
        {.uri = "/api/logout", .method = HTTP_POST, .handler = h_logout},
        {.uri = "/api/password", .method = HTTP_POST, .handler = h_password},
        {.uri = "/api/status", .method = HTTP_GET, .handler = h_status},
        {.uri = "/api/scripts", .method = HTTP_GET, .handler = h_scripts},
        {.uri = "/api/script", .method = HTTP_GET, .handler = h_script_get},
        {.uri = "/api/script", .method = HTTP_POST, .handler = h_script_save},
        {.uri = "/api/delete", .method = HTTP_POST, .handler = h_delete},
        {.uri = "/api/run", .method = HTTP_POST, .handler = h_run},
        {.uri = "/api/stop", .method = HTTP_POST, .handler = h_stop},
        {.uri = "/api/send", .method = HTTP_POST, .handler = h_send},
        {.uri = "/api/log", .method = HTTP_GET, .handler = h_log},
        {.uri = "/api/settings", .method = HTTP_GET, .handler = h_settings_get},
        {.uri = "/api/settings", .method = HTTP_POST, .handler = h_settings_set},
    };
    for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) {
        httpd_register_uri_handler(s_httpd, &uris[i]);
    }
    ESP_LOGI(TAG, "web interface up");
    return ESP_OK;
}
