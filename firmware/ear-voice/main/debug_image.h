#pragma once
#include <stddef.h>
#include <stdint.h>
/* Runs of big-endian RGB565: uint16 count, two pixel bytes. Zero means
 * incompressible; caller sends the original frame. Input is never modified. */
static inline size_t debug_image_rle(const uint8_t *src, size_t bytes, uint8_t *dst)
{
    size_t out=0;
    for (size_t i=0;i<bytes;) {
        size_t n=1;
        while (n<65535 && i+(n+1)*2<=bytes && src[i]==src[i+n*2] && src[i+1]==src[i+n*2+1]) n++;
        if (out+4>=bytes) return 0;
        dst[out++]=(uint8_t)(n>>8); dst[out++]=(uint8_t)n;
        dst[out++]=src[i]; dst[out++]=src[i+1];
        i+=n*2;
    }
    return out;
}
