/* Host-only test adapter. One private socket on stdin, no listener or network.
   Use the same Lua input, screen snapshot and status functions as USB. */
#include "debug_trace_json.h"
#include "jv_crypto.h"
static int journey_loop(bool connected)
{
    FILE *out = fdopen(dup(STDIN_FILENO), "wb");
    if (!out) return 2;
    char line[1024], on_press[1024]="";
    static uint16_t pixels[360*360];
    if (!connected) script_event("link","[\"online\",\"fixture\"]");
    while (fgets(line,sizeof line,stdin)) {
        int x,y,u,v,ms;
        if (!strcmp(line,"status\n")) {
            char *runtime = script_debug_state();
            cJSON *s = cJSON_Parse(runtime);
            free(runtime);
            if (!s) return 3;
            cJSON_AddNumberToObject(s,"uptime_ms",jv_now_ms());
            cJSON_AddNumberToObject(s,"backlight",sim_light);
            char *json = cJSON_PrintUnformatted(s);
            fprintf(out,"%s\n",json);
            free(json);
            cJSON_Delete(s);
        } else if (!strcmp(line,"areas\n")) {
            char *map=script_debug_hit_map();
            fprintf(out,"%s\n",map ? map : "null");
            free(map);
        } else if (!strncmp(line,"candidate ",10)) {
            char *name=line+10, *code=NULL;
            size_t n;
            name[strcspn(name,"\n")]=0;
            if (!strncmp(name,"reset@",6) || ((!strncmp(name,"new@",4) || !strncmp(name,"edit@",5)) &&
                jv_file_load(".candidate",&code,&n))) {
                const char *err=script_on_script(name,code ? code : "",NULL);
                if (err) fprintf(out,"%.*s\n",(int)strcspn(err,"\r\n"),err);
                else fputs("ok\n",out);
                free(code);
            } else return 11;
        } else if (!strcmp(line,"screen\n")) {
            if (!script_screen_snapshot(pixels)) return 4;
            fwrite(pixels,sizeof pixels,1,out);
        } else {
            debug_gesture_t g={.count=2};
            bool trace=!strncmp(line,"trace ",6);
            if (trace || sscanf(line,"gesture %d %d %d %d %d",&x,&y,&u,&v,&ms)==5) {
                if (trace) {
                    cJSON *points=cJSON_Parse(line+6);
                    bool valid=debug_trace_parse(points,&g);
                    cJSON_Delete(points);
                    if (!valid) return 5;
                } else {
                    g.points[0]=(debug_point_t){0,x,y};
                    g.points[1]=(debug_point_t){ms,u,v};
                    if (!debug_gesture_valid(&g)) return 5;
                }
                journey_held = true;
                ms=g.points[g.count-1].ms;
                int prev_x=g.points[0].x, prev_y=g.points[0].y;
                script_finger(1,prev_x-60,prev_y-60);
                int last=0;
                while (last<ms) {
                    int t=last+10<ms ? last+10 : ms;
                    jv_sleep_ms(t-last);
                    last=t;
                    if (on_press[0] && t>=ms/2) {
                        script_on_shell_message(on_press,NULL);
                        on_press[0]=0;
                    }
                    debug_gesture_sample(&g,t,&x,&y);
                    if (abs(x-prev_x)>=2 || abs(y-prev_y)>=2) {
                        script_finger(2,x-60,y-60);
                        prev_x=x; prev_y=y;
                    }
                }
                script_finger(0,x-60,y-60);
                journey_held = false;
            } else if (sscanf(line,"pointer %d %d %d",&ms,&x,&y)==3) {
                if (ms<0 || ms>3 || x<0 || y<0 || x>=360 || y>=360) return 7;
                journey_held=ms==1 || ms==2;
                script_input_now(journey_held,false);
                script_finger(ms,x-60,y-60);
            } else if (sscanf(line,"studio_tilt %d %d",&x,&y)==2) {
                script_debug_tilt(y,x,(x || y) ? 350 : 0);
            } else if (sscanf(line,"tilt %d %d %d",&x,&y,&ms)==3) {
                if (!script_debug_tilt(x,y,ms)) return 6;
            } else if (!strcmp(line,"home\n")) script_home();
            else if (!strcmp(line,"sleep\n")) script_shell_event("standby","[]");
            else if (!strcmp(line,"disconnect\n")) script_event("link","[\"offline\",\"Cloud timed out\"]");
            else if (!strcmp(line,"nowifi\n")) script_event("link","[\"offline\",\"no_wifi\"]");
            else if (!strcmp(line,"online\n")) script_event("link","[\"online\",\"fixture\"]");
            else if (!strncmp(line,"on_press ",9)) snprintf(on_press,sizeof on_press,"%s",line+9);
            else if (!strncmp(line,"message ",8)) script_on_shell_message(line+8,NULL);
            else if (!strncmp(line,"phase ",6)) {                 /* Jarvis's voice phase, as status {phase} */
                char a[40];
                line[strcspn(line,"\n")]=0;
                snprintf(a,sizeof a,"[\"%.24s\"]",line+6);
                script_event("phase",a);
            }
            else if (!strcmp(line,"reload\n")) {
                char *data=NULL, hash[65];
                size_t n;
                if (!jv_file_load(".update",&data,&n)) return 7;
                jv_sha256_text(data,n,hash);
                unsigned result=script_install_ui(hash,data,n);
                free(data);
                fprintf(out,"%u\n",result);
                if (fflush(out)) return 8;
                continue;
            } else return 9;
            fputs("ok\n",out);
        }
        if (fflush(out)) return 10;
    }
    fclose(out);
    return 0;
}
