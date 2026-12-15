/* Local USB only; Q requests never advertise a Mac network bridge. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef bool (*usb_debug_send_fn)(uint32_t, char, uint8_t, uint8_t, const uint8_t *, size_t);
void usb_debug_start(usb_debug_send_fn send);
void usb_debug_request(uint8_t cid, uint8_t seq, const uint8_t *data, size_t len);
/* In the log, every 30 s (the kernel's report): the requests served since, their time, the most frequent. */
void usb_debug_report(void);
