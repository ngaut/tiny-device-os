/* See wifi.h. SPDX-License-Identifier: Apache-2.0 */
#include "wifi.h"
#include "wifi_retry.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_hal.h"
#include "cJSON.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "nvs.h"

static const char *TAG = "wifi";

#define SEEN_MAX 12
#define AP_IP_STR "192.168.4.1"
#define AP_IP_BYTES 192, 168, 4, 1
#define JOIN_MS 15000                /* an attempt that has no address by then failed */
#define PAGE_CAP 8192

typedef struct { char ssid[33]; char pass[65]; } net_t;
typedef struct { char ssid[33]; int8_t rssi; bool open; } seen_t;
enum { C_EDIT, C_RETRY, C_SET, C_FORGET, C_SETUP_ON, C_SETUP_OFF, C_SCAN, C_ASSOC, C_GOT_IP, C_LOST_IP, C_LOST, C_JARVIS };
typedef struct { int op; int reason; net_t net; } cmd_t;

static QueueHandle_t s_q;
static SemaphoreHandle_t s_mu;       /* guards the next block: read by other tasks */
static net_t s_nets[WIFI_NETS];
static int s_n;
static const char *s_edit_result;
static net_t s_candidate;           /* Wi-Fi task only, until authentication and DHCP succeed */
static seen_t s_seen[SEEN_MAX];
static int s_nseen;
static char s_ssid[33], s_ip[16];    /* the network being joined or joined */
static bool s_connected, s_joining, s_associated, s_missing, s_setup, s_scanning;
static int64_t s_next_try;
static const char *s_problem;
static char s_ap_name[16], s_ap_pass[9];
static char s_jarvis[64] = WIFI_JARVIS_DEFAULT;  /* NVS "jarvis_host" when set (even "") */

/* the task's alone */
static int64_t s_join_until, s_setup_until;
static bool s_scan_requested;
static uint32_t s_backoff_ms;
static int s_scan_best=-1;           /* visible saved candidate across the complete scan */
static esp_netif_t *s_ap_netif, *s_sta_netif;
static httpd_handle_t s_http;
static TaskHandle_t s_dns_task;
static volatile bool s_dns_on;

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }
static bool jarvis_set(const char *host);
static void lock(void) { xSemaphoreTake(s_mu, portMAX_DELAY); }
static void unlock(void) { xSemaphoreGive(s_mu); }

/* ------------------------------------------------------------------ kept networks (NVS) */
static void load(void)
{
    nvs_handle_t h;
    if (nvs_open("badge", NVS_READONLY, &h) != ESP_OK) return;
    size_t len = sizeof s_nets;
    if (nvs_get_blob(h, "wifi_nets", s_nets, &len) == ESP_OK) {
        s_n = (int)(len / sizeof(net_t));
    } else {                                       /* the one network of earlier firmware */
        size_t n = sizeof s_nets[0].ssid;
        if (nvs_get_str(h, "wifi_ssid", s_nets[0].ssid, &n) == ESP_OK && s_nets[0].ssid[0]) {
            n = sizeof s_nets[0].pass;
            if (nvs_get_str(h, "wifi_pass", s_nets[0].pass, &n) != ESP_OK) s_nets[0].pass[0] = 0;
            s_n = 1;
        }
    }
    size_t jn = sizeof s_jarvis;
    if (nvs_get_str(h, "jarvis_host", s_jarvis, &jn) != ESP_OK) snprintf(s_jarvis, sizeof s_jarvis, "%s", WIFI_JARVIS_DEFAULT);
    nvs_close(h);
    for (int i = 0; i < s_n; i++) {                /* (NUL-terminated, whatever was stored) */
        s_nets[i].ssid[32] = s_nets[i].pass[64] = 0;
    }
}

static bool save_nets(const net_t *nets, int count)
{
    nvs_handle_t h;
    if (nvs_open("badge", NVS_READWRITE, &h) != ESP_OK) return false;
    hal_flash_window(200);
    esp_err_t err = count ? nvs_set_blob(h, "wifi_nets", nets, count * sizeof(net_t))
                        : nvs_erase_key(h, "wifi_nets");
    if (err == ESP_OK || (!count && err == ESP_ERR_NVS_NOT_FOUND)) {
        nvs_erase_key(h, "wifi_ssid");
        nvs_erase_key(h, "wifi_pass");
        err = nvs_commit(h);
    }
    hal_flash_window_end();
    nvs_close(h);
    return err == ESP_OK;
}

static bool save(void) { return save_nets(s_nets, s_n); }

static int find(const char *ssid)
{
    for (int i = 0; i < s_n; i++)
        if (!strcmp(s_nets[i].ssid, ssid)) return i;
    return -1;
}

static void drop(int i)
{
    memmove(&s_nets[i], &s_nets[i + 1], (size_t)(s_n - i - 1) * sizeof(net_t));
    s_n--;
    memset(&s_nets[s_n], 0, sizeof(net_t));
}

/* ------------------------------------------------------------------ joining */
static void finish_edit(bool connected)
{
    if (!s_candidate.ssid[0]) return;
    const char *result = "failed";
    int i = find(s_candidate.ssid);
    if (connected && i >= 0 && !strcmp(s_ssid, s_candidate.ssid)) {
        net_t old = s_nets[i];
        lock();
        s_nets[i] = s_candidate;
        unlock();
        if (save()) result = "saved";
        else {
            lock();
            s_nets[i] = old;
            unlock();
            result = "storage";
        }
    }
    memset(&s_candidate, 0, sizeof s_candidate);
    lock();
    s_edit_result = result;
    unlock();
}

static void retry(const char *problem, int reason, bool slow)
{
    finish_edit(false);
    s_backoff_ms = wifi_retry_ms(s_backoff_ms, slow);
    lock();
    s_connected = s_joining = s_associated = false;
    s_ip[0] = 0;
    s_missing = reason == WIFI_REASON_NO_AP_FOUND;
    s_problem = problem;
    s_next_try = now_ms() + s_backoff_ms;
    unlock();
    ESP_LOGW(TAG, "%s (reason %d), retry in %u ms", problem, reason, (unsigned)s_backoff_ms);
}

static void disconnected(int reason)
{
    switch (reason) {
    case WIFI_REASON_NO_AP_FOUND:
        retry("Network out of range", reason, true); break;
    case WIFI_REASON_NO_AP_FOUND_W_COMPATIBLE_SECURITY:
    case WIFI_REASON_NO_AP_FOUND_IN_AUTHMODE_THRESHOLD:
        retry("Wi-Fi security mismatch", reason, true); break;
    case WIFI_REASON_AUTH_FAIL: {
        /* Open networks also exchange authentication frames. Missing a
           reply on a weak signal is not a password failure. */
        int i = find(s_ssid);
        bool secured = i >= 0 && s_nets[i].pass[0];
        retry(secured ? "Wi-Fi sign-in failed" : "Wi-Fi join failed", reason, secured);
        break;
    }
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT:
        retry("Wi-Fi sign-in failed", reason, true); break;
    case WIFI_REASON_BEACON_TIMEOUT:
        retry("Wi-Fi signal lost", reason, false); break;
    default:
        retry(s_connected ? "Wi-Fi dropped" : "Wi-Fi join failed", reason, false); break;
    }
}

static bool scan(void)
{
    wifi_scan_config_t sc = {0};
    lock();
    s_scanning = true;
    unlock();
    if (esp_wifi_scan_start(&sc, true) != ESP_OK) {
        lock();
        s_scanning = false;
        unlock();
        return false;
    }
    uint16_t n = 0;
    esp_err_t err=esp_wifi_scan_get_ap_num(&n);
    wifi_ap_record_t *r=n && err==ESP_OK ? heap_caps_calloc(n,sizeof *r,MALLOC_CAP_SPIRAM) : NULL;
    if (err==ESP_OK && n && !r) err=ESP_ERR_NO_MEM;
    if (err==ESP_OK && n) err=esp_wifi_scan_get_ap_records(&n,r);
    if (err!=ESP_OK) {
        free(r); esp_wifi_clear_ap_list();
        lock(); s_scanning=false; s_scan_best=-1; unlock();
        ESP_LOGW(TAG,"scan results unavailable: %s",esp_err_to_name(err));
        return false;
    }
    seen_t seen[SEEN_MAX];
    int k = 0, best=-1, best_rssi=-1000;
    for (int i = 0; i < n; i++) {
        const char *ssid = (const char *)r[i].ssid;
        if (!ssid[0]) continue;                    /* hidden */
        for (int saved=0;saved<s_n;saved++) {
            if (wifi_saved_visible(s_nets[saved].ssid,s_nets[saved].pass[0]!=0,
                    ssid,r[i].authmode==WIFI_AUTH_OPEN) && r[i].rssi>best_rssi) {
                best=saved; best_rssi=r[i].rssi;
            }
        }
        int j = 0;
        while (j < k && strcmp(seen[j].ssid, ssid)) j++;
        if (j < k) {                               /* the same network, another access point */
            if (r[i].rssi > seen[j].rssi) seen[j].rssi = r[i].rssi;
            continue;
        }
        if (k == SEEN_MAX) continue;
        snprintf(seen[k].ssid, sizeof seen[k].ssid, "%s", ssid);
        seen[k].rssi = r[i].rssi;
        seen[k].open = r[i].authmode == WIFI_AUTH_OPEN;
        k++;
    }
    free(r);
    for (int i = 1; i < k; i++)                    /* strongest first */
        for (int j = i; j > 0 && seen[j].rssi > seen[j - 1].rssi; j--) {
            seen_t t = seen[j];
            seen[j] = seen[j - 1];
            seen[j - 1] = t;
        }
    lock();
    memcpy(s_seen, seen, (size_t)k * sizeof(seen_t));
    s_nseen = k;
    s_scan_best=best;
    s_scanning = false;
    unlock();
    return true;
}

static void join(const net_t *n)
{
    wifi_config_t c = {0};
    memcpy(c.sta.ssid, n->ssid, strlen(n->ssid));
    memcpy(c.sta.password, n->pass, strlen(n->pass));
    c.sta.threshold.authmode = n->pass[0] ? WIFI_AUTH_WPA_PSK : WIFI_AUTH_OPEN;
    c.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    c.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    lock();
    bool busy = s_connected || s_joining;
    s_joining = true;
    s_connected = s_missing = s_associated = false;
    s_problem = NULL;
    s_ip[0] = 0;
    snprintf(s_ssid, sizeof s_ssid, "%s", n->ssid);
    unlock();
    if (busy) esp_wifi_disconnect();               /* (its "lost" comes while s_joining: ignored) */
    esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &c);
    if (err == ESP_OK) err = esp_wifi_connect();
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "join did not start: %s", esp_err_to_name(err));
        retry("Wi-Fi start failed", 0, false);
        return;
    }
    s_join_until = now_ms() + JOIN_MS;
    ESP_LOGI(TAG, "joining %s", n->ssid);
}

/* Never spend a join timeout probing an absent saved SSID. Scan quietly until
   one is visible, including when there is only one saved network. */
static void search(void)
{
    if (!scan()) { retry("Wi-Fi scan failed",0,true); return; }
    lock();
    int best=s_scan_best;
    net_t n = best >= 0 ? s_nets[best] : (net_t){0};
    if (best<0) {
        s_missing=true;
        s_problem="No saved network nearby";
        s_backoff_ms=wifi_search_ms(s_backoff_ms);
        s_next_try=now_ms()+s_backoff_ms;
    }
    unlock();
    if (n.ssid[0]) join(&n);
    else ESP_LOGI(TAG,"No saved network nearby; next scan in %u ms",(unsigned)s_backoff_ms);
}

/* ------------------------------------------------------------------ the setup hotspot: DNS */
/* Every name is the badge (192.168.4.1), for the hotspot's own clients: a phone that joins sees a
   sign-in page and opens it. */
static void dns_task(void *arg)
{
    static uint8_t b[528];
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        int fd = socket(AF_INET, SOCK_DGRAM, 0);
        struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(53), .sin_addr.s_addr = htonl(INADDR_ANY)};
        struct timeval tv = {.tv_sec = 0, .tv_usec = 500000};
        if (fd < 0 || bind(fd, (struct sockaddr *)&a, sizeof a) < 0) {
            ESP_LOGW(TAG, "no DNS for the setup page");
            if (fd >= 0) close(fd);
            continue;
        }
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
        while (s_dns_on) {
            struct sockaddr_in from;
            socklen_t fl = sizeof from;
            int n = recvfrom(fd, b, 512, 0, (struct sockaddr *)&from, &fl);
            const uint8_t *ip = (const uint8_t *)&from.sin_addr.s_addr;
            if (n < 12 || (b[2] & 0x80) || ip[0] != 192 || ip[1] != 168 || ip[2] != 4) continue;
            if ((b[4] << 8 | b[5]) < 1) continue;
            int p = 12;
            while (p < n && b[p] && !(b[p] & 0xC0)) p += b[p] + 1;
            if (p + 5 > n || b[p]) continue;
            p++;
            int qtype = b[p] << 8 | b[p + 1];
            p += 4;                                /* the question's end: the answer follows it */
            b[2] = 0x84 | (b[2] & 0x01);           /* a response, authoritative (recursion as asked) */
            b[3] = 0x80;
            b[4] = 0, b[5] = 1, b[6] = 0, b[7] = qtype == 1;
            memset(b + 8, 0, 4);
            if (qtype == 1) {                      /* A: the badge */
                const uint8_t ans[] = {0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 30, 0, 4, AP_IP_BYTES};
                memcpy(b + p, ans, sizeof ans);
                p += sizeof ans;
            }
            sendto(fd, b, p, 0, (struct sockaddr *)&from, fl);
        }
        close(fd);
    }
}

/* ------------------------------------------------------------------ the setup hotspot: the page */
typedef struct { char *b; size_t n, cap; } out_t;

static void put(out_t *o, const char *s)
{
    size_t l = strlen(s);
    if (o->n + l + 1 > o->cap) return;
    memcpy(o->b + o->n, s, l + 1);
    o->n += l;
}

static void put_esc(out_t *o, const char *s)
{
    for (; *s; s++) {
        char one[2] = {*s, 0};
        put(o, *s == '&' ? "&amp;" : *s == '<' ? "&lt;" : *s == '>' ? "&gt;" : *s == '"' ? "&quot;"
                 : *s == '\'' ? "&#39;" : one);
    }
}

static bool from_hotspot(httpd_req_t *r)          /* the hotspot's side, never the home network's */
{
    struct sockaddr_storage a;
    socklen_t l = sizeof a;
    if (getsockname(httpd_req_to_sockfd(r), (struct sockaddr *)&a, &l) != 0) return false;
    const uint8_t want[4] = {AP_IP_BYTES};
    if (a.ss_family == AF_INET) return !memcmp(&((struct sockaddr_in *)&a)->sin_addr.s_addr, want, 4);
#if CONFIG_LWIP_IPV6
    if (a.ss_family == AF_INET6) return !memcmp((const uint8_t *)&((struct sockaddr_in6 *)&a)->sin6_addr + 12, want, 4);
#endif
    return false;
}

static const char HEAD[] =
    "<!doctype html><html><head><meta charset=utf-8>"
    "<meta name=viewport content='width=device-width,initial-scale=1'><title>Badge Wi-Fi</title><style>"
    "body{font:17px -apple-system,system-ui,sans-serif;margin:0 auto;max-width:440px;padding:16px;"
    "background:#101114;color:#eee}h1{font-size:24px}h2{font-size:18px;margin-top:28px}"
    "input,button{font:inherit;width:100%;box-sizing:border-box;padding:12px;margin:4px 0;"
    "border-radius:10px;border:1px solid #444;background:#1c1d22;color:#eee}"
    "button.go{background:#35c7e8;color:#000;border:0}button.n{text-align:left}"
    ".m{color:#999;font-size:14px}.r{display:flex;gap:8px;align-items:center}.r span{flex:1}"
    ".r button{width:auto}</style></head><body><h1>Badge Wi-Fi</h1>";

static esp_err_t send_page(httpd_req_t *r, void (*body)(out_t *, void *), void *arg)
{
    out_t o = {heap_caps_malloc(PAGE_CAP, MALLOC_CAP_SPIRAM), 0, PAGE_CAP};
    if (!o.b) return httpd_resp_send_500(r);
    o.b[0] = 0;
    put(&o, HEAD);
    body(&o, arg);
    put(&o, "</body></html>");
    httpd_resp_set_type(r, "text/html");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    esp_err_t e = httpd_resp_send(r, o.b, (ssize_t)o.n);
    free(o.b);
    return e;
}

static void home_body(out_t *o, void *arg)
{
    lock();
    seen_t seen[SEEN_MAX];
    net_t nets[WIFI_NETS];
    int nseen = s_nseen, n = s_n;
    memcpy(seen, s_seen, sizeof seen);
    for (int i = 0; i < n; i++) snprintf(nets[i].ssid, sizeof nets[i].ssid, "%s", s_nets[i].ssid);
    char ssid[33], jarvis[64];
    snprintf(ssid, sizeof ssid, "%s", s_ssid);
    snprintf(jarvis, sizeof jarvis, "%s", s_jarvis);
    bool connected = s_connected, joining = s_joining;
    unlock();

    put(o, "<p class=m>");
    if (connected || joining) {
        put(o, connected ? "Connected to " : "Joining ");
        put_esc(o, ssid);
    } else {
        put(o, "Not on a network");
    }
    put(o, "</p><h2>Add a network</h2><form method=post action=/join>"
           "<input name=ssid id=s placeholder='Network name' required maxlength=32 autocapitalize=off "
           "autocorrect=off><input name=pass id=p type=password placeholder='Password (empty if open)' "
           "maxlength=64><button class=go>Join</button></form>");
    put(o, "<p class=m>Nearby (2.4 GHz). Tap one:</p>");
    for (int i = 0; i < nseen; i++) {
        put(o, "<button class=n type=button onclick='s.value=this.dataset.s;p.focus()' data-s=\"");
        put_esc(o, seen[i].ssid);
        put(o, "\">");
        put_esc(o, seen[i].ssid);
        put(o, seen[i].rssi > -60 ? " <span class=m>strong" : seen[i].rssi > -72 ? " <span class=m>good"
                                                                                : " <span class=m>weak");
        put(o, seen[i].open ? ", open</span></button>" : "</span></button>");
    }
    if (!nseen) put(o, "<p class=m>None heard yet.</p>");
    put(o, "<form method=post action=/scan><button>Look again</button></form><h2>Kept on the badge</h2>");
    for (int i = 0; i < n; i++) {
        put(o, "<form class=r method=post action=/forget><span>");
        put_esc(o, nets[i].ssid);
        put(o, "</span><input type=hidden name=ssid value=\"");
        put_esc(o, nets[i].ssid);
        put(o, "\"><button>Forget</button></form>");
    }
    if (!n) put(o, "<p class=m>None yet.</p>");
    put(o, "<p class=m>The badge joins the strongest of these it can hear. Up to five are kept; a new "
           "one replaces the oldest.</p><h2>Jarvis</h2><form method=post action=/jarvis>"
           "<input name=host placeholder='Empty: the Jarvis on this network' maxlength=63 autocapitalize=off "
           "autocorrect=off value=\"");
    put_esc(o, jarvis);
    put(o, "\"><button>Save</button></form><p class=m>The badge reaches this Jarvis over the internet "
           "over Wi-Fi even with USB connected. Clear this address to use USB or local discovery.</p>");
}

static void said_body(out_t *o, void *arg)
{
    put(o, "<p>");
    put(o, (const char *)arg);
    put(o, "</p><p><a href=/ style='color:#35c7e8'>Back</a></p>");
}

static esp_err_t h_home(httpd_req_t *r)
{
    if (!from_hotspot(r)) return httpd_resp_send_404(r);
    return send_page(r, home_body, NULL);
}

static bool form_get(const char *body, const char *key, char *out, size_t n)
{
    size_t kl = strlen(key);
    for (const char *p = body; p && *p;) {
        if (!strncmp(p, key, kl) && p[kl] == '=') {
            p += kl + 1;
            size_t o = 0;
            while (*p && *p != '&') {
                char ch = *p++;
                if (ch == '+') {
                    ch = ' ';
                } else if (ch == '%' && isxdigit((unsigned char)p[0]) && isxdigit((unsigned char)p[1])) {
                    char hex[3] = {p[0], p[1], 0};
                    ch = (char)strtol(hex, NULL, 16);
                    p += 2;
                }
                if (o + 1 >= n) return false;
                out[o++] = ch;
            }
            out[o] = 0;
            return true;
        }
        p = strchr(p, '&');
        if (p) p++;
    }
    return false;
}

static bool read_form(httpd_req_t *r, char *body, size_t cap)
{
    if (r->content_len >= cap) return false;
    size_t got = 0;
    while (got < r->content_len) {
        int k = httpd_req_recv(r, body + got, r->content_len - got);
        if (k <= 0) return false;
        got += (size_t)k;
    }
    body[got] = 0;
    return true;
}

static esp_err_t h_join(httpd_req_t *r)
{
    if (!from_hotspot(r)) return httpd_resp_send_404(r);
    char body[400];
    net_t n = {0};
    if (!read_form(r, body, sizeof body) || !form_get(body, "ssid", n.ssid, sizeof n.ssid) || !n.ssid[0]) {
        return send_page(r, said_body, "The network name is missing or longer than 32 bytes.");
    }
    if (!form_get(body, "pass", n.pass, sizeof n.pass)) n.pass[0] = 0;
    if (n.pass[0] && strlen(n.pass) < 8) {
        return send_page(r, said_body, "A Wi-Fi password has 8 to 64 characters.");
    }
    if (!wifi_set(n.ssid, n.pass)) return send_page(r, said_body, "The badge is busy. Try again.");
    return send_page(r, said_body, "Kept. The badge is joining it now; its screen says when it is "
                                   "connected (this phone may drop off the badge's hotspot meanwhile).");
}

static esp_err_t h_forget(httpd_req_t *r)
{
    if (!from_hotspot(r)) return httpd_resp_send_404(r);
    char body[200], ssid[33];
    if (read_form(r, body, sizeof body) && form_get(body, "ssid", ssid, sizeof ssid)) wifi_forget(ssid);
    vTaskDelay(pdMS_TO_TICKS(300));                /* (the task has saved it by then) */
    return h_home(r);
}

static esp_err_t h_jarvis(httpd_req_t *r)
{
    if (!from_hotspot(r)) return httpd_resp_send_404(r);
    char body[200], host[64] = "";
    if (!read_form(r, body, sizeof body) || !form_get(body, "host", host, sizeof host)) {
        return send_page(r, said_body, "The address is longer than 63 characters.");
    }
    for (char *p = host; *p; p++) {
        *p = (char)tolower((unsigned char)*p);
        if (!isalnum((unsigned char)*p) && *p != '.' && *p != '-') {
            return send_page(r, said_body, "An address is a host name only, like jarvis-badge.vercel.app.");
        }
    }
    if (!jarvis_set(host)) return send_page(r, said_body, "The badge is busy. Try again.");
    return send_page(r, said_body, host[0] ? "Saved. The badge uses it from its next connection."
                                           : "Saved: the badge looks for Jarvis on its network.");
}

static esp_err_t h_scan(httpd_req_t *r)
{
    if (!from_hotspot(r)) return httpd_resp_send_404(r);
    cmd_t c = {.op = C_SCAN};
    xQueueSend(s_q, &c, 0);
    httpd_resp_set_type(r, "text/html");
    return httpd_resp_sendstr(r, "<!doctype html><meta http-equiv=refresh content='4;url=/'>"
                                 "<meta name=viewport content='width=device-width'>"
                                 "<body style='font:17px system-ui;background:#101114;color:#eee;padding:16px'>"
                                 "Listening for networks...");
}

static void http_start(void)
{
    if (s_http) return;
    httpd_config_t c = HTTPD_DEFAULT_CONFIG();
    c.task_caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
    c.stack_size = 6144;
    c.max_open_sockets = 3;
    c.lru_purge_enable = true;
    c.max_uri_handlers = 5;
    c.uri_match_fn = httpd_uri_match_wildcard;
    if (httpd_start(&s_http, &c) != ESP_OK) {
        ESP_LOGW(TAG, "no setup page");
        s_http = NULL;
        return;
    }
    const httpd_uri_t u[] = {
        {.uri = "/join", .method = HTTP_POST, .handler = h_join},
        {.uri = "/forget", .method = HTTP_POST, .handler = h_forget},
        {.uri = "/scan", .method = HTTP_POST, .handler = h_scan},
        {.uri = "/jarvis", .method = HTTP_POST, .handler = h_jarvis},
        {.uri = "/*", .method = HTTP_GET, .handler = h_home},   /* any address: the sign-in page */
    };
    for (size_t i = 0; i < sizeof u / sizeof u[0]; i++) httpd_register_uri_handler(s_http, &u[i]);
}

/* ------------------------------------------------------------------ the setup hotspot */
static void setup_on(void)
{
    s_setup_until = now_ms() + WIFI_SETUP_MS;
    if (s_setup) return;
    if (!s_ap_netif) s_ap_netif = esp_netif_create_default_wifi_ap();
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP);
    char name[16], pass[9];
    snprintf(name, sizeof name, "Badge-%02X%02X", mac[4], mac[5]);
    for (int i = 0; i < 8; i++) pass[i] = (char)('0' + esp_random() % 10);
    pass[8] = 0;
    if (!s_joining) scan();                        /* the page's list (the hotspot shares the radio) */
    esp_wifi_set_mode(WIFI_MODE_APSTA);
    wifi_config_t ap = {0};
    memcpy(ap.ap.ssid, name, strlen(name));
    ap.ap.ssid_len = (uint8_t)strlen(name);
    memcpy(ap.ap.password, pass, 8);
    ap.ap.channel = 1;                             /* (joined to a network: its channel instead) */
    ap.ap.max_connection = 2;
    ap.ap.authmode = WIFI_AUTH_WPA2_PSK;
    esp_wifi_set_config(WIFI_IF_AP, &ap);
    if (!s_dns_task) {
        xTaskCreateWithCaps(dns_task, "dns", 3072, NULL, 3, &s_dns_task, MALLOC_CAP_SPIRAM);
    }
    s_dns_on = true;
    if (s_dns_task) xTaskNotifyGive(s_dns_task);
    http_start();
    lock();
    s_setup = true;
    memcpy(s_ap_name, name, sizeof name);
    memcpy(s_ap_pass, pass, sizeof pass);
    unlock();
    ESP_LOGI(TAG, "setup hotspot %s (internal RAM free %u)", name,
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
}

static void setup_off(void)
{
    if (!s_setup) return;
    if (s_http) httpd_stop(s_http);
    s_http = NULL;
    s_dns_on = false;
    esp_wifi_set_mode(WIFI_MODE_STA);
    lock();
    s_setup = false;
    memset(s_ap_pass, 0, sizeof s_ap_pass);
    s_next_try = 0;
    unlock();
    ESP_LOGI(TAG, "setup hotspot off");
}

/* ------------------------------------------------------------------ the task */
static void handle(const cmd_t *c)
{
    switch (c->op) {
    case C_RETRY:
        ESP_LOGI(TAG, "Manual connection retry");
        lock();
        s_next_try = s_backoff_ms = 0;
        unlock();
        break;
    case C_EDIT:
        s_candidate = c->net;
        if (find(s_candidate.ssid) < 0) finish_edit(false);
        else join(&s_candidate);
        break;
    case C_SET: {
        bool was_editing=s_candidate.ssid[0]!=0;
        finish_edit(false);
        if (!c->net.ssid[0]) {                     /* forget them all */
            lock();
            s_n = 0;
            memset(s_nets, 0, sizeof s_nets);
            s_ssid[0] = 0;
            bool busy = s_connected || s_joining;
            s_joining = s_connected = false;
            unlock();
            save();
            if (busy) esp_wifi_disconnect();
            ESP_LOGI(TAG, "every network forgotten");
            break;
        }
        net_t n = c->net;
        lock();
        int i = find(n.ssid);
        if (i >= 0 && !n.pass[0]) n = s_nets[i];    /* a kept network, chosen again: its own password */
        /* Choosing an unchanged current network is idempotent. In particular,
           a USB retry must not tear down an established TLS handshake. */
        bool retain = !was_editing && i >= 0 && wifi_reuse_connection(s_connected || s_joining,
            s_ssid,s_nets[i].pass,n.ssid,n.pass);
        if (retain && i==0) { unlock(); break; }
        if (i >= 0) drop(i);
        if (s_n == WIFI_NETS) drop(WIFI_NETS - 1);  /* the oldest goes */
        memmove(&s_nets[1], &s_nets[0], (size_t)s_n * sizeof(net_t));
        s_nets[0] = n;
        s_problem = NULL;
        s_n++;
        unlock();
        save();
        s_backoff_ms = 0;
        if (!retain) join(&n);
        break;
    }
    case C_FORGET: {
        if (!strcmp(s_candidate.ssid, c->net.ssid)) finish_edit(false);
        int i = find(c->net.ssid);
        if (i < 0) break;
        /* Publish removal only after storage succeeds. This task owns all edits. */
        static net_t remaining[WIFI_NETS];
        for (int k = 0, j = 0; k < s_n; k++) if (k != i) remaining[j++] = s_nets[k];
        bool saved = save_nets(remaining, s_n - 1);
        memset(remaining, 0, sizeof remaining);
        if (!saved) break;
        lock();
        drop(i);
        s_next_try = 0;
        s_problem = NULL;
        bool current = !strcmp(s_ssid, c->net.ssid) && (s_connected || s_joining);
        if (current) s_joining = s_connected = false;
        unlock();
        if (current) esp_wifi_disconnect();
        s_backoff_ms = 0;
        ESP_LOGI(TAG, "forgot %s", c->net.ssid);
        break;
    }
    case C_JARVIS: {
        nvs_handle_t h;
        lock();
        snprintf(s_jarvis, sizeof s_jarvis, "%.63s", c->net.ssid[0] ? c->net.pass : "");
        unlock();
        if (nvs_open("badge", NVS_READWRITE, &h) == ESP_OK) {
            hal_flash_window(200);
            nvs_set_str(h, "jarvis_host", s_jarvis);
            nvs_commit(h);
            hal_flash_window_end();
            nvs_close(h);
        }
        ESP_LOGI(TAG, "Jarvis: %s", s_jarvis[0] ? s_jarvis : "this network's");
        break;
    }
    case C_SETUP_ON: setup_on(); break;
    case C_SETUP_OFF: setup_off(); break;
    case C_SCAN:
        s_scan_requested = true;                   /* service even if requested during a join */
        break;
    case C_ASSOC:
        if (s_joining && !strcmp(s_ssid, c->net.ssid)) {
            lock();
            s_associated = true;
            unlock();
        }
        break;
    case C_GOT_IP:
        if ((!s_joining && !s_connected) || !esp_netif_is_netif_up(s_sta_netif)) break;
        if (s_candidate.ssid[0] && !s_associated) break;
        finish_edit(true);
        lock();
        s_connected = true;
        s_joining = s_missing = false;
        s_problem = NULL;
        s_next_try = 0;
        snprintf(s_ip, sizeof s_ip, "%.15s", c->net.pass);
        unlock();
        s_backoff_ms = 0;
        ESP_LOGI(TAG, "connected to %s, %s", s_ssid, c->net.pass);
        break;
    case C_LOST_IP:
        if (s_connected && !wifi_ready()) {
            esp_wifi_disconnect();
            retry("Wi-Fi address lost", 0, false);
        }
        break;
    case C_LOST:
        if (s_joining && c->reason == WIFI_REASON_ASSOC_LEAVE) break;  /* switching networks */
        if (c->net.ssid[0] && strcmp(s_ssid, c->net.ssid)) break;
        if (s_joining || s_connected) disconnected(c->reason);
        break;
    }
}

static void task(void *arg)
{
    for (;;) {
        cmd_t c;
        bool idle = !s_connected && !s_joining && s_n && !s_setup;
        uint32_t wait = idle ? wifi_idle_wait_ms(now_ms(), s_next_try) : 500;
        TickType_t ticks = pdMS_TO_TICKS(wait);
        if (xQueueReceive(s_q, &c, wait && !ticks ? 1 : ticks) == pdTRUE) handle(&c);
        int64_t now = now_ms();
        if (s_setup && now > s_setup_until) setup_off();
        if (s_joining && now > s_join_until) {
            esp_wifi_disconnect();
            retry(s_associated ? "No IP address" : "Wi-Fi join timed out", 0, false);
        }
        if (s_scan_requested && !s_joining) {
            s_scan_requested = false;
            scan();
        }
        if (!s_connected && !s_joining && s_n && !s_setup && now_ms() >= s_next_try) search();
    }
}

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    cmd_t c = {.op = -1};
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        c.op = C_LOST;
        const wifi_event_sta_disconnected_t *e = data;
        c.reason = e->reason;
        memcpy(c.net.ssid, e->ssid, e->ssid_len);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_CONNECTED) {
        const wifi_event_sta_connected_t *e = data;
        c.op = C_ASSOC;
        memcpy(c.net.ssid, e->ssid, e->ssid_len);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_LOST_IP) {
        c.op = C_LOST_IP;
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *e = data;
        if (!e->ip_info.ip.addr) return;
        c.op = C_GOT_IP;
        snprintf(c.net.pass, sizeof c.net.pass, IPSTR, IP2STR(&e->ip_info.ip));
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_AP_STACONNECTED) {
        ESP_LOGI(TAG, "a phone joined the setup hotspot");
    }
    if (c.op >= 0) xQueueSend(s_q, &c, 0);
}

/* ------------------------------------------------------------------ the calls */
void wifi_start(void)
{
    if (s_q) return;
    hal_nvs_ensure();
    s_mu = xSemaphoreCreateMutex();
    s_q = xQueueCreate(6, sizeof(cmd_t));
    esp_netif_init();
    esp_event_loop_create_default();
    s_sta_netif = esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    if (!s_mu || !s_q || esp_wifi_init(&cfg) != ESP_OK) {
        ESP_LOGE(TAG, "no Wi-Fi");
        return;
    }
    esp_wifi_set_storage(WIFI_STORAGE_RAM);           /* the networks live in our own NVS key */
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_LOST_IP, on_event, NULL);
    esp_wifi_set_mode(WIFI_MODE_STA);
    load();
    esp_wifi_start();
    /* Keep the PHY/driver's configured, country-limited transmit ceiling.
       An arbitrary 15 dBm override reduced the margin on weak public Wi-Fi. */
    if (xTaskCreate(task, "wifi", 4096, NULL, 4, NULL) != pdPASS) ESP_LOGE(TAG, "no Wi-Fi task");
    if (s_n) ESP_LOGI(TAG, "%d network%s kept", s_n, s_n == 1 ? "" : "s");
    else ESP_LOGI(TAG, "no network kept (set one from Jarvis, or the badge's setup hotspot)");
}

/* Association alone is too early for DNS/TLS. A down interface can
   retain its last IP, so check both the event state and the live netif. */
bool wifi_ready(void)
{
    if (!s_mu || !s_sta_netif) return false;
    lock();
    bool got_ip = s_connected;
    unlock();
    esp_netif_ip_info_t ip;
    return got_ip && esp_netif_is_netif_up(s_sta_netif)
           && esp_netif_get_ip_info(s_sta_netif, &ip) == ESP_OK && ip.ip.addr != 0;
}

bool wifi_set(const char *ssid, const char *pass)
{
    if (!s_q || !ssid || strlen(ssid) > 32 || (pass && strlen(pass) > 64)) return false;
    cmd_t c = {.op = C_SET};
    snprintf(c.net.ssid, sizeof c.net.ssid, "%s", ssid);
    snprintf(c.net.pass, sizeof c.net.pass, "%s", pass ? pass : "");
    return xQueueSend(s_q, &c, pdMS_TO_TICKS(100)) == pdTRUE;
}

bool wifi_retry_now(void)
{
    cmd_t c = {.op = C_RETRY};
    return s_q && xQueueSend(s_q, &c, 0) == pdTRUE;
}

bool wifi_edit(const char *ssid, const char *pass)
{
    if (!s_q || !ssid || !ssid[0] || strlen(ssid) > 32 ||
        !pass || strlen(pass) < 8 || strlen(pass) > 64) return false;
    cmd_t c = {.op = C_EDIT};
    snprintf(c.net.ssid, sizeof c.net.ssid, "%s", ssid);
    snprintf(c.net.pass, sizeof c.net.pass, "%s", pass);
    lock();
    bool ok = find(ssid) >= 0 && (!s_edit_result || strcmp(s_edit_result, "pending")) &&
              xQueueSend(s_q, &c, 0) == pdTRUE;
    if (ok) s_edit_result = "pending";
    unlock();
    return ok;
}

bool wifi_forget(const char *ssid)
{
    if (!s_q || !ssid || !ssid[0] || strlen(ssid) > 32) return false;
    cmd_t c = {.op = C_FORGET};
    snprintf(c.net.ssid, sizeof c.net.ssid, "%s", ssid);
    return xQueueSend(s_q, &c, pdMS_TO_TICKS(100)) == pdTRUE;
}

void wifi_jarvis(char *host, size_t n)
{
    if (!n) return;
    host[0] = 0;
    if (!s_mu) return;
    lock();
    snprintf(host, n, "%s", s_jarvis);
    unlock();
}

static bool jarvis_set(const char *host)          /* (from the page) */
{
    cmd_t c = {.op = C_JARVIS};
    c.net.ssid[0] = 1;                             /* (set: host may be "") */
    snprintf(c.net.pass, sizeof c.net.pass, "%s", host);
    return xQueueSend(s_q, &c, pdMS_TO_TICKS(100)) == pdTRUE;
}

/* The same rule as the setup page: a host name only. The enrolled Mac's USB channel can
   already replace the whole UI, so it may also point the badge at a local Jarvis and back. */
bool wifi_set_jarvis(const char *host)
{
    char h[64];
    size_t i = 0;
    if (!s_q || !host || strlen(host) >= sizeof h) return false;
    for (; host[i]; i++) {
        h[i] = (char)tolower((unsigned char)host[i]);
        if (!isalnum((unsigned char)h[i]) && h[i] != '.' && h[i] != '-') return false;
    }
    h[i] = 0;
    return jarvis_set(h);
}

void wifi_scan(void)
{
    if (!s_q) return;
    cmd_t c = {.op = C_SCAN};
    xQueueSend(s_q, &c, 0);
}

void wifi_setup(bool on)
{
    if (!s_q) return;
    cmd_t c = {.op = on ? C_SETUP_ON : C_SETUP_OFF};
    xQueueSend(s_q, &c, pdMS_TO_TICKS(100));
}

static size_t state_json(char *out, size_t n, bool details, bool secret)
{
    if (!n) return 0;
    out[0] = 0;
    if (!s_mu) return 0;
    cJSON *j = cJSON_CreateObject();
    if (!j) return 0;
    lock();
    const char *st = !s_n && !s_connected && !s_joining ? "off" : s_connected ? "connected"
                     : s_joining ? "joining" : s_missing ? "not here" : "searching";
    cJSON_AddStringToObject(j, "status", st);
    if (s_connected || s_joining) cJSON_AddStringToObject(j, "ssid", s_ssid);
    if (s_connected) cJSON_AddStringToObject(j, "ip", s_ip);
    cJSON *nets = cJSON_AddArrayToObject(j, "networks");
    for (int i = 0; i < s_n; i++) cJSON_AddItemToArray(nets, cJSON_CreateString(s_nets[i].ssid));
    cJSON_AddStringToObject(j, "jarvis", s_jarvis);
    if (details) {                                 /* scan/retry diagnostics contain no credentials */
        wifi_ap_record_t ap;
        if ((s_associated || s_connected) && esp_wifi_sta_get_ap_info(&ap)==ESP_OK) {
            cJSON_AddNumberToObject(j,"rssi",ap.rssi);
            cJSON_AddNumberToObject(j,"channel",ap.primary);
            char bssid[18];
            snprintf(bssid,sizeof bssid,"%02x:%02x:%02x:%02x:%02x:%02x",
                ap.bssid[0],ap.bssid[1],ap.bssid[2],ap.bssid[3],ap.bssid[4],ap.bssid[5]);
            cJSON_AddStringToObject(j,"bssid",bssid);
        }
        int8_t power;
        if (esp_wifi_get_max_tx_power(&power)==ESP_OK) cJSON_AddNumberToObject(j,"tx_power_dbm",power/4.0);
        if (s_edit_result) cJSON_AddStringToObject(j, "edit", s_edit_result);
        if (s_joining && s_associated) cJSON_AddBoolToObject(j, "waiting_ip", true);
        if (!s_connected && s_n && s_problem) {
            cJSON_AddStringToObject(j, "problem", s_problem);
            int64_t left = s_next_try - now_ms();
            if (!s_joining && !s_setup && left > 0) cJSON_AddNumberToObject(j, "retry_ms", left);
        }
        cJSON_AddBoolToObject(j, "scanning", s_scanning);
        cJSON *near = cJSON_AddArrayToObject(j, "nearby");
        for (int i = 0; i < s_nseen; i++) {
            cJSON *e = cJSON_CreateObject();
            cJSON_AddStringToObject(e, "ssid", s_seen[i].ssid);
            cJSON_AddNumberToObject(e, "rssi", s_seen[i].rssi);
            cJSON_AddBoolToObject(e, "open", s_seen[i].open);
            cJSON_AddItemToArray(near, e);
        }
    }
    if (s_setup) {
        cJSON *s = cJSON_AddObjectToObject(j, "setup");
        cJSON_AddStringToObject(s, "name", s_ap_name);
        if (secret) cJSON_AddStringToObject(s, "password", s_ap_pass);
        cJSON_AddStringToObject(s, "url", "http://" AP_IP_STR);
    }
    unlock();
    bool ok = cJSON_PrintPreallocated(j, out, (int)n, false);
    cJSON_Delete(j);
    if (!ok) out[0] = 0;
    return strlen(out);
}

size_t wifi_state_json(char *out, size_t n, bool secret)
{
    return state_json(out,n,secret,secret);
}

size_t wifi_debug_state_json(char *out, size_t n)
{
    return state_json(out,n,true,false);
}
