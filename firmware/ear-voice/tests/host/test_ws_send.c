/* Verify masked wire bytes across chunk/header boundaries and transport failures. */
#include "jv_ws.h"
#include "jv_port.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
static unsigned calls, fail_at, tls_calls;
static size_t used;
static unsigned char wire[70000];
uint32_t jv_random(void) { return 0x12345678; }
uint32_t jv_now_ms(void) { return 0; }
void jv_log(const char *fmt, ...) { (void)fmt; }
void *jv_alloc_big(size_t n) { return malloc(n); }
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
int jv_usb_open(uint32_t ms) { (void)ms;return -1; }
int jv_usb_recv(void *b,size_t n,uint32_t ms) { (void)b;(void)n;(void)ms;return -1; }
void jv_usb_close(void) {}
int main(void) {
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
