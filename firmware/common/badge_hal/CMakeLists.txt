# The badge kernel's hardware (include/badge_hal.h): the panel, touch, the power key, power, the I2C
# bus's flash window, storage, battery, volume. From the SDGOODS BSP (Apache-2.0), without its UI.
idf_component_register(
    SRCS "appdata_mount.c" "hal_board.c" "hal_lcd.c" "lcd/esp_lcd_st77916/esp_lcd_st77916.c"
    INCLUDE_DIRS "include" "lcd/esp_lcd_st77916"
    PRIV_INCLUDE_DIRS "lcd"
    REQUIRES driver esp_pm esp_lcd esp_adc esp_timer freertos log nvs_flash fatfs esp_partition esp_app_format
             esp_mm esp_psram heap esp_hw_support hal soc)
