/* Verify masked wire bytes across chunk/header boundaries and transport failures. */
#include "jv_ws.h"
#include "jv_port.h"
#include "kernel_abi.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
static unsigned calls, fail_at, tls_calls;
static size_t used, read_at, read_end, realloc_limit = SIZE_MAX;
static unsigned char wire[70000];
uint32_t jv_random(void) { return 0x12345678; }
uint32_t jv_now_ms(void) { return 0; }
void jv_log(const char *fmt, ...) { (void)fmt; }
void *jv_alloc_big(size_t n) { return malloc(n); }
void *jv_realloc_slow(void *p, size_t n) { return n <= realloc_limit ? realloc(p,n) : NULL; }
int jv_usb_send(const void *data,size_t n) {
    calls++;
    if (calls==fail_at) return -1;
    assert(n<=1024 && used+n<=sizeof wire);
    memcpy(wire+used,data,n); used+=n; return 0;
}
int jv_tls_send(void *t,const void *data,size_t n) { (void)t;tls_calls++;return jv_usb_send(data,n); }
bool jv_usb_cloud_up(const char *h) { (void)h;return false; }
void *jv_tls_open(const char *h,uint16_t p,uint32_t ms,bool usb) { (void)h;(void)p;(void)ms;(void)usb;return NULL; }
int jv_tls_recv(void *t,void *b,size_t n,uint32_t ms) { (void)t;(void)b;(void)n;(void)ms;return -1; }
void jv_tls_close(void *t) { (void)t; }
int jv_usb_open(const char *route,uint32_t ms) { (void)route;(void)ms;return -1; }
int jv_usb_recv(void *b,size_t n,uint32_t ms) {
    (void)ms;
    if (n > read_end - read_at) n = read_end - read_at;
    memcpy(b, wire + read_at, n);
    read_at += n;
    return (int)n;
}
void jv_usb_close(void) {}
static void test_receive_capacity(void)
{
    /* A server frame using the 64-bit length field, followed by a small text frame. */
    size_t large = sizeof wire - 16;
    wire[0] = 0x81;
    wire[1] = 127;
    for (int i = 0; i < 8; i++) wire[9-i] = (uint8_t)((uint64_t)large >> (8*i));
    memset(wire + 10, 'x', large);
    memcpy(wire + 10 + large, "\x81\x02ok", 4);
    read_end = large + 14;
    for (int allow = 0; allow <= 1; allow++) {
        read_at = 0;
        jv_ws_t ws = {.fd=-1, .usb=1, .rx=malloc(8192), .rx_cap=8192, .rx_limit=KABI_LIMIT_RX_FRAME};
        int op;
        size_t n;
        uint8_t *data;
        realloc_limit = allow ? SIZE_MAX : ws.rx_cap;
        int got = jv_ws_poll(&ws, 0, &op, &data, &n);
        if (allow) {
            assert(got == 1 && op == JV_WS_TEXT && n == large && data[n] == 0);
            assert(!memcmp(data, wire + 10, n) && ws.rx_cap == large + 11);
            assert(jv_ws_poll(&ws, 0, &op, &data, &n) == 1 && n == 2 && !strcmp((char *)data, "ok"));
            assert(ws.rx_cap == 8192);
        } else {
            assert(got < 0 && ws.rx_cap == 8192 && read_at < read_end);
        }
        free(ws.rx);
    }
}

int main(void) {
    test_receive_capacity();
    const size_t lengths[]={0,1,125,126,641,1016,1017,1024,2048,65535,65536};
    unsigned char input[65536];
    for (size_t i=0;i<sizeof input;i++) input[i]=(unsigned char)(i*37);
    for (int tls=0;tls<3;tls++) {
        jv_ws_t ws={.fd=-1,.usb=tls!=1,.tls=tls ? &ws : NULL};
        for (size_t k=0;k<sizeof lengths/sizeof lengths[0];k++) {
            size_t n=lengths[k]; used=0;calls=0;fail_at=0;tls_calls=0;
            assert(jv_ws_send(&ws,JV_WS_BINARY,n ? input : NULL,n)==0);
            assert(tls_calls==(tls ? calls : 0)); /* TLS always wraps USB Cloud bytes. */
            assert(wire[0]==0x82 && (wire[1]&0x80));
            size_t h=2,decoded=wire[1]&127;
            if (decoded==126) { decoded=((size_t)wire[2]<<8)|wire[3];h=4; }
            else if (decoded==127) { decoded=0; for (int i=2;i<10;i++) decoded=(decoded<<8)|wire[i];h=10; }
            assert(decoded==n && used==h+4+n);
            for (size_t i=0;i<n;i++) assert((wire[h+4+i]^wire[h+(i&3)])==input[i]);
            assert(calls==(used+1023)/1024);
        }
        used=0;calls=0;fail_at=2;
        assert(jv_ws_send(&ws,JV_WS_BINARY,input,2048)==-1 && calls==2 && used==1024);
    }
}
