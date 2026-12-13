/* See jv_ws.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_ws.h"

#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <netinet/in.h>
#include <netinet/tcp.h>

#include "jv_port.h"

/* ------------------------------------------------------------------ SHA-1 and base64 (handshake) */
#define ROL(v, n) (((v) << (n)) | ((v) >> (32 - (n))))

static void sha1_block(uint32_t h[5], const uint8_t *p)
{
    uint32_t w[80];
    for (int i = 0; i < 16; i++) {
        w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
    }
    for (int i = 16; i < 80; i++) {
        w[i] = ROL(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];
    for (int i = 0; i < 80; i++) {
        uint32_t f, k;
        if (i < 20) { f = (b & c) | (~b & d); k = 0x5A827999; }
        else if (i < 40) { f = b ^ c ^ d; k = 0x6ED9EBA1; }
        else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC; }
        else { f = b ^ c ^ d; k = 0xCA62C1D6; }
        uint32_t t = ROL(a, 5) + f + e + k + w[i];
        e = d; d = c; c = ROL(b, 30); b = a; a = t;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e;
}

void jv_sha1(const uint8_t *data, size_t len, uint8_t out[20])
{
    uint32_t h[5] = {0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0};
    uint8_t block[64];
    size_t i = 0;
    for (; i + 64 <= len; i += 64) {
        sha1_block(h, data + i);
    }
    size_t rest = len - i;
    memset(block, 0, sizeof block);
    memcpy(block, data + i, rest);
    block[rest] = 0x80;
    if (rest >= 56) {
        sha1_block(h, block);
        memset(block, 0, sizeof block);
    }
    uint64_t bits = (uint64_t)len * 8;
    for (int j = 0; j < 8; j++) {
        block[63 - j] = (uint8_t)(bits >> (8 * j));
    }
    sha1_block(h, block);
    for (int j = 0; j < 5; j++) {
        out[4 * j] = (uint8_t)(h[j] >> 24);
        out[4 * j + 1] = (uint8_t)(h[j] >> 16);
        out[4 * j + 2] = (uint8_t)(h[j] >> 8);
        out[4 * j + 3] = (uint8_t)h[j];
    }
}

size_t jv_base64(const uint8_t *in, size_t len, char *out)
{
    static const char T[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t o = 0;
    for (size_t i = 0; i < len; i += 3) {
        uint32_t v = (uint32_t)in[i] << 16 | (i + 1 < len ? (uint32_t)in[i + 1] << 8 : 0) | (i + 2 < len ? in[i + 2] : 0);
        out[o++] = T[(v >> 18) & 63];
        out[o++] = T[(v >> 12) & 63];
        out[o++] = i + 1 < len ? T[(v >> 6) & 63] : '=';
        out[o++] = i + 2 < len ? T[v & 63] : '=';
    }
    out[o] = 0;
    return o;
}

/* ------------------------------------------------------------------ socket helpers */
static int wait_fd(int fd, bool write, uint32_t timeout_ms)
{
    fd_set set;
    FD_ZERO(&set);
    FD_SET(fd, &set);
    struct timeval tv = {.tv_sec = timeout_ms / 1000, .tv_usec = (timeout_ms % 1000) * 1000};
    int r = select(fd + 1, write ? NULL : &set, write ? &set : NULL, NULL, &tv);
    return r;   /* >0 ready, 0 timeout, <0 error */
}

#ifndef MSG_NOSIGNAL
#define MSG_NOSIGNAL 0
#endif

static int send_all(int fd, const uint8_t *p, size_t n)
{
    uint32_t deadline = jv_now_ms() + 3000;
    while (n) {
        ssize_t w = send(fd, p, n, MSG_NOSIGNAL);      /* a closed peer is an error, not a signal */
        if (w > 0) {
            p += w;
            n -= (size_t)w;
            continue;
        }
        if (w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
            if ((int32_t)(jv_now_ms() - deadline) > 0 || wait_fd(fd, true, 100) < 0) {
                return -1;
            }
            continue;
        }
        return -1;
    }
    return 0;
}

static int jv_tcp_connect(const char *host, uint16_t port, uint32_t timeout_ms)
{
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_STREAM}, *res = NULL;
    char ps[8];
    snprintf(ps, sizeof ps, "%u", port);
    if (getaddrinfo(host, ps, &hints, &res) != 0 || !res) {
        return -1;
    }
    int fd = socket(res->ai_family, res->ai_socktype, res->ai_protocol);
    if (fd < 0) {
        freeaddrinfo(res);
        return -1;
    }
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK);
    int r = connect(fd, res->ai_addr, res->ai_addrlen);
    freeaddrinfo(res);
    if (r < 0 && errno != EINPROGRESS) {
        close(fd);
        return -1;
    }
    if (r < 0) {
        int err = 0;
        socklen_t el = sizeof err;
        if (wait_fd(fd, true, timeout_ms) <= 0 || getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &el) < 0 || err) {
            close(fd);
            return -1;
        }
    }
    int one = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);   /* 20 ms audio frames: no Nagle delay */
    return fd;
}

/* The connection's bytes: a TCP socket, or the USB link (ws->usb). */
static bool is_open(const jv_ws_t *ws) { return ws->usb || ws->tls || ws->fd >= 0; }

static int t_send(jv_ws_t *ws, const uint8_t *p, size_t n)
{
    return ws->tls ? jv_tls_send(ws->tls, p, n) : ws->usb ? jv_usb_send(p, n) : send_all(ws->fd, p, n);
}

/* Up to cap bytes into buf: >0 read, 0 none within timeout_ms, -1 the connection is gone. */
static int t_read(jv_ws_t *ws, uint8_t *buf, size_t cap, uint32_t timeout_ms)
{
    if (ws->tls) {
        return jv_tls_recv(ws->tls, buf, cap, timeout_ms);
    }
    if (ws->usb) {
        return jv_usb_recv(buf, cap, timeout_ms);
    }
    int r = wait_fd(ws->fd, false, timeout_ms);
    if (r <= 0) {
        return r;
    }
    ssize_t n = recv(ws->fd, buf, cap, 0);
    if (n > 0) {
        return (int)n;
    }
    return n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) ? 0 : -1;
}

/* ------------------------------------------------------------------ WebSocket */
#define RX_IDLE_BYTES 8192

int jv_ws_connect(jv_ws_t *ws, const char *host, uint16_t port, const char *path, size_t rx_cap, uint32_t timeout_ms)
{
    memset(ws, 0, sizeof *ws);
    ws->fd = -1;
    ws->rx_limit = rx_cap;
    ws->rx_cap = rx_cap < RX_IDLE_BYTES ? rx_cap : RX_IDLE_BYTES;
    ws->rx = jv_alloc_big(ws->rx_cap);
    if (!ws->rx) {
        return -1;
    }
    if (strcmp(host, JV_WS_USB) == 0) {
        if (jv_usb_open("local", timeout_ms) < 0) {
            jv_ws_close(ws);
            return -1;
        }
        ws->usb = 1;
    } else if (port == 443) {
        bool tunnel=jv_usb_cloud_up(host);
        errno = 0;
        ws->tls = jv_tls_open(host, port, timeout_ms, tunnel);
        if (!ws->tls) {
            bool timed_out = !tunnel && errno == ETIMEDOUT;
            jv_ws_close(ws);
            return timed_out ? JV_WS_TIMEOUT : JV_WS_TLS_FAILED;
        }
        ws->usb = tunnel;
    } else {
        int fd = jv_tcp_connect(host, port, timeout_ms);
        if (fd < 0) {
            jv_ws_close(ws);
            return -1;
        }
        ws->fd = fd;
    }

    uint8_t nonce[16];
    for (int i = 0; i < 16; i += 4) {
        uint32_t r = jv_random();
        memcpy(nonce + i, &r, 4);
    }
    char key[32], req[384];
    jv_base64(nonce, 16, key);
    char hostport[80];
    if (port == 443) snprintf(hostport, sizeof hostport, "%s", host);     /* (the default port: not named) */
    else snprintf(hostport, sizeof hostport, "%s:%u", host, port);
    int n = snprintf(req, sizeof req,
                     "GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n", path, hostport, key);
    if (n <= 0 || n >= (int)sizeof req || t_send(ws, (const uint8_t *)req, (size_t)n) < 0) {
        jv_ws_close(ws);
        return -1;
    }

    /* Read the response headers (they end with an empty line). Anything after them is frame data. */
    uint32_t deadline = jv_now_ms() + timeout_ms;
    char *end = NULL;
    while (!end) {
        if ((int32_t)(jv_now_ms() - deadline) > 0 || ws->rx_len + 1 >= ws->rx_cap) {
            jv_ws_close(ws);
            return -1;
        }
        int r = t_read(ws, ws->rx + ws->rx_len, ws->rx_cap - ws->rx_len - 1, 100);
        if (r == 0) {
            continue;
        }
        if (r < 0) {
            jv_ws_close(ws);
            return -1;
        }
        ws->rx_len += (size_t)r;
        ws->rx[ws->rx_len] = 0;
        end = strstr((char *)ws->rx, "\r\n\r\n");
    }
    *end = 0;
    char expect_src[96], expect[32];
    uint8_t digest[20];
    snprintf(expect_src, sizeof expect_src, "%s258EAFA5-E914-47DA-95CA-C5AB0DC85B11", key);
    jv_sha1((const uint8_t *)expect_src, strlen(expect_src), digest);
    jv_base64(digest, 20, expect);
    bool ok = strncmp((char *)ws->rx, "HTTP/1.1 101", 12) == 0 && strstr((char *)ws->rx, expect);
    bool forbidden = strncmp((char *)ws->rx, "HTTP/1.1 403", 12) == 0;
    size_t head = (size_t)(end - (char *)ws->rx) + 4;
    memmove(ws->rx, ws->rx + head, ws->rx_len - head);
    ws->rx_len -= head;
    if (!ok) {                               /* not a WebSocket: no close frame, just hang up */
        if (ws->tls) jv_tls_close(ws->tls);
        else if (ws->usb) jv_usb_close();
        else close(ws->fd);
        ws->tls = NULL, ws->usb = 0, ws->fd = -1;
        jv_ws_close(ws);
        return forbidden ? JV_WS_FORBIDDEN : JV_WS_UPGRADE_FAILED;
    }
    return 0;
}

int jv_ws_send(jv_ws_t *ws, int opcode, const void *data, size_t len)
{
#ifdef JV_TEST_TRANSPORT
    /* Host fault injection; never compiled into firmware. */
    if (opcode==JV_WS_BINARY && len && ((const uint8_t *)data)[0]==0x01) {
        extern void jv_test_uplink_delay(void);
        jv_test_uplink_delay();
    }
#endif
    if (!is_open(ws)) {
        return -1;
    }
    uint8_t hdr[14];
    size_t h = 0;
    hdr[h++] = (uint8_t)(0x80 | (opcode & 0x0F));
    if (len < 126) {
        hdr[h++] = (uint8_t)(0x80 | len);
    } else if (len < 65536) {
        hdr[h++] = 0x80 | 126;
        hdr[h++] = (uint8_t)(len >> 8);
        hdr[h++] = (uint8_t)len;
    } else {
        hdr[h++] = 0x80 | 127;
        for (int i = 7; i >= 0; i--) {
            hdr[h++] = (uint8_t)((uint64_t)len >> (8 * i));
        }
    }
    uint32_t mask = jv_random();
    memcpy(hdr + h, &mask, 4);
    const uint8_t *m = hdr + h;
    h += 4;
    /* A 20 ms microphone frame (641 bytes) and its header share one TLS write.
       Splitting the header and 256-byte pieces used four records/packets per
       frame. Keep larger messages bounded without allocating for every frame. */
    uint8_t buf[1024];
    memcpy(buf,hdr,h);
    const uint8_t *p = data;
    size_t off=0;
    do {
        size_t room=sizeof buf-h;
        size_t n = len - off < room ? len - off : room;
        for (size_t i = 0; i < n; i++) {
            buf[h+i] = p[off + i] ^ m[(off + i) & 3];
        }
        if (t_send(ws, buf, h+n) < 0) {
            return -1;
        }
        off += n;
        h=0;
    } while (off<len);
    return 0;
}

/* One complete frame at the start of rx? Returns header length and sets the fields, else 0. */
static size_t frame_at(jv_ws_t *ws, int *opcode, size_t *plen)
{
    if (ws->rx_len < 2) {
        return 0;
    }
    uint8_t *b = ws->rx;
    size_t h = 2, len = b[1] & 0x7F;
    if (len == 126) {
        if (ws->rx_len < 4) return 0;
        len = (size_t)b[2] << 8 | b[3];
        h = 4;
    } else if (len == 127) {
        if (ws->rx_len < 10) return 0;
        uint64_t l = 0;
        for (int i = 0; i < 8; i++) l = l << 8 | b[2 + i];
        if (l > ws->rx_limit) return (size_t)-1;
        len = (size_t)l;
        h = 10;
    }
    if (b[1] & 0x80) {
        h += 4;              /* servers do not mask, but tolerate it */
    }
    size_t required = h + len + 1;  /* includes a terminator even for a full text frame */
    if (required > ws->rx_limit) return (size_t)-1;
    if (required > ws->rx_cap) {
        b = jv_realloc_slow(ws->rx, required);
        if (!b) return (size_t)-1;
        ws->rx = b;
        ws->rx_cap = required;
    }
    if (ws->rx_len < h + len) {
        return 0;
    }
    if (b[1] & 0x80) {
        for (size_t i = 0; i < len; i++) b[h + i] ^= b[h - 4 + (i & 3)];
    }
    *opcode = b[0] & 0x0F;
    *plen = len;
    return h;
}

int jv_ws_poll(jv_ws_t *ws, uint32_t timeout_ms, int *opcode, uint8_t **data, size_t *len)
{
    if (!is_open(ws)) {
        return -1;
    }
    if (ws->consumed) {
        memmove(ws->rx, ws->rx + ws->consumed, ws->rx_len - ws->consumed);
        ws->rx_len -= ws->consumed;
        ws->consumed = 0;
        if (ws->rx_cap > RX_IDLE_BYTES && ws->rx_len < RX_IDLE_BYTES) {
            uint8_t *small = jv_realloc_slow(ws->rx, RX_IDLE_BYTES);
            if (small) {
                ws->rx = small;
                ws->rx_cap = RX_IDLE_BYTES;
            }
        }
    }
    uint32_t start = jv_now_ms();
    for (;;) {
        int op;
        size_t plen, h = frame_at(ws, &op, &plen);
        if (h == (size_t)-1) {
            jv_log("ws: frame exceeds receive limit or available PSRAM");
            return -1;
        }
        if (h) {
            uint8_t *payload = ws->rx + h;
            ws->consumed = h + plen;
            if (op == JV_WS_PING) {
                if (jv_ws_send(ws, JV_WS_PONG, payload, plen) < 0) return -1;
            } else if (op == JV_WS_CLOSE) {
                jv_log("ws: Jarvis closed the connection");
                return -1;
            } else if (op == JV_WS_TEXT || op == JV_WS_BINARY) {
                if (op == JV_WS_TEXT) {
                    /* NUL-terminate: move the next frame's bytes out of the way is not needed,
                       the byte after the payload belongs to the next frame, so save and shift. */
                    memmove(payload + plen + 1, payload + plen, ws->rx_len - h - plen);
                    payload[plen] = 0;
                    ws->rx_len += 1;
                    ws->consumed += 1;
                }
                *opcode = op;
                *data = payload;
                *len = plen;
                return 1;
            }
            memmove(ws->rx, ws->rx + ws->consumed, ws->rx_len - ws->consumed);   /* pong etc.: skip */
            ws->rx_len -= ws->consumed;
            ws->consumed = 0;
            continue;
        }
        uint32_t spent = jv_now_ms() - start;
        if (spent >= timeout_ms && timeout_ms) {
            return 0;
        }
        int n = t_read(ws, ws->rx + ws->rx_len, ws->rx_cap - ws->rx_len - 1, timeout_ms ? timeout_ms - spent : 0);
        if (n < 0) {
            return -1;
        }
        if (n == 0) {
            return 0;
        }
        ws->rx_len += (size_t)n;
    }
}

void jv_ws_close(jv_ws_t *ws)
{
    if (is_open(ws)) {
        uint8_t bye[2] = {0x03, 0xE8};     /* 1000, normal closure */
        jv_ws_send(ws, JV_WS_CLOSE, bye, 2);
        if (ws->tls) {
            jv_tls_close(ws->tls);
        } else if (ws->usb) {
            jv_usb_close();
        } else {
            close(ws->fd);
        }
    }
    ws->fd = -1;
    ws->usb = 0;
    ws->tls = NULL;
    free(ws->rx);
    ws->rx = NULL;
    ws->rx_len = ws->rx_cap = ws->consumed = 0;
}
