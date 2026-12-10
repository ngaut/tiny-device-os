#include "jv_tls_usb.h"
#include "jv_port.h"
#include "esp_crt_bundle.h"
#include "esp_random.h"
#include "mbedtls/ssl.h"
#if defined(MBEDTLS_USE_PSA_CRYPTO) || defined(MBEDTLS_SSL_PROTO_TLS1_3)
#include "psa/crypto.h"
#endif
#include <stdlib.h>

typedef struct {
    mbedtls_ssl_context ssl;
    mbedtls_ssl_config config;
    uint32_t deadline;
} usb_tls_t;

static int random_bytes(void *arg, unsigned char *data, size_t len)
{
    (void)arg;
    esp_fill_random(data,len);
    return 0;
}

static int send_bytes(void *arg, const unsigned char *data, size_t len)
{
    (void)arg;
    return jv_usb_send(data,len)<0 ? MBEDTLS_ERR_SSL_INTERNAL_ERROR : (int)len;
}

static int receive_bytes(void *arg, unsigned char *data, size_t cap)
{
    usb_tls_t *t=arg;
    int32_t left=(int32_t)(t->deadline-jv_now_ms());
    /* USB receive wakes on data and detects bridge loss itself. Re-entering
       TLS every 10 ms while idle buys no latency improvement. */
    int n=jv_usb_recv(data,cap,left<=0 ? 0 : (uint32_t)left);
    return n<0 ? MBEDTLS_ERR_SSL_CONN_EOF : n ? n : MBEDTLS_ERR_SSL_WANT_READ;
}

static bool pending(int rc)
{
    return rc==MBEDTLS_ERR_SSL_WANT_READ || rc==MBEDTLS_ERR_SSL_WANT_WRITE;
}

void jv_tls_usb_close(void *tls)
{
    if (!tls) return;
    usb_tls_t *t=tls;
    jv_usb_close();
    mbedtls_ssl_free(&t->ssl);
    mbedtls_ssl_config_free(&t->config);
    free(t);
}

void *jv_tls_usb_open(const char *host, uint32_t timeout_ms)
{
#if defined(MBEDTLS_USE_PSA_CRYPTO) || defined(MBEDTLS_SSL_PROTO_TLS1_3)
    if (psa_crypto_init()!=PSA_SUCCESS) return NULL;
#endif
    char route[72];
    snprintf(route,sizeof route,"tls:%s",host);
    if (!jv_usb_cloud_up(host) || jv_usb_open(route,timeout_ms)<0) return NULL;
    usb_tls_t *t=jv_alloc_big(sizeof *t);
    if (!t) { jv_usb_close(); return NULL; }
    mbedtls_ssl_init(&t->ssl);
    mbedtls_ssl_config_init(&t->config);
    int rc=mbedtls_ssl_config_defaults(&t->config,MBEDTLS_SSL_IS_CLIENT,
                                      MBEDTLS_SSL_TRANSPORT_STREAM,MBEDTLS_SSL_PRESET_DEFAULT);
    if (!rc) rc=esp_crt_bundle_attach(&t->config);
    mbedtls_ssl_conf_authmode(&t->config,MBEDTLS_SSL_VERIFY_REQUIRED);
    mbedtls_ssl_conf_rng(&t->config,random_bytes,NULL);
    if (!rc) rc=mbedtls_ssl_setup(&t->ssl,&t->config);
    if (!rc) rc=mbedtls_ssl_set_hostname(&t->ssl,host); /* SNI and certificate name check */
    mbedtls_ssl_set_bio(&t->ssl,t,send_bytes,receive_bytes,NULL);
    uint32_t start=jv_now_ms();
    t->deadline=start+timeout_ms;
    if (!rc) {
        do {
            rc=mbedtls_ssl_handshake(&t->ssl);
            if (!pending(rc)) break;
            if (jv_now_ms()-start>=timeout_ms) { rc=MBEDTLS_ERR_SSL_TIMEOUT; break; }
        } while (true);
    }
    uint32_t verified=mbedtls_ssl_get_verify_result(&t->ssl);
    if (rc || verified) {
        jv_log("USB TLS failed %s: code=-0x%x, verify=0x%x",host,rc<0 ? -rc : rc,(unsigned)verified);
        jv_tls_usb_close(t);
        return NULL;
    }
    jv_log("USB TLS: certificate verified for %s",host);
    return t;
}

int jv_tls_usb_send(void *tls, const void *data, size_t len)
{
    usb_tls_t *t=tls;
    const unsigned char *p=data;
    uint32_t start=jv_now_ms();
    t->deadline=start+3000;
    while (len) {
        int n=mbedtls_ssl_write(&t->ssl,p,len);
        if (n>0) { p+=n; len-=(size_t)n; }
        else if (!pending(n)) return -1;
        if (len && jv_now_ms()-start>=3000) return -1;
    }
    return 0;
}

int jv_tls_usb_recv(void *tls, void *buf, size_t cap, uint32_t timeout_ms)
{
    usb_tls_t *t=tls;
    uint32_t start=jv_now_ms();
    t->deadline=start+timeout_ms;
    do {
        int n=mbedtls_ssl_read(&t->ssl,buf,cap);
        if (n>0) return n;
        if (!pending(n)) return -1;
    } while (jv_now_ms()-start<timeout_ms);
    return 0;
}
