#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

/* Caller serializes all TLS operations. Only generation() is lock free. */
bool usb_owner_init(bool (*emit)(const uint8_t *, size_t));
uint32_t usb_owner_generation(void); /* zero while locked */
void usb_owner_expire(bool connected);
int usb_owner_receive(bool start, const uint8_t *data, size_t len, uint8_t *out, size_t cap);
bool usb_owner_write(const uint8_t *data, size_t len);
