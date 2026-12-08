#pragma once
#include "debug_gesture.h"
#include "cJSON.h"

static inline bool debug_trace_parse(const cJSON *rows, debug_gesture_t *g)
{
    g->count=0;
    if (!cJSON_IsArray(rows)) return false;
    const cJSON *row;
    cJSON_ArrayForEach(row,rows) {
        if (g->count==DEBUG_TOUCH_POINTS || !cJSON_IsArray(row) || cJSON_GetArraySize(row)!=3) return false;
        int values[3];
        for (int i=0;i<3;i++) {
            const cJSON *v=cJSON_GetArrayItem(row,i);
            if (!cJSON_IsNumber(v) || v->valuedouble!=v->valueint) return false;
            values[i]=v->valueint;
        }
        g->points[g->count++]=(debug_point_t){values[0],values[1],values[2]};
    }
    return debug_gesture_valid(g);
}
