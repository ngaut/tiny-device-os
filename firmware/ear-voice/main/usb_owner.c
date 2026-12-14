/* The serial transport is hostile. Only a mutually authenticated TLS record
 * can carry an application frame. No enrollment command exists on this link. */
#include "usb_owner.h"
#include <stdatomic.h>
#include <string.h>
#include "esp_random.h"
#include "esp_timer.h"
#include "mbedtls/ssl.h"
#include "mbedtls/ctr_drbg.h"
#include "psa/crypto.h"

/* The flash tool fills this reserved space in a private copy of the image.
 * An unpersonalized build fails closed. Only the badge has a private key here. */
static const uint8_t identity[1536] = "JUSB-CERT-SET-v1";
static mbedtls_ssl_context tls;
static mbedtls_ssl_config config;
static mbedtls_x509_crt host, badge;
static mbedtls_pk_context key;
static mbedtls_ctr_drbg_context rng;
static const int suites[] = {MBEDTLS_TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256,0};
static bool (*send_wire)(const uint8_t *,size_t);
static const uint8_t *input;
static size_t available;
static bool started;
static int64_t last, attempt;
static uint32_t next;
static atomic_uint generation;

static int entropy(void *ctx, unsigned char *buf, size_t n)
{
    esp_fill_random(buf,n);
    return 0;
}

static int receive_wire(void *ctx, unsigned char *buf, size_t n)
{
    if (!available) return MBEDTLS_ERR_SSL_WANT_READ;
    if (n>available) n=available;
    memcpy(buf,input,n);
    available-=n;
    input+=n;
    return (int)n;
}

static int send_tls(void *ctx, const unsigned char *buf, size_t n)
{
    return send_wire(buf,n) ? (int)n : MBEDTLS_ERR_SSL_INTERNAL_ERROR;
}

static int verify(void *ctx, mbedtls_x509_crt *cert, int depth, uint32_t *flags)
{
    /* Require the exact enrolled leaf. The TLS handshake also proves key possession. */
    if (depth!=0 || cert->raw.len!=host.raw.len ||
        memcmp(cert->raw.p,host.raw.p,host.raw.len))
        *flags |= MBEDTLS_X509_BADCERT_OTHER;
    return 0;
}

bool usb_owner_init(bool (*emit)(const uint8_t *,size_t))
{
    const volatile uint8_t *src=identity;
    size_t off=16;
    if (psa_crypto_init()!=PSA_SUCCESS) return false;
    mbedtls_ctr_drbg_init(&rng);
    if (mbedtls_ctr_drbg_seed(&rng,entropy,NULL,identity,16)) return false;
    mbedtls_x509_crt_init(&host);
    mbedtls_x509_crt_init(&badge);
    mbedtls_pk_init(&key);
    for (unsigned i=0;i<3;i++) {
        if (off+2>sizeof identity) return false;
        size_t n=((size_t)src[off]<<8)|src[off+1];
        off+=2;
        if (!n || n>sizeof identity-off) return false;
        int rc=i==2 ? mbedtls_pk_parse_key(&key,identity+off,n,NULL,0,mbedtls_ctr_drbg_random,&rng)
                    : mbedtls_x509_crt_parse_der(i==0?&host:&badge,identity+off,n);
        if (rc) return false;
        off+=n;
    }
    mbedtls_ssl_config_init(&config);
    mbedtls_ssl_init(&tls);
    if (mbedtls_ssl_config_defaults(&config,MBEDTLS_SSL_IS_SERVER,MBEDTLS_SSL_TRANSPORT_STREAM,
                                    MBEDTLS_SSL_PRESET_DEFAULT)) return false;
    mbedtls_ssl_conf_min_tls_version(&config,MBEDTLS_SSL_VERSION_TLS1_2);
    mbedtls_ssl_conf_max_tls_version(&config,MBEDTLS_SSL_VERSION_TLS1_2);
    mbedtls_ssl_conf_ciphersuites(&config,suites);
    mbedtls_ssl_conf_rng(&config,mbedtls_ctr_drbg_random,&rng);
    mbedtls_ssl_conf_authmode(&config,MBEDTLS_SSL_VERIFY_REQUIRED);
    mbedtls_ssl_conf_ca_chain(&config,&host,NULL);
    mbedtls_ssl_conf_verify(&config,verify,NULL);
    if (mbedtls_ssl_conf_own_cert(&config,&badge,&key) || mbedtls_ssl_setup(&tls,&config)) return false;
    mbedtls_ssl_set_bio(&tls,NULL,send_tls,receive_wire,NULL);
    send_wire=emit;
    return true;
}

uint32_t usb_owner_generation(void) { return atomic_load(&generation); }

static const char *ended = "";          /* why the last session ended (usb_owner_ended) */
static int ended_code;

const char *usb_owner_ended(int *code) { if (code) *code = ended_code; return ended; }

static void lock_session_for(const char *why, int code)
{
    if (atomic_load(&generation)) ended = why, ended_code = code;
    atomic_store(&generation,0);
    started=false;
    available=0;
}
#define lock_session(why) lock_session_for(why, 0)

void usb_owner_end(const char *why) { if (started) lock_session(why); }

void usb_owner_expire(bool connected)
{
    if (started && !connected) lock_session("USB not connected for 0.5 s");
    else if (started && esp_timer_get_time()-last>30000000) lock_session("nothing from the Mac for 30 s");
}

int usb_owner_receive(bool start,const uint8_t *data,size_t len,uint8_t *out,size_t cap)
{
    int64_t now=esp_timer_get_time();
    if (start) {
        if (attempt && now-attempt<500000) return 0;
        attempt=now;
        lock_session("the Mac started a new session");
        if (mbedtls_ssl_session_reset(&tls)) return 0;
        started=true;
        last=now;
    }
    if (!started) return 0;
    input=data;
    available=len;
    if (!generation) {
        int rc=mbedtls_ssl_handshake(&tls);
        if (rc==MBEDTLS_ERR_SSL_WANT_READ && !available) return 0;
        if (rc || mbedtls_ssl_get_verify_result(&tls)!=0 || !mbedtls_ssl_get_peer_cert(&tls)) {
            lock_session_for("the handshake failed", rc);
            return 0;
        }
        if (++next==0) next++;
        attempt=0;
        atomic_store(&generation,next);
        last=now;
        if (!available) return 0;
    }
    /* One bounded protocol frame per application record, possibly split
       across wire packets. Never reinterpret partial or surplus plaintext. */
    int n=mbedtls_ssl_read(&tls,out,cap);
    if (n==MBEDTLS_ERR_SSL_WANT_READ && !available) return 0;
    if (n<=0 || available || mbedtls_ssl_get_bytes_avail(&tls)) {
        lock_session_for(n<=0 ? "a record from the Mac did not read" : available ? "a frame from the Mac held more than one record"
                         : "a record from the Mac held more than one frame", n<=0 ? n : (int)available);
        return 0;
    }
    last=now;
    return n;
}

bool usb_owner_write(const uint8_t *data,size_t len)
{
    if (!generation) return false;
    int rc=mbedtls_ssl_write(&tls,data,len);
    if (rc==(int)len) return true;
    lock_session_for("a write to the Mac failed", rc);
    return false;
}
