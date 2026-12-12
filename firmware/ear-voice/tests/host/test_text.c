/* Exercise the production lookup and rasterizer, including its private cmap decoder. */
#include "../../main/text.c"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

static unsigned ink(const uint16_t *pixels, size_t n)
{
    unsigned count=0;
    while (n--) count+=*pixels++!=0;
    return count;
}

int main(int argc, char **argv)
{
    assert(argc==2);
    FILE *file=fopen(argv[1],"rb");assert(file);
    fseek(file,0,SEEK_END);long n=ftell(file);rewind(file);
    char *manifest=calloc((size_t)n+1,1);assert(manifest);
    assert(fread(manifest,1,(size_t)n,file)==(size_t)n);fclose(file);
    assert(text_has(manifest,16) && text_has(manifest,32));free(manifest);
    /* All supported cmap encodings, boundaries, holes and supplementary planes. */
    uint16_t codepoints[]={0,2}, offsets16[]={4,7};
    uint8_t offsets8[]={0,2,1};
    lv_font_fmt_txt_cmap_t map={.range_start=0x20000,.range_length=3,.glyph_id_start=10};
    lv_font_fmt_txt_dsc_t font={.cmaps=&map,.cmap_num=1};
    map.type=LV_FONT_FMT_TXT_CMAP_FORMAT0_TINY;
    assert(glyph_id(&font,0x20002)==12 && !glyph_id(&font,0x1ffff) && !glyph_id(&font,0x20003));
    map.type=LV_FONT_FMT_TXT_CMAP_FORMAT0_FULL;map.glyph_id_ofs_list=offsets8;
    assert(glyph_id(&font,0x20001)==12 && glyph_id(&font,0x20002)==11);
    map.type=LV_FONT_FMT_TXT_CMAP_SPARSE_TINY;map.unicode_list=codepoints;map.list_length=2;
    assert(glyph_id(&font,0x20002)==11 && !glyph_id(&font,0x20001));
    map.type=LV_FONT_FMT_TXT_CMAP_SPARSE_FULL;map.glyph_id_ofs_list=offsets16;
    assert(glyph_id(&font,0x20000)==14 && glyph_id(&font,0x20002)==17);

    const char *samples[]={"車馬帥將仕","饕餮","日本語ひらがなカタカナ","한국어","éΩЖ","𠀋",NULL};
    for (int i=0;samples[i];i++) {
        for (int size=8;size<=48;size+=8) {
            uint16_t pixels[640*80]={0};
            assert(text_has(samples[i],size));
            int measured=text_draw(NULL,0,NULL,4,4,samples[i],0xffffff,size);
            assert(measured>0);
            assert(text_draw(pixels,640,(int[4]){0,0,640,80},4,4,samples[i],0xffffff,size)==measured);
            assert(ink(pixels,640*80)>0);
        }
    }
    int small=text_draw(NULL,0,NULL,0,0,"車",0,16);
    assert(small==16 && text_draw(NULL,0,NULL,0,0,"車",0,32)==2*small);
    assert(text_draw(NULL,0,NULL,0,0,"車",0,48)==3*small);
    uint16_t pixels[64*64]={0};
    const char *missing="\xf4\x8f\xbf\xbf"; /* U+10FFFF, outside the font cmap. */
    assert(!text_has(missing,16));
    int advance=text_draw(pixels,64,(int[4]){0,0,64,64},0,0,missing,0xffffff,16);
    assert(advance>0 && ink(pixels,64*64)>0);
    assert(text_draw(NULL,0,NULL,0,0,"A\xf4\x8f\xbf\xbf" "B",0,16)==
           text_draw(NULL,0,NULL,0,0,"AB",0,16)+advance);
    /* Measurement, clipping and scratch-free rendering must agree. */
    memset(pixels,0,sizeof pixels);
    assert(text_draw(pixels,64,(int[4]){0,0,64,64},-200,-200,"車",0xffffff,32)==32 && !ink(pixels,64*64));
    text_draw(pixels,64,(int[4]){0,0,64,64},-12,-4,"車",0xffffff,32);
    assert(ink(pixels,64*64)>0);
    puts("Text: full manifest lookup, all cmap formats, scaled fallback, visible missing glyphs and clipping passed.");
}
