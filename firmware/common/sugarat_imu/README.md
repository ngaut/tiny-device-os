# Sugarat IMU

The QMI8658 on the badge (I2C port 1, address 0x6B): ±8 g and ±512 dps, sampled on its own task
at 100 Hz while `sugarat_imu_start()` has it on. `firmware/ear-voice/main/imu.c` starts it when the
shell or an app needs motion and stops it when nobody does.

`sugarat_imu_get_state()` copies the filtered acceleration in g, the bias-corrected angular rate in
dps, whether the badge rests (`still`), the sample count and time, read errors and the measured rate.
Values are in the device frame: +X toward the screen's right edge, +Y toward its top edge, +Z out of
the screen (`axis_map` `{2, -1, 3}`). The gyro bias is learned while the badge rests and is kept
across a stop and start; `gyro_bias_learned` stays false until the first rest. Every 2 s the
component checks the sensor's configuration and restores it if the sensor lost it.

## Shared I2C bus

Touch and the IMU share I2C port 1, installed by `hal_touch_init()`. Reads use a 90 ms timeout.
After a read slower than 20 ms or a failed read, the component skips samples with a back-off that
grows in 20 ms steps up to 300 ms, and it never reads in bursts to catch up. During a flash write
(`hal_i2c_quiet()`) it does not read at all.
