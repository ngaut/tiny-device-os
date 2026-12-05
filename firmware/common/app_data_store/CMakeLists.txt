# The badge's files: the appdata partition (app_data_store.h).
idf_component_register(SRCS "app_data_store.c" INCLUDE_DIRS "."
    REQUIRES badge_hal esp_rom fatfs heap log)
