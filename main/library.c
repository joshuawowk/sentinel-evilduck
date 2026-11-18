#include "library.h"

/* Payloads are kept short and generic. REM lines document each one; the first REM is shown
 * as the description in listings. */

const duck_lib_t duck_library[] = {
    {"hello.txt", "examples",
     "REM Open Notepad on Windows and type a greeting\n"
     "DEFAULTDELAY 80\n"
     "GUI r\n"
     "DELAY 400\n"
     "STRING notepad\n"
     "ENTER\n"
     "DELAY 800\n"
     "STRING Hello from Sentinel EvilDuck!\n"},

    {"win_run.txt", "windows",
     "REM Windows Run dialog: open Paint\n"
     "DEFAULTDELAY 100\n"
     "GUI r\n"
     "DELAY 400\n"
     "STRING mspaint\n"
     "ENTER\n"},

    {"win_powershell.txt", "windows",
     "REM Open an elevated-looking PowerShell window\n"
     "DEFAULTDELAY 100\n"
     "GUI r\n"
     "DELAY 400\n"
     "STRING powershell\n"
     "ENTER\n"},

    {"win_lock.txt", "windows",
     "REM Lock the Windows session\n"
     "GUI l\n"},

    {"win_altf4.txt", "windows",
     "REM Close the active window\n"
     "ALT F4\n"},

    {"linux_terminal.txt", "linux",
     "REM Open a terminal on common Linux desktops and echo a line\n"
     "DEFAULTDELAY 100\n"
     "CTRL ALT t\n"
     "DELAY 800\n"
     "STRING echo hello from EvilDuck\n"
     "ENTER\n"},

    {"macos_terminal.txt", "macos",
     "REM Open Terminal via Spotlight on macOS\n"
     "DEFAULTDELAY 100\n"
     "GUI SPACE\n"
     "DELAY 500\n"
     "STRING Terminal\n"
     "ENTER\n"
     "DELAY 800\n"
     "STRING echo hello from EvilDuck\n"
     "ENTER\n"},

    {"demo_special_keys.txt", "demos",
     "REM Smoke-test special keys and arrows\n"
     "DEFAULTDELAY 120\n"
     "TAB\n"
     "UP\n"
     "DOWN\n"
     "LEFT\n"
     "RIGHT\n"
     "HOME\n"
     "END\n"
     "ESC\n"},

    {"demo_repeat.txt", "demos",
     "REM REPEAT replays the previous line\n"
     "DEFAULTDELAY 100\n"
     "STRING ha\n"
     "REPEAT 5\n"},

    {"demo_if.txt", "demos",
     "REM IF / ELSE / ENDIF on a variable\n"
     "VAR $os = win\n"
     "IF $os==win\n"
     "STRING running the Windows branch\n"
     "ELSE\n"
     "STRING running the other branch\n"
     "ENDIF\n"},

    {"demo_while.txt", "demos",
     "REM WHILE loop that runs its body once then clears its flag\n"
     "VAR $go = 1\n"
     "WHILE $go\n"
     "STRING tick\n"
     "ENTER\n"
     "VAR $go = 0\n"
     "ENDWHILE\n"},

    {"demo_vars.txt", "demos",
     "REM Variables expand inside STRING\n"
     "VAR $user = operator\n"
     "VAR $host = target01\n"
     "STRING $user@$host:~$ \n"},
};

const int duck_library_count = (int)(sizeof(duck_library) / sizeof(duck_library[0]));
