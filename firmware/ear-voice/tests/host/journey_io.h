/* Host-only test adapter. One private socket on stdin, no listener or network.
   Use the same Lua input, screen snapshot and status functions as USB. */
#include "cJSON.h"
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
            if (sscanf(line,"gesture %d %d %d %d %d",&x,&y,&u,&v,&ms)==5) {
                if (ms<40 || ms>5000 || x<0 || y<0 || u<0 || v<0 ||
                    x>=360 || y>=360 || u>=360 || v>=360) return 5;
                journey_held = true;
                script_finger(1,x-60,y-60);
                int last = 0;
                for (int t=20; t<ms; t+=20) {
                    jv_sleep_ms(t-last);
                    last=t;
                    if (on_press[0] && t>=ms/2) {
                        script_on_shell_message(on_press,NULL);
                        on_press[0]=0;
                    }
                    if (u!=x || v!=y)
                        script_finger(2,x-60+(u-x)*t/ms,y-60+(v-y)*t/ms);
                }
                jv_sleep_ms(ms-last);
                script_finger(0,u-60,v-60);
                journey_held = false;
            } else if (sscanf(line,"tilt %d %d %d",&x,&y,&ms)==3) {
                if (!script_debug_tilt(x,y,ms)) return 6;
            } else if (!strcmp(line,"home\n")) script_home();
            else if (!strcmp(line,"sleep\n")) script_shell_event("standby","[]");
            else if (!strcmp(line,"disconnect\n")) script_event("link","[\"offline\",\"Cloud timed out\"]");
            else if (!strcmp(line,"online\n")) script_event("link","[\"online\",\"fixture\"]");
            else if (!strncmp(line,"on_press ",9)) snprintf(on_press,sizeof on_press,"%s",line+9);
            else if (!strncmp(line,"message ",8)) script_on_shell_message(line+8,NULL);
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
