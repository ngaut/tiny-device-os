/* Replay known gravity vectors through production fusion and Lua. */
#include "../../main/lua_runtime.c"
#include <assert.h>

static int requests, moved;
static void count_move(void) { moved++; }
static void sensors(int who, bool on, bool mic)
{
    assert(who==1 && !mic);
    requests+=on ? 1 : -1;
}

static void gravity(float x,float y,float z,uint32_t age)
{
    const float gyro[3]={0}, accel[3]={x,y,z};
    pose_init();
    pose_sample(gyro,accel,.01f,true,jv_now_ms()-age);
}

int main(void)
{
    s_mu=jv_mutex_new();
    s_files_mu=jv_mutex_new();
    s_hooks.sensors=sensors;
    float v[10];
    gravity(0,1,0,0);
    assert(h_imu(v,NULL) && requests==0 && fabsf(v[0])+fabsf(v[1])<.01f);
    gravity(0,0,1,0);
    badge_script_host_t h={.now_ms=h_now,.lib=h_lib,.imu=h_imu,.user=&s_vm[APP]};
    badge_script_t *vm=badge_script_new(&h);
    const char *err=badge_script_load(vm,"motion",
        "local m=use 'motion' assert(m.available() and m.steer()==0)");
    if (err) fprintf(stderr,"%s\n",err);
    assert(!err && requests==1 && app_motion.reads>=2);
    /* Sweep across face-up without resetting fusion. At 100 Hz a
       50 deg/s turn about device y changes bank by half a degree. */
    float bank=0;
    for (int i=0;i<240;i++) {
        float rate=(i<60 || i>=180) ? 50 : -50;
        bank+=rate*.01f;
        float radians=bank*.01745329252f;
        const float gyro[3]={0,rate,0}, accel[3]={-sinf(radians),0,cosf(radians)};
        pose_sample(gyro,accel,.01f,false,jv_now_ms());
        assert(h_imu(v,&s_vm[APP]) && fabsf(v[1]-bank)<1 && fabsf(v[0]-90)<1);
    }
    for (int sign=-1;sign<=1;sign+=2) {
        gravity(-sign*.5f,0,.8660254f,0);
        assert(h_imu(v,&s_vm[APP]) && fabsf(v[1]-sign*30)<.01f && fabsf(v[0]-90)<.01f);
        gravity(0,-sign*.5f,.8660254f,0);
        assert(h_imu(v,&s_vm[APP]) && fabsf(v[0]-(90+sign*30))<.01f && fabsf(v[1])<.01f);
    }
    gravity(0,0,1,300);
    assert(!h_imu(v,&s_vm[APP]) && app_motion.missing==1);
    gravity(0,0,1,0);
    app_vm_loaded=true;
    assert(!script_debug_tilt(90,30,5001));
    assert(script_debug_tilt(90,30,1000));
    assert(h_imu(v,&s_vm[APP]) && v[1]==30 && fabsf(v[6]+.5f)<.001f);
    assert(h_imu(v,&s_vm[SHELL]) && fabsf(v[1])<.01f);
    app_motion.until=jv_now_ms()-1;
    assert(h_imu(v,&s_vm[APP]) && !app_motion.simulated && app_motion.injected==1);
    pose_init();
    assert(!h_imu(v,&s_vm[APP]));
    release_motion();
    assert(requests==0 && !script_debug_tilt(0,0,100));
    badge_script_free(vm);
    /* A still badge that starts to move says so at once (the shell's slow still pace ends then). */
    pose_on_move(count_move);
    const float rest[3]={0,0,0}, up[3]={0,1,0}, turn[3]={0,200,0};
    pose_init();
    pose_sample(rest,up,.01f,true,jv_now_ms());
    pose_sample(rest,up,.01f,true,jv_now_ms());
    assert(moved==0);
    pose_sample(turn,up,.01f,false,jv_now_ms());
    pose_sample(turn,up,.01f,false,jv_now_ms());
    assert(moved==1);
    pose_sample(rest,up,.01f,true,jv_now_ms());
    pose_sample(turn,up,.01f,false,jv_now_ms());
    assert(moved==2);
    pose_on_move(NULL);
    puts("Motion ownership, flat steering, stale readings, bounded app-only replay and the move signal passed.");
}
