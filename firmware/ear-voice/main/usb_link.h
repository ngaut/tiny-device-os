/*
 * The USB link to Jarvis (usb_link.c): jv_port.h's jv_usb_* over the badge's USB serial port.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

/* Once at start, before the Wi-Fi setup screen: listens for the Mac's USB bridge. */
void usb_link_start(void);
