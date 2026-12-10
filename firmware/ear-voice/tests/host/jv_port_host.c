/* jv_port.h on a PC (POSIX threads, a key file). SPDX-License-Identifier: Apache-2.0 */
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "jv_port.h"

struct jv_mutex { pthread_mutex_t m; };
struct jv_event { pthread_mutex_t m; pthread_cond_t c; bool set; };

jv_event_t *jv_event_new(void)
{
    jv_event_t *e = calloc(1, sizeof *e);
    if (e) {
        pthread_mutex_init(&e->m, NULL);
        pthread_cond_init(&e->c, NULL);
    }
    return e;
}
void jv_event_set(jv_event_t *e)
{
    pthread_mutex_lock(&e->m);
    e->set = true;
    pthread_cond_signal(&e->c);
    pthread_mutex_unlock(&e->m);
}
void jv_event_wait(jv_event_t *e, uint32_t ms)
{
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_sec += ms / 1000;
    t.tv_nsec += (long)(ms % 1000) * 1000000L;
    if (t.tv_nsec >= 1000000000L) {
        t.tv_sec++;
        t.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&e->m);
    while (!e->set && pthread_cond_timedwait(&e->c, &e->m, &t) == 0) {
    }
    e->set = false;
    pthread_mutex_unlock(&e->m);
}

uint32_t jv_now_us(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)((uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u);
}

uint32_t jv_stable_session_ms(void)
{
    const char *ms = getenv("JV_STABLE_MS");                /* a test's shorter "healthy" connection */
    return ms && atoi(ms) > 0 ? (uint32_t)atoi(ms) : 30000u;
}
uint32_t jv_now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

void jv_sleep_ms(uint32_t ms) { usleep(ms * 1000); }

uint32_t jv_random(void)
{
    static int seeded;
    if (!seeded) { srandom((unsigned)time(NULL) ^ (unsigned)getpid()); seeded = 1; }
    return (uint32_t)random() ^ ((uint32_t)random() << 16);
}

void jv_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "[jv] ");
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    va_end(ap);
}

jv_mutex_t *jv_mutex_new(void)
{
    jv_mutex_t *m = malloc(sizeof *m);
    pthread_mutex_init(&m->m, NULL);
    return m;
}
void jv_lock(jv_mutex_t *m) { pthread_mutex_lock(&m->m); }
void jv_unlock(jv_mutex_t *m) { pthread_mutex_unlock(&m->m); }

static const char *key_path(void) { const char *p = getenv("JV_KEY_FILE"); return p ? p : "/tmp/jv_key"; }

bool jv_net_up(void)
{
    const char *delay = getenv("JV_IP_DELAY_MS");
    if (!delay) return true;
    static uint32_t start;
    if (!start) start = jv_now_ms();
    return jv_now_ms() - start >= (uint32_t)atoi(delay);
}
/* No USB link here (the badge's usb_link.c). */
bool jv_usb_up(void) { return false; }
bool jv_usb_local_up(void) { return false; }
bool jv_usb_cloud_up(const char *host) { return false; }
void *jv_tls_open(const char *host, uint16_t port, uint32_t timeout_ms, bool via_usb) { return NULL; }   /* (no TLS here) */
int jv_tls_send(void *tls, const void *data, size_t len) { return -1; }
int jv_tls_recv(void *tls, void *buf, size_t cap, uint32_t timeout_ms) { return -1; }
void jv_tls_close(void *tls) {}
int jv_usb_open(const char *route, uint32_t timeout_ms) { (void)route; (void)timeout_ms; return -1; }
int jv_usb_send(const void *data, size_t len) { (void)data; (void)len; return -1; }
int jv_usb_recv(void *buf, size_t cap, uint32_t timeout_ms) { (void)buf; (void)cap; (void)timeout_ms; return -1; }
void jv_usb_close(void) {}

bool jv_key_load(char *buf, size_t size)
{
    FILE *f = fopen(key_path(), "r");
    if (!f) return false;
    bool ok = fgets(buf, (int)size, f) != NULL;
    fclose(f);
    if (ok) buf[strcspn(buf, "\n")] = 0;
    return ok && buf[0];
}

bool jv_key_save(const char *key)
{
    FILE *f = fopen(key_path(), "w");
    if (!f) return false;
    fputs(key, f);
    fclose(f);
    return true;
}

void jv_key_erase(void) { remove(key_path()); }

void *jv_alloc_big(size_t size) { return malloc(size); }
void *jv_realloc_slow(void *p, size_t size) { if (!size) { free(p); return NULL; } return realloc(p, size); }

/* The script: a file beside the key (JV_KEY_FILE + ".lua"). */
static const char *script_path(void)
{
    static char p[300];
    snprintf(p, sizeof p, "%s.lua", key_path());
    return p;
}

bool jv_script_pause(char digest[65], bool write)
{
    char path[512];
    snprintf(path,sizeof path,"%s.pause",script_path());
    if (!write) digest[0]=0;
    if (write && !*digest) return remove(path)==0 || errno==ENOENT;
    FILE *f=fopen(path,write ? "wb" : "rb");
    if (!f) return !write && errno==ENOENT;
    bool ok=write ? fwrite(digest,1,64,f)==64 : fread(digest,1,64,f)==64;
    digest[64]=0;
    return fclose(f)==0 && ok;
}

bool jv_script_store_load(char **code)
{
    *code = NULL;
    FILE *f = fopen(script_path(), "rb");
    if (!f) return false;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *b = n > 0 ? malloc((size_t)n + 1) : NULL;
    bool ok = b && fread(b, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    if (!ok) {
        free(b);
        return false;
    }
    b[n] = 0;
    *code = b;
    return true;
}

bool jv_script_store_save(const char *code)
{
    if (!code || !*code) {
        return remove(script_path())==0 || errno==ENOENT;
    }
    FILE *f = fopen(script_path(), "wb");
    if (!f) return false;
    bool ok = fputs(code, f) >= 0;
    return fclose(f) == 0 && ok;
}

/* Files: <JV_FILES_DIR or /tmp/jv_files>/<name> */
#include <dirent.h>
#include <sys/stat.h>
static const char *files_dir(void) { const char *p = getenv("JV_FILES_DIR"); return p ? p : "/tmp/jv_files"; }

bool jv_file_load(const char *name, char **data, size_t *len)
{
    char p[400];
    snprintf(p, sizeof p, "%s/%s", files_dir(), name);
    *data = NULL;
    FILE *f = fopen(p, "rb");
    if (!f) return false;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *b = malloc((size_t)(n > 0 ? n : 0) + 1);
    bool ok = b && n > 0 && fread(b, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    if (!ok) {
        free(b);
        return false;
    }
    b[n] = 0;
    *data = b;
    *len = (size_t)n;
    return true;
}

bool jv_file_missing(const char *name)
{
    char path[400];
    snprintf(path,sizeof path,"%s/%s",files_dir(),name);
    struct stat st;
    return stat(path,&st)<0 && errno==ENOENT;
}

bool jv_file_save(const char *name, const void *data, size_t len)
{
    if (!strcmp(name,"slow_probe")) {
        const char *delay=getenv("JV_FILE_DELAY_MS");
        if (delay) { fprintf(stderr,"STORAGE_SLOW_BEGIN\n"); jv_sleep_ms((uint32_t)atoi(delay)); }
        if (getenv("JV_FILE_FAIL")) return false;
    }
    char p[400];
    mkdir(files_dir(), 0755);
    snprintf(p, sizeof p, "%s/%s", files_dir(), name);
    if (!len) {
        return remove(p)==0 || errno==ENOENT;
    }
    char tmp[416];
    snprintf(tmp,sizeof tmp,"%s.XXXXXX",p);
    int fd=mkstemp(tmp);
    if (fd<0) return false;
    FILE *f=fdopen(fd,"wb");
    bool ok=false;
    if (f) {
        ok=fwrite(data,1,len,f)==len;
        ok=fclose(f)==0 && ok;
    } else close(fd);
    if (ok && rename(tmp,p)==0) return true;
    unlink(tmp);
    return false;
}

int jv_file_list(char names[][JV_FILE_NAME_MAX + 1], int max)
{
    DIR *d = opendir(files_dir());
    if (!d) return 0;
    int n = 0;
    for (struct dirent *e; n < max && (e = readdir(d));)
        if (e->d_name[0] != '.' && strlen(e->d_name) <= JV_FILE_NAME_MAX)
            snprintf(names[n++], JV_FILE_NAME_MAX + 1, "%.24s", e->d_name);
    closedir(d);
    return n;
}

bool jv_storage_thread_start(void (*fn)(void *arg), void *arg)
{
    return jv_thread_start("jv_storage",fn,arg,65536);
}

static void *thread_main(void *a)
{
    void **p = a;
    void (*fn)(void *) = (void (*)(void *))p[0];
    void *arg = p[1];
    if (p[2]) jv_sleep_ms(atoi((const char *)p[2]));
    free(p);
    fn(arg);
    return NULL;
}

bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack)
{
    void **p = malloc(3 * sizeof(void *));
    if (!p) return false;
    p[0] = (void *)fn;
    p[1] = arg;
    p[2] = !strcmp(name,"previews") ? getenv("JV_PREVIEW_DELAY_MS") : NULL;
    pthread_attr_t at;
    pthread_attr_init(&at);
    pthread_attr_setstacksize(&at, stack < 65536 ? 65536 : stack);
    pthread_t t;
    bool ok = pthread_create(&t, &at, thread_main, p) == 0;
    pthread_attr_destroy(&at);
    if (ok) pthread_detach(t);
    else free(p);
    return ok;
}

/* The crash guard: JV_SCRIPT_CRASHED=1 plays a restart after a crash while the script ran. */
void jv_script_running(bool on) { (void)on; }
bool jv_script_crashed(void)
{
    const char *e = getenv("JV_SCRIPT_CRASHED");
    return e && *e == '1';
}


/* Fault injection for a connection slower than the continuous microphone. */
void jv_test_uplink_delay(void)
{
    const char *delay=getenv("JV_UPLINK_DELAY_MS");
    int ms=delay ? atoi(delay) : 0;
    if (ms>0 && ms<=3000) jv_sleep_ms((uint32_t)ms);
}
