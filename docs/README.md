# Sentinel EvilDuck

The Tab5 as a **USB rubber-ducky / BadUSB** keystroke injector, for **authorized** security
testing (red-team, physical-security and USB-HID defensive research) on systems you are
permitted to test. Plug the Tab5 into a target computer over USB-C; it appears as a USB HID
keyboard and types a *DuckScript* payload into the target as if a person were at the keyboard.
You choose and drive payloads from the Tab5's own touchscreen, a browser over Wi-Fi, or the
Sentinel console.

Ported from cifertech's [EvilDuck](https://github.com/cifertech/evilduck) (MIT). What the port
reproduces faithfully and where it diverges for this platform:
[design.md](design.md). The original firmware's full behaviour and the port obligation
checklist: [research/original-evilduck.md](research/original-evilduck.md).

## Installing

EvilDuck is a Sentinel app like any other. Build it and install through Sentinel:

```bash
source ~/esp/esp-idf-v5.4.1/export.sh
cd apps/evilduck && idf.py build
python3 ~/Repos/sentinel-bootloader/tools/sentinelctl.py install \
    build/sentinel-evilduck.bin "Sentinel EvilDuck"
```

The image is about **1.4 MB**; Sentinel installs it into the largest free extent of its pool,
so that much contiguous free space must be available (compact or free the pool first if not).

## Three ways to drive it

**On the Tab5 screen.** The home screen lists the payloads (the built-in library and any on the
SD card). Tap one to select it, then press **RUN** — a two-step on purpose, so a payload never
fires on a stray tap. **STOP** ends a running script. The screen also shows the web address and
the app password. Esc on the Tab5 Keyboard, or the on-screen buttons, leaves any screen.

**In a browser.** Once the Tab5 has joined Wi-Fi, open `http://sentinel-evilduck.local` and log
in with the app password. Dashboard (status, RUN/STOP, a quick one-line command, a live log),
Scripts (edit and save to SD), Library (run or copy a built-in payload), and Settings.

**On the console** (USB-Serial-JTAG, the CDC port, or the network console on port 2323):

| Command | What it does |
|---|---|
| `duck list` | list the library and SD payloads |
| `duck show <name>` | print a payload |
| `duck run <name>` | run a payload (library or SD) |
| `duck stop` | stop the running payload |
| `duck send <line>` | run one DuckScript line now |
| `duck status` | running / script / line / attack mode / SD |
| `duck log` | the run log |
| `duck save <name> <line>` / `duck delete <name>` | manage SD payloads |
| `attackmode [hid\|off\|...]` | show or set the USB attack mode |

The app password gates the web interface and the network console. It is `admin_pass`; if unset,
a random one is made on first use and shown on the Tab5 screen. Set your own with the
`cfg admin_pass` console command, from `sentinel/evilduck.ini` on the SD card, or in the web
Settings.

## DuckScript

The classic rubber-ducky language. Supported commands:

- `REM` / `//` — comment
- `STRING <text>` — type text; `STRINGLN <text>` — type text then Enter
- `DELAY <ms>` / `WAIT <ms>` — pause; `DEFAULT_DELAY <ms>` — pause after every command
- key names and combos on their own line: `ENTER`, `TAB`, `ESC`, `GUI r`, `CTRL ALT DELETE`, …
  (modifiers: `CTRL/CONTROL`, `SHIFT`, `ALT`, `GUI/WINDOWS/WIN/CMD/COMMAND`, and `RIGHT*`;
  keys: arrows, `F1`–`F24`, `HOME/END/PAGEUP/PAGEDOWN/INSERT/DELETE`, numpad `NUM_*`, punctuation names)
- `KEYCODE <mod> <key>…` — a raw HID report (modifier byte then up to six usages)
- `REPEAT <n>` / `REPLAY <n>` — repeat the previous command line n times
- `VAR $x = value` / `DEFINE $x = value`, with `$x` expansion inside text, and `IF $x==v` /
  `ELSE` / `ENDIF` and `WHILE $x` / `ENDWHILE`
- `ATTACKMODE HID` / `ATTACKMODE OFF` — turn the keyboard on or off (USB mass storage is not
  supported in this build; `ATTACKMODE STORAGE` is accepted but has no effect)
- `READ <file> $x`, `SAVE <file> STRING <text>`, `APPEND <file> STRING <text>` — SD files
- `LED r g b` / `LED OFF` — the on-screen status colour
- `LOCALE US` — keyboard layout (US only for now)

## Payload storage

A small **built-in library** is embedded in the firmware and always available, even with no SD
card. **Your own payloads** live on the SD card under `/sdcard/sentinel/evilduck/` (saved from
the web editor or the console); an `sd:` prefix names an SD file explicitly. Saving, uploading,
`SAVE`/`APPEND` and `READ` need an SD card.

## Settings (the app's own NVS)

`autorun` (a payload name to run at boot, empty = off), `stealth` (longer default autorun
delay), `disable_led`, `led_color`, `ar_dly_min`/`ar_dly_max` (random autorun delay bounds),
`locale`. Plus the shared Sentinel settings (`admin_pass`, `wifi_ssid`/`wifi_pass`, `hostname`,
`usb_boot`, …).

## Safety

USB-C becomes a HID keyboard only after the same `usb_boot`/`usb_grace`/dead-man safeguards the
KVM uses, so a development board is never stranded, and a console is always available elsewhere
(the CDC port or the network) to return to the launcher. Use only where you are authorized.
