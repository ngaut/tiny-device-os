/*
 * A small WebSocket client (RFC 6455) over a BSD socket (plain ws:// on the home LAN), TLS (wss://, port
 * 443: a cloud Jarvis; jv_port.h jv_tls_*) or the USB link to the Mac (jv_port.h jv_usb_*).
 * One thread owns a connection: connect, send and poll from the same task.
 * Pings are answered inside jv_ws_poll(); frames up to rx_cap bytes, no fragmentation.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { JV_WS_TEXT = 0x1, JV_WS_BINARY = 0x2, JV_WS_CLOSE = 0x8, JV_WS_PING = 0x9, JV_WS_PONG = 0xA };

/* host JV_WS_USB: the USB link (jv_port.h jv_usb_*) instead of a TCP connection. */
#define JV_WS_USB "usb"

typedef struct {
    int fd;
    int usb;              /* USB byte stream; tls may wrap it for Cloud */
    void *tls;            /* certificate-verified TLS, over Wi-Fi or USB */
    uint8_t *rx;          /* receive buffer */
    size_t rx_cap, rx_limit, rx_len;
    size_t consumed;      /* bytes of the frame handed out by the last poll, dropped on the next */
} jv_ws_t;

enum { JV_WS_TLS_FAILED = -2, JV_WS_UPGRADE_FAILED = -3, JV_WS_TIMEOUT = -4,
       JV_WS_FORBIDDEN = -5 /* HTTP 403: the server refused before upgrading (an unknown badge) */ };

/* Returns 0 or a negative error. rx_cap bounds one frame. Port 443 is wss://. */
int jv_ws_connect(jv_ws_t *ws, const char *host, uint16_t port, const char *path, size_t rx_cap,
                  uint32_t timeout_ms);

/* Sends one masked frame. Returns 0 or -1. */
int jv_ws_send(jv_ws_t *ws, int opcode, const void *data, size_t len);

/*
 * Waits up to timeout_ms for one TEXT or BINARY frame. Returns 1 with *data / *len pointing into
 * the receive buffer (valid until the next call), 0 on timeout, -1 when the connection is gone.
 * Text frames are NUL-terminated in place.
 */
int jv_ws_poll(jv_ws_t *ws, uint32_t timeout_ms, int *opcode, uint8_t **data, size_t *len);

void jv_ws_close(jv_ws_t *ws);

/* Exposed for the host test. */
void jv_sha1(const uint8_t *data, size_t len, uint8_t out[20]);
size_t jv_base64(const uint8_t *in, size_t len, char *out);

#ifdef __cplusplus
}
#endif
