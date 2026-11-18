/*
 * The EvilDuck on-screen UI (Tab5 panel): a home screen to pick and run a payload, with the
 * run status, the web address + app password, and a way to the Wi-Fi screen and back to the
 * launcher. Every screen has a visible way out and Esc on the Tab5 Keyboard closes it.
 */
#pragma once

void ui_evilduck_start(void);

/* The Wi-Fi screen (ui_wifi.c). */
void ui_wifi_open(void);
bool ui_wifi_escape(void);      /* true if it handled Esc (a panel was open) */
