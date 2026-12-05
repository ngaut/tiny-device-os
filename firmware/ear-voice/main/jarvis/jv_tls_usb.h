/* Certificate-verified TLS over the USB byte stream; only the badge decrypts it. */
#pragma once
#include <stddef.h>
#include <stdint.h>

void *jv_tls_usb_open(const char *host, uint32_t timeout_ms);
int jv_tls_usb_send(void *tls, const void *data, size_t len);
int jv_tls_usb_recv(void *tls, void *buf, size_t cap, uint32_t timeout_ms);
void jv_tls_usb_close(void *tls);
