/* The badge kernel's interface: made by scripts/gen_abi.py from abi/kernel.toml. Do not edit:
   change abi/kernel.toml and run python3 scripts/gen_abi.py. */
#pragma once

#define KABI_VERSION 11

/* the wire: audio, binary frame kinds */
#define KABI_AUDIO_RATE 16000
#define KABI_AUDIO_FRAME_MS 20
#define KABI_BIN_AUDIO_UP 1
#define KABI_BIN_AUDIO_DOWN 2
#define KABI_WS_PATH "/badge"
#define KABI_NODE "badge"

/* message types, badge -> Jarvis */
#define KABI_MSG_HELLO "hello"
#define KABI_MSG_AUTH "auth"
#define KABI_MSG_PAIR "pair"
#define KABI_MSG_STATE "state"
#define KABI_MSG_TURN "turn"
#define KABI_MSG_TEXT "text"
#define KABI_MSG_GESTURE "gesture"
#define KABI_MSG_SCRIPT_STATUS "script_status"
#define KABI_MSG_SCRIPT_EVENT "script_event"
#define KABI_MSG_SCRIPT_CALL "script_call"
#define KABI_MSG_FILE_STATUS "file_status"

/* message types, Jarvis -> badge */
#define KABI_MSG_CHALLENGE "challenge"
#define KABI_MSG_WELCOME "welcome"
#define KABI_MSG_PAIRED "paired"
#define KABI_MSG_ERROR "error"
#define KABI_MSG_STATUS "status"
#define KABI_MSG_TRANSCRIPT "transcript"
#define KABI_MSG_REPLY "reply"
#define KABI_MSG_AUDIO_END "audio_end"
#define KABI_MSG_AUDIO_FLUSH "audio_flush"
#define KABI_MSG_METRICS "metrics"
#define KABI_MSG_SCRIPT "script"
#define KABI_MSG_SCRIPT_MSG "script_msg"
#define KABI_MSG_SCRIPT_REPLY "script_reply"
#define KABI_MSG_SCRIPT_INVOKE "script_invoke"
#define KABI_MSG_FILE "file"
#define KABI_MSG_SHELL_MSG "shell_msg"
#define KABI_MSG_WIFI "wifi"

/* message types, discovery */
#define KABI_MSG_DISCOVER "discover"
#define KABI_MSG_HERE "here"

/* Lua: the events scripts get with on() */
#define KABI_EVENT_START "start"
#define KABI_EVENT_PHASE "phase"
#define KABI_EVENT_LINK "link"
#define KABI_EVENT_TEXT "text"
#define KABI_EVENT_MESSAGE "message"
#define KABI_EVENT_TOUCH "touch"
#define KABI_EVENT_GESTURE "gesture"
#define KABI_EVENT_FRAME "frame"
#define KABI_EVENT_FINGER "finger"
#define KABI_EVENT_KEY "key"
#define KABI_EVENT_APP "app"
#define KABI_EVENT_STANDBY "standby"
#define KABI_EVENT_VOICE_WAKE "voice_wake"
#define KABI_EVENT_VOICE_FOLLOW "voice_follow"
#define KABI_EVENT_NAVIGATION "navigation"
#define KABI_EVENT_APP_SHOW "app_show"
#define KABI_EVENT_APP_LIGHT "app_light"
#define KABI_EVENT_ICONS "icons"
#define KABI_EVENT_MOTION "motion"

/* names: KABI_<LIST> is an initializer {"a", "b", ...}, KABI_<LIST>_COUNT its length */
#define KABI_PHASES {"idle", "listening", "thinking", "speaking"}
#define KABI_PHASES_COUNT 4
#define KABI_LINKS {"finding", "pairing", "connecting", "online", "offline"}
#define KABI_LINKS_COUNT 5
#define KABI_TEXT_KINDS {"transcript", "reply"}
#define KABI_TEXT_KINDS_COUNT 2
#define KABI_TOUCH_KINDS {"tap", "double_tap"}
#define KABI_TOUCH_KINDS_COUNT 2
#define KABI_GESTURES {"shake", "tilt_left", "tilt_right", "tip_forward", "tip_back", "face_down"}
#define KABI_GESTURES_COUNT 6
#define KABI_OFFLINE_REASONS {"no_wifi", "cloud_timeout", "tls_failed", "ws_refused", "unreachable", "pair_send_failed", "pair_timeout", "pair_disconnected", "pair_bad_reply", "key_storage", "pair_queue_full", "pair_declined", "pair_refused", "unregistered", "proof_rejected", "impostor", "no_answer", "replaced", "connection_lost", "not_found"}
#define KABI_OFFLINE_REASONS_COUNT 20
#define KABI_WIFI_PROBLEMS {"out_of_range", "security", "sign_in", "join_failed", "signal_lost", "dropped", "start_failed", "scan_failed", "address_lost", "no_ip", "join_timeout", "none_nearby"}
#define KABI_WIFI_PROBLEMS_COUNT 12
#define KABI_MOODS {"neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking", "love"}
#define KABI_MOODS_COUNT 8
#define KABI_SYSTEM_UI {"theme", "typeset", "pen", "shapes", "rows", "layout", "appkit", "ui", "check", "sfx", "facekit", "chrome", "keyboard", "library", "apps", "prefs", "settings", "screen", "widgets", "wifi", "gestures", "halo", "captions", "shell"}
#define KABI_SYSTEM_UI_COUNT 24
#define KABI_APP_UI {"ui", "facekit", "sfx"}
#define KABI_APP_UI_COUNT 3

/* each gesture on its own (the firmware sends them by name) */
#define KABI_GESTURE_SHAKE "shake"
#define KABI_GESTURE_TILT_LEFT "tilt_left"
#define KABI_GESTURE_TILT_RIGHT "tilt_right"
#define KABI_GESTURE_TIP_FORWARD "tip_forward"
#define KABI_GESTURE_TIP_BACK "tip_back"
#define KABI_GESTURE_FACE_DOWN "face_down"

/* limits */
#define KABI_LIMIT_APP_EVENT_STEPS 20000000
#define KABI_LIMIT_FRAME_STEPS 60000
#define KABI_LIMIT_SCRIPT_CODE 131072
#define KABI_LIMIT_RX_FRAME 790528
#define KABI_LIMIT_SEND_JSON 16384
#define KABI_LIMIT_JSON_DEPTH 8
#define KABI_LIMIT_TIMERS 16
#define KABI_LIMIT_FILES 32
#define KABI_LIMIT_FILE_BYTES 65536
#define KABI_LIMIT_UI_BYTES 262144
#define KABI_LIMIT_UI_FILES 32
#define KABI_LIMIT_FILE_NAME 24
#define KABI_LIMIT_COMMANDS 8
#define KABI_LIMIT_APP_STORE 4096
#define KABI_LIMIT_APP_STORE_KEY 32
#define KABI_LIMIT_SHELL_CALL_BASE 1048576
