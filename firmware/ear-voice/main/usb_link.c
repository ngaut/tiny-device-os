/*
 * The USB link to Jarvis (jv_port.h jv_usb_*): Jarvis's connection carried over the badge's USB
 * serial port (USB-Serial-JTAG) when the badge is plugged into the Mac running the USB bridge
 * (scripts/usb_bridge.py, 27-usb-badge.command), for places without a 2.4 GHz Wi-Fi network.
 *
 * SLIP/CRC K (start) and E (continuation) packets carry mutual TLS.
 * All application frames, including the Cloud tunnel and logs, are encrypted.
 * See usb_owner.c and scripts/usb_secure.py.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "usb_link.h"
#include "usb_owner.h"
#include "usb_debug.h"
#include "app_catalog.h"
#include "lua_runtime.h"
#include "system_ui.h"
#include <stdlib.h>

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/stream_buffer.h"
#include "freertos/task.h"
#include "hal/usb_serial_jtag_ll.h"

#include "jv_port.h"
#include "driver/usb_serial_jtag.h"
#include "esp_rom_sys.h"
#if CONFIG_ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG || CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG || !CONFIG_ESP_SYSTEM_PANIC_SILENT_REBOOT
#error "USB owner authentication requires USB console and crash output disabled"
#endif

static const char *TAG = "usb_link";

#define DATA_MAX 1024                /* data bytes in one frame */
#define HEAD 4                       /* 'J', type, connection id, number */
#define FRAME_MAX (HEAD + DATA_MAX + 2)
#define RX_BYTES (32 * 1024)         /* from Jarvis, waiting for the network task (PSRAM) */
#define HELLO_FRESH_US 2000000       /* the bridge says hello twice a second */
#define TX_STALL_US 200000           /* the host takes nothing for this long: the bridge is gone */
#define TX_SPIN_US 1000              /* wait this long busily for the host, then sleep a tick at a time */
#define TX_FRAME_US 1000000          /* a frame still not out after this: give up (the link closes) */
#define TX_STEP_US 20000             /* a longer gap between two looks was the badge held up, not the host */
/* USB counts as unplugged after this long without the host's 1 ms frames. ESP-IDF's flag turns false
   after one 10 ms tick without one (its 3 ms tolerance is 0 ticks at 100 Hz, and ticks a flash write
   held up are counted at once), and the badge ended its session on one such look: about 6 s after
   the link woke, the first install's answer never came (4 in 5). */
#define UNPLUGGED_US 500000

enum { ST_CLOSED, ST_OPENING, ST_OPEN, ST_GONE };

static SemaphoreHandle_t s_tx;       /* frames and log lines, one at a time */
typedef struct {
    uint32_t generation;
    uint16_t length;
    char text[384];
} usb_log_line_t;
static QueueHandle_t s_logs;
static TaskHandle_t s_log_task;
static StreamBufferHandle_t s_rx;
static volatile int64_t s_hello_us = -HELLO_FRESH_US;
static portMUX_TYPE s_route_lock = portMUX_INITIALIZER_UNLOCKED;
static char s_cloud_host[64];          /* the Mac relays to this Cloud host (hello "tls:<host>") */
static bool s_local;                   /* and to its own Jarvis (hello "local") */
static volatile int s_state = ST_CLOSED;
static volatile uint8_t s_cid;       /* the current connection's id (1..255) */
static const char *volatile s_why;   /* why the connection ended (logged once by the network task) */
static uint8_t s_tx_seq, s_rx_seq;   /* the next data frame's number, each way */

/* the frame being received (console task) */
static uint8_t s_in[FRAME_MAX];
static size_t s_in_len;
static bool s_in_esc, s_in_over;

/* the frame being sent (under s_tx) */
static uint8_t s_out[2 * FRAME_MAX + 2];
static uint8_t wire_id[2]; /* stale byte filter only. TLS authenticates the stream. */

static uint16_t crc16_more(uint16_t c, const uint8_t *p, size_t n)
{
    while (n--) {
        c ^= (uint16_t)(*p++) << 8;
        for (int i = 0; i < 8; i++) {
            c = (c & 0x8000) ? (uint16_t)((c << 1) ^ 0x1021) : (uint16_t)(c << 1);
        }
    }
    return c;
}

static uint16_t crc16(const uint8_t *p, size_t n) { return crc16_more(0xFFFF, p, n); }

/* ------------------------------------------------------------------ sending */
/* Why the last session's write gave up, told when the next one starts (owner_changed). */
static int64_t s_gave_up_waited, s_gave_up_held;

/* Bytes to the USB FIFO (64 bytes, the host takes a packet about every millisecond). While the host
   is slow the sender sleeps instead of spinning (a spin with a trickle of progress would hold the CPU
   until the task watchdog fires), and a frame that takes over a second is given up. The host's stall
   is the time this loop waited for it, not the wall clock: a flash write (an app committed, a library
   kept) freezes the badge's tasks, and a write caught in one would read as a host that took nothing
   for 200 ms and end the session. When a write does end one, the next session logs why. */
static bool fifo_write(const uint8_t *p, size_t n)
{
    int64_t prev = esp_timer_get_time(), stalled = 0, spent = 0, held = 0;
    while (n) {
        int64_t now = esp_timer_get_time(), step = now - prev;
        prev = now;
        if (step > TX_STEP_US) { held += step - TX_STEP_US; step = TX_STEP_US; }
        spent += step;
        if (usb_serial_jtag_ll_txfifo_writable()) {
            uint32_t w = usb_serial_jtag_ll_write_txfifo(p, n);
            p += w;
            n -= w;
            stalled = 0;
            if (n) usb_serial_jtag_ll_txfifo_flush();
            continue;
        }
        usb_serial_jtag_ll_txfifo_flush();
        stalled += step;
        if (stalled > TX_STALL_US || spent > TX_FRAME_US) {
            s_gave_up_waited = stalled, s_gave_up_held = held;
            return false;
        }
        if (stalled < TX_SPIN_US) {
            esp_rom_delay_us(30);             /* usually the host takes the packet within microseconds */
        } else {
            vTaskDelay(1);                    /* slow host: let the other tasks (and idle) run */
        }
    }
    usb_serial_jtag_ll_txfifo_flush();
    return true;
}

static bool wire_packet(const uint8_t *data, size_t len)
{
    if (!s_tx || len > DATA_MAX) {
        return false;
    }
    uint8_t head[HEAD] = {'J','E',wire_id[0],wire_id[1]};
    uint16_t crc = crc16_more(crc16(head, HEAD), data, len);
    uint8_t tail[2] = {(uint8_t)(crc >> 8), (uint8_t)crc};
    size_t o = 0;
    s_out[o++] = 0xC0;
    const uint8_t *parts[3] = {head, data, tail};
    size_t lens[3] = {HEAD, len, 2};
    for (int k = 0; k < 3; k++) {
        for (size_t i = 0; i < lens[k]; i++) {
            uint8_t b = parts[k][i];
            if (b == 0xC0) {
                s_out[o++] = 0xDB;
                s_out[o++] = 0xDC;
            } else if (b == 0xDB) {
                s_out[o++] = 0xDB;
                s_out[o++] = 0xDD;
            } else {
                s_out[o++] = b;
            }
        }
    }
    s_out[o++] = 0xC0;
    return fifo_write(s_out,o);
}

static bool wire_send(const uint8_t *data,size_t len)
{
    while (len) {
        size_t n=len>DATA_MAX ? DATA_MAX : len;
        if (!wire_packet(data,n)) return false;
        len-=n;
        data+=n;
    }
    return true;
}

/* Who holds s_tx and since when: the receiving side names it when it waited long (encrypted_in). */
static TaskHandle_t s_tx_holder;
static int64_t s_tx_since;

static bool send_for(uint32_t gen,char type,uint8_t cid,uint8_t seq,const uint8_t *data,size_t len)
{
    static uint8_t inner[FRAME_MAX]; /* held under the TLS lock */
    if (!gen || len>DATA_MAX || xSemaphoreTake(s_tx,pdMS_TO_TICKS(1000))!=pdTRUE) return false;
    s_tx_holder=xTaskGetCurrentTaskHandle(), s_tx_since=esp_timer_get_time();
    inner[0]='J'; inner[1]=type; inner[2]=cid; inner[3]=seq;
    if (len) memcpy(inner+HEAD,data,len);
    uint16_t crc=crc16(inner,HEAD+len);
    inner[HEAD+len]=crc>>8; inner[HEAD+len+1]=crc;
    bool ok=gen==usb_owner_generation() && usb_owner_write(inner,HEAD+len+2);
    s_tx_holder=NULL;
    xSemaphoreGive(s_tx);
    return ok;
}

static bool send_frame(char type,uint8_t cid,uint8_t seq,const uint8_t *data,size_t len)
{
    return send_for(usb_owner_generation(),type,cid,seq,data,len);
}

/* The last log lines, kept while no session carries them (and while one dies): the next session
   gets them first. The first install on a just-woken link ended the session with nothing in the log,
   because the lines that would say why went out on the link that was dying. */
#define RING 24
#define RING_TEXT 120
static char (*s_ring)[RING_TEXT];          /* PSRAM */
static int s_ring_at;
static portMUX_TYPE s_ring_lock = portMUX_INITIALIZER_UNLOCKED;

static void ring_keep(const char *text)
{
    if (!s_ring) return;
    taskENTER_CRITICAL(&s_ring_lock);
    snprintf(s_ring[s_ring_at], RING_TEXT, "%s", text);
    s_ring_at = (s_ring_at + 1) % RING;
    taskEXIT_CRITICAL(&s_ring_lock);
}

/* An ESP-IDF driver can log while holding the hardware AES lock. Never
   acquire a TLS lock or wait for the USB host on that driver's stack. */
static int log_vprintf(const char *fmt,va_list ap)
{
    uint32_t generation = usb_owner_generation();
    if (xPortInIsrContext() || xTaskGetSchedulerState()!=taskSCHEDULER_RUNNING ||
        xTaskGetCurrentTaskHandle()==s_log_task) return 0;
    usb_log_line_t line = {.generation=generation};
    int n=vsnprintf(line.text,sizeof line.text,fmt,ap);
    if (n<=0) return 0;
    if (n>=(int)sizeof line.text) { n=sizeof line.text-1; line.text[n-1]='\n'; }
    line.length=n;
    ring_keep(line.text);
    if (!generation) return 0;
    return xQueueSend(s_logs,&line,0)==pdTRUE ? n : 0;
}

/* A new session: the lines kept before it, oldest first, marked. */
static void ring_replay(uint32_t gen)
{
    if (!s_ring || !s_logs) return;
    for (int i = 0; i < RING; i++) {
        usb_log_line_t line = {.generation=gen};
        taskENTER_CRITICAL(&s_ring_lock);
        const char *t = s_ring[(s_ring_at + i) % RING];
        int n = t[0] ? snprintf(line.text, sizeof line.text, "[before this session] %s", t) : 0;
        taskEXIT_CRITICAL(&s_ring_lock);
        if (n <= 0) continue;
        if (n > (int)sizeof line.text - 2) n = sizeof line.text - 2;
        if (line.text[n-1] != '\n') line.text[n++] = '\n';
        line.length = n;
        if (xQueueSend(s_logs, &line, 0) != pdTRUE) break;
    }
}

static void log_task(void *arg)
{
    usb_log_line_t line;
    for (;;) {
        if (xQueueReceive(s_logs,&line,portMAX_DELAY)==pdTRUE)
            send_for(line.generation,'G',0,0,(const uint8_t *)line.text,line.length);
    }
}

/* ------------------------------------------------------------------ receiving (console task) */
static void gone(const char *why)
{
    if (s_state == ST_OPEN || s_state == ST_OPENING) {
        s_why = why;
        s_state = ST_GONE;
    }
}

/* USB-only review import. L/0 carries SHA256 (64 hex bytes) and a
   UTF-8 title. Subsequent numbered chunks end with an empty frame; their numbers run 1 to 255 and
   then round again from 1 (0 always starts a transfer): a system UI is more than 254 frames.
   U uses the same framing with a binary system UI package and the tag JUI1.
   W replaces a Kept app in its slot: W/0 carries the new SHA256 and the old one.
   R acknowledges L and W; V acknowledges U. Nonzero status ends a transfer. */
static char *upload;
static int64_t upload_at;
static void import_frame(uint8_t kind,uint8_t cid,uint8_t seq,const uint8_t *data,size_t len)
{
    static uint8_t transfer,next,type;
    bool system = kind=='U';
    size_t limit = system ? UI_BYTES : KABI_LIMIT_SCRIPT_CODE;
    static size_t used;
    static char id[65],title[81];
    bool replace = kind=='W';
    uint8_t status=255;
    if (!seq) {
        free(upload);
        upload=NULL;
        if (len>64 && len<=144 && !memchr(data,0,len) && (!replace || len==128)) {
            memcpy(id,data,64); id[64]=0;
            memcpy(title,data+64,len-64); title[len-64]=0;
            if (!system || !strcmp(title,"JUI1")) upload=jv_alloc_big(limit + 1);
            type=kind;
            used=0; transfer=cid; next=1;
            if (upload) status=0;
        }
    } else if (upload && type==kind && transfer==cid && seq==next) {
        if (!len && used) {
            upload[used]=0;
            if (replace) {
                int r=app_catalog_replace(title,id,upload);   /* title holds the old SHA256; takes upload */
                upload=NULL;
                status=(uint8_t)(r>0 ? r : 256+r);           /* failures: 252..255 */
            } else status=system ? script_install_ui(id,upload,used) : (uint8_t)app_catalog_import(id,title,upload);
        } else if (len && len<=limit-used && (system || !memchr(data,0,len))) {
            memcpy(upload+used,data,len);
            used+=len; next=next==255 ? 1 : next+1; status=0;
        }
    }
    upload_at=esp_timer_get_time();
    if (status) { free(upload); upload=NULL; }
    send_frame(system?'V':'R',cid,seq,&status,1);
}

static void frame_in(const uint8_t *f, size_t n)
{
    if (n < HEAD + 2 || f[0] != 'J') {
        return;                                  /* not ours (an esptool probe, say) */
    }
    uint16_t crc = (uint16_t)(f[n - 2] << 8 | f[n - 1]);
    if (crc16(f, n - 2) != crc) {
        if (f[1]=='D') gone("a damaged frame from the bridge");  /* do not hand Jarvis's stream on */
        return;
    }
    if (f[1]=='P') { send_frame('p',0,0,NULL,0); return; }
    if (f[1]=='Q') {
        usb_debug_request(f[2],f[3],f+HEAD,n-HEAD-2);
        return;
    }
    if (f[1]=='L' || f[1]=='U' || f[1]=='W') {
        import_frame(f[1],f[2],f[3],f+HEAD,n-HEAD-2);
        return;
    }
    if (f[1]!='H' && f[1]!='A' && f[1]!='C' && f[1]!='D') return;
    s_hello_us = esp_timer_get_time();
    uint8_t type = f[1], cid = f[2], seq = f[3];
    const uint8_t *data = f + HEAD;
    size_t len = n - HEAD - 2;
    if (type == 'H') {                     /* the routes the Mac offers, space-separated */
        char host[sizeof s_cloud_host]="";
        bool local=false;
        for (size_t i=0;i<len;) {
            size_t j=i;
            while (j<len && data[j]!=' ') j++;
            if (j-i==5 && !memcmp(data+i,"local",5)) local=true;
            else if (j-i>4 && j-i-4<sizeof host && !memcmp(data+i,"tls:",4)) {
                memcpy(host,data+i+4,j-i-4);
                host[j-i-4]=0;
            }
            i=j+1;
        }
        taskENTER_CRITICAL(&s_route_lock);
        memcpy(s_cloud_host,host,sizeof host);
        s_local=local;
        taskEXIT_CRITICAL(&s_route_lock);
        return;
    }
    if (cid != s_cid) {
        return;
    }
    if (type == 'A') {
        if (s_state == ST_OPENING) s_state = ST_OPEN;
    } else if (type == 'C') {
        gone("USB relay closed the stream (reason in the Mac bridge log)");
    } else if (type == 'D' && s_state == ST_OPEN) {
        if (seq != s_rx_seq) {
            gone("a frame from the bridge went missing");
            return;
        }
        s_rx_seq++;
        /* The network task reads it soon; while the buffer is full the console waits, so the USB
           host waits too (it cannot send into a full FIFO): nothing is lost. */
        int64_t until = esp_timer_get_time() + 3000000;
        while (len && s_state == ST_OPEN && cid == s_cid) {
            size_t w = xStreamBufferSend(s_rx, data, len, pdMS_TO_TICKS(50));
            data += w;
            len -= w;
            if (len && esp_timer_get_time() > until) {
                gone("Jarvis's data waited 3 s for the network task");
            }
        }
    }
}

/* Only this function may pass records to the application dispatcher. */
static void owner_changed(void)
{
    static uint32_t current;
    uint32_t gen=usb_owner_generation();
    if (gen==current) return;
    current=gen;
    if (!gen) {
        int code = 0;
        const char *why = usb_owner_ended(&code);
        ESP_LOGW(TAG, "usb: the session ended: %s (%d)", why, code);
    }
    if (gen) ring_replay(gen);
    if (gen && s_gave_up_waited) {
        ESP_LOGW(TAG, "the last USB session ended in a write: the host took nothing for %lld ms (the badge held up %lld ms)",
                 (long long)(s_gave_up_waited / 1000), (long long)(s_gave_up_held / 1000));
        s_gave_up_waited = 0;
    }
    s_hello_us=-HELLO_FRESH_US;
    gone("USB session ended");
    free(upload);
    upload=NULL;
    taskENTER_CRITICAL(&s_route_lock);
    s_cloud_host[0]=0;
    s_local=false;
    taskEXIT_CRITICAL(&s_route_lock);
}

static void encrypted_in(const uint8_t *f,size_t n)
{
    static uint8_t plain[FRAME_MAX];
    if (n<=HEAD+2 || f[0]!='J' || (f[1]!='K' && f[1]!='E') ||
        crc16(f,n-2)!=((f[n-2]<<8)|f[n-1])) return;
    int64_t asked = esp_timer_get_time();
    TaskHandle_t holder = NULL;
    while (xSemaphoreTake(s_tx,pdMS_TO_TICKS(500))!=pdTRUE) holder = holder ? holder : s_tx_holder;
    int64_t waited = esp_timer_get_time() - asked;
    if (waited > 500000)        /* (no pong goes out meanwhile: the Mac ends the session after 10 s) */
        ESP_LOGW(TAG, "usb: the receiver waited %lld ms for the sender (%s)", (long long)(waited / 1000),
                 holder ? pcTaskGetName(holder) : "?");
    usb_owner_expire(true);
    if (f[1]=='K') memcpy(wire_id,f+2,2);
    else if (memcmp(wire_id,f+2,2)) { xSemaphoreGive(s_tx); return; }
    int count=usb_owner_receive(f[1]=='K',f+HEAD,n-HEAD-2,plain,sizeof plain);
    if (count==6 && plain[1]=='X') usb_owner_end("the Mac said goodbye");
    owner_changed();
    xSemaphoreGive(s_tx);
    if (count>0 && usb_owner_generation()) frame_in(plain,count);
}

static void slip_byte(uint8_t b, bool end)
{
    if (!s_rx) {
        return;
    }
    if (end) {
        if (!s_in_over && s_in_len) encrypted_in(s_in, s_in_len);
        s_in_len = 0;
        s_in_esc = s_in_over = false;
        return;
    }
    if (s_in_esc) {
        b = b == 0xDC ? 0xC0 : b == 0xDD ? 0xDB : b;
        s_in_esc = false;
    } else if (b == 0xDB) {
        s_in_esc = true;
        return;
    }
    if (s_in_len < sizeof s_in) {
        s_in[s_in_len++] = b;
    } else {
        s_in_over = true;
    }
}

/* The port's receiving side: polled (the console owns the USB-Serial-JTAG driver). While the link
   runs, bytes come every few microseconds: spin briefly before napping a tick, or 10 ms naps would
   cap the link at ~6 KB/s. A frame cut short (bytes lost) times out, so the next one is read in step. */
static void rx_task(void *arg)
{
    static uint8_t buf[64];
    bool inside = false, empty = true;
    int64_t last_rx = 0, last_byte = 0;
    for (;;) {
        uint32_t n = usb_serial_jtag_ll_rxfifo_data_available() ? usb_serial_jtag_ll_read_rxfifo(buf, sizeof buf) : 0;
        int64_t now = esp_timer_get_time();
        if (upload && now-upload_at>10000000) { free(upload); upload=NULL; }
        if (!n) {
            if (now-last_rx>100000 && xSemaphoreTake(s_tx,0)==pdTRUE) {
                static int64_t gone_since;
                bool connected = usb_serial_jtag_is_connected();
                if (connected) gone_since = 0;
                else if (!gone_since) gone_since = now;
                usb_owner_expire(connected || now - gone_since < UNPLUGGED_US);
                owner_changed();
                xSemaphoreGive(s_tx);
            }
            if (inside && now - last_byte > (jv_usb_up() ? 1000000 : 200000)) {
                inside = false;
                slip_byte(0, true);                     /* (a half frame: dropped by its CRC) */
            }
            /* Bytes flowing (the relay, or a tool while the relay rests): spin, then nap a tick. Only a
               quiet link naps long: with no relay a tool's upload once crawled at 3 KB/s, 20 ms naps
               between 64-byte reads (a 1 KB debug request took 400 ms). */
            if (now - last_rx < 3000) esp_rom_delay_us(100);
            else if (jv_usb_up() || now - last_rx < 1000000) vTaskDelay(1);
            else vTaskDelay(pdMS_TO_TICKS(usb_serial_jtag_is_connected() ? 20 : 250));   /* (no cable: rest) */
            continue;
        }
        last_rx = now;
        for (uint32_t i = 0; i < n; i++) {
            uint8_t b = buf[i];
            if (b == 0xC0) {
                /* An empty frame (0xC0 right after 0xC0) is a frame's start, not its end: a reader that
                   got out of step is back in step at the next frame. */
                if (inside && !empty) {
                    slip_byte(0, true);
                    inside = false;
                } else {
                    inside = true;
                }
                empty = true;
                last_byte = now;
            } else if (inside) {
                slip_byte(b, false);
                empty = false;
                last_byte = now;
            }
        }
    }
}

/* ------------------------------------------------------------------ jv_port.h */
bool jv_usb_up(void)
{
    return usb_owner_generation() && s_rx && esp_timer_get_time() - s_hello_us < HELLO_FRESH_US;
}

bool jv_usb_local_up(void)
{
    taskENTER_CRITICAL(&s_route_lock);
    bool local=s_local;
    taskEXIT_CRITICAL(&s_route_lock);
    return local && jv_usb_up();
}

bool jv_usb_cloud_up(const char *host)
{
    taskENTER_CRITICAL(&s_route_lock);
    bool match=host && host[0] && !strcmp(host,s_cloud_host);
    taskEXIT_CRITICAL(&s_route_lock);
    return match && jv_usb_up();
}

int jv_usb_open(const char *route, uint32_t timeout_ms)
{
    if (!jv_usb_up()) {
        return -1;
    }
    s_state = ST_CLOSED;                          /* the console stops filling the buffer */
    s_cid = (uint8_t)(s_cid % 255 + 1);
    for (int i = 0; i < 20 && xStreamBufferReset(s_rx) != pdPASS; i++) {
        vTaskDelay(pdMS_TO_TICKS(10));            /* the console may still be in a send */
    }
    s_why = NULL;
    s_tx_seq = s_rx_seq = 0;
    s_state = ST_OPENING;
    if (!send_frame('O', s_cid, 0, (const uint8_t *)route, strlen(route))) {
        s_state = ST_CLOSED;
        return -1;
    }
    int64_t until = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    while (s_state == ST_OPENING && esp_timer_get_time() < until) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    if (s_state != ST_OPEN) {
        ESP_LOGW(TAG, "the bridge could not reach Jarvis");
        s_state = ST_CLOSED;
        return -1;
    }
    ESP_LOGI(TAG, "connected to Jarvis over USB (#%u)", s_cid);
    return 0;
}

int jv_usb_send(const void *data, size_t len)
{
    const uint8_t *p = data;
    while (len) {
        if (s_state != ST_OPEN) {
            return -1;
        }
        size_t n = len < DATA_MAX ? len : DATA_MAX;
        if (!send_frame('D', s_cid, s_tx_seq++, p, n)) {
            gone("sending stalled (the Mac took nothing for 0.2 s)");
            ESP_LOGW(TAG, "connection #%u ended: %s", s_cid, s_why);
            return -1;
        }
        p += n;
        len -= n;
    }
    return 0;
}

int jv_usb_recv(void *buf, size_t cap, uint32_t timeout_ms)
{
    int64_t until = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    for (;;) {
        int64_t left = until - esp_timer_get_time();
        uint32_t slice = left <= 0 ? 0 : left > 50000 ? 50 : (uint32_t)(left / 1000);
        /* At least a tick when there is time left: pdMS_TO_TICKS rounds 5 ms down to 0 at 100 Hz, and
           a 0-tick receive in the client's 5 ms poll loop spun this task (priority 5) without end,
           starving its CPU (the scripts froze on it). */
        TickType_t ticks = pdMS_TO_TICKS(slice);
        if (slice && !ticks) ticks = 1;
        size_t n = xStreamBufferReceive(s_rx, buf, cap, ticks);
        if (n) {
            return (int)n;
        }
        if (s_state == ST_OPEN && !jv_usb_up()) {
            gone("no hello from the bridge for 2 s (unplugged, or the bridge stopped)");
        }
        if (s_state != ST_OPEN) {
            if (s_why) {
                ESP_LOGW(TAG, "connection #%u ended: %s", s_cid, s_why);
                s_why = NULL;
            }
            return -1;
        }
        if (left <= 0) {
            return 0;
        }
    }
}

void jv_usb_close(void)
{
    if (s_state == ST_OPEN || s_state == ST_OPENING) {
        send_frame('C', s_cid, 0, NULL, 0);
    }
    s_state = ST_CLOSED;
}

/* ------------------------------------------------------------------ start */
void usb_link_start(void)
{
    if (s_rx) {
        return;
    }
    s_tx = xSemaphoreCreateMutex();
    s_rx = xStreamBufferCreateWithCaps(RX_BYTES, 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_tx || !s_rx) {
        ESP_LOGE(TAG, "no memory: no USB link");
        s_rx = NULL;
        return;
    }
    if (!usb_owner_init(wire_send)) return;
    /* The ROM's printf writes to UART0 and, by its second channel, to this USB port: ESP-IDF leaves that
       channel on with a UART console. A print from an interrupt (the task watchdog's, early logs) went
       raw into the middle of a link packet, and the Mac dropped the session (a corrupt packet, a TLS
       record failure). Only framed bytes go out here; ROM prints stay on UART0. Clearing channel 2 is not
       enough on the S3: the ROM's character writer (channel 1, ets_write_char_uart) also writes to this
       port while its g_usb_print flag is set, which ESP-IDF's UART printf setup does
       (esp_rom_install_uart_printf). The watchdog's lines still came here with channel 2 cleared
       (logs/usb_corrupt, 2026-12-15). The kernel logs a watchdog through the framed log instead. */
    esp_rom_install_channel_putc(2, NULL);
    extern bool g_usb_print;                     /* (a ROM variable: esp32s3.rom.ld) */
    g_usb_print = false;
    usb_debug_start(send_for);
    s_logs=xQueueCreateWithCaps(48,sizeof(usb_log_line_t),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    s_ring=heap_caps_calloc(RING,RING_TEXT,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if (s_logs && xTaskCreateWithCaps(log_task,"usb_logs",8192,NULL,2,&s_log_task,
                                      MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT)==pdPASS)
        esp_log_set_vprintf(log_vprintf);

    if (xTaskCreate(rx_task, "usb_rx", 10240, NULL, 4, NULL) != pdPASS) ESP_LOGE(TAG, "no rx task");
    ESP_LOGI(TAG, "ready: run the USB bridge on the Mac (27-usb-badge.command) to talk without Wi-Fi");
}
