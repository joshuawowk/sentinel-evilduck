/*
 * One lockout for every way in that checks the app password (web login, VNC): after 5
 * wrong passwords within 60 s, every attempt fails for 60 s without being checked. A
 * guesser cannot multiply its rate by spreading over protocols.
 *
 * Any task; no init needed (a static lock), so the order modules start in does not matter.
 */
#pragma once
#include <stdbool.h>

/* True while attempts are blocked. Check before checking the password. */
bool auth_guard_blocked(void);
/* A wrong password; `who` names the way in for the log ("web", "vnc"). */
void auth_guard_fail(const char *who);
/* A right password: the wrong ones before it no longer count (a block stays). */
void auth_guard_ok(void);
