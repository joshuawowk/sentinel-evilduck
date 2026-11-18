# Sentinel EvilDuck — design and porting decisions

Sentinel EvilDuck is a port of cifertech's [EvilDuck](https://github.com/cifertech/evilduck)
(an MIT-licensed WiFi rubber-ducky / BadUSB keystroke-injection tool, ESP32-S3) to the
M5Stack Tab5 (ESP32-P4) running under [Sentinel Bootloader](https://github.com/joshuawowk/sentinel-bootloader).

The original firmware's full behaviour is documented in
[research/original-evilduck.md](research/original-evilduck.md), which ends in a 58-item
**port obligation checklist**. This document records, per area, what the port reproduces
faithfully and where it deliberately diverges because the platform or the Sentinel app
model differs. "Observed" = behaviour of the original; "Decision" = what this port does.

## What EvilDuck does

Plug the Tab5 into a target computer over USB-C. The Tab5 appears as a USB HID keyboard and
types a *DuckScript* payload into the target as if a person were at the keyboard — the
classic "rubber ducky" / BadUSB attack used in authorized red-team and physical-security
testing. Scripts are chosen and driven from the Tab5's own touchscreen, over Wi-Fi (a web
UI), or over the Sentinel console.

## The DuckScript language — faithful

The interpreter (control flow, variables, every command) is reproduced faithfully in C,
ported from the original's `duckscript.cpp`, `com.cpp`, `duck_vars.cpp`. Commands:
`REM`/`//`, `DELAY`/`WAIT`, `DEFAULT_DELAY`/`DEFAULTDELAY`, `REPEAT`/`REPLAY`, `LOCALE`,
`LED`, `VAR`/`DEFINE`, `READ`, `SAVE … STRING`, `APPEND … STRING`, `ATTACKMODE`, `KEYCODE`,
`STRING`/`STRINGLN`, named-key combo lines (`GUI r`, `CTRL ALT DELETE`, …), `IF`/`ELSE`/
`ENDIF`, `WHILE`/`ENDWHILE`, and `$var` expansion/truthiness. The interpreter is pure logic
and unit-tested on the host (`tests/host`).

Keystrokes are emitted through the shared USB-C HID gadget (`usb_dev.c`, `hid_keys.c`,
copied from the KVM — see below): `STRING` → `kvm_type()`, named combos → `hk_parse_combo()`
+ `kvm_keys()`, `KEYCODE` → a raw report.

## Platform adaptations (deliberate divergences)

### USB HID gadget — reused from the KVM
**Decision:** the USB-C HID device gadget is the KVM's `usb_dev.c` + `hid_keys.c`, copied
verbatim into `apps/evilduck/main/` (the `kvm_` prefix is the gadget's output API). This
gives a boot keyboard, pointer, consumer/system keys and a CDC console that coexists with
USB-C, plus the `usb_boot`/`usb_grace`/deadman safety so a test can never strand the board.
The files are kept byte-identical to `apps/kvm/main/` so a later change can factor both into
a shared `components/` module; that refactor is tracked and intentionally deferred so the
shipped KVM is not disturbed mid-flight.

### Authentication — stronger than the original
**Observed:** optional web password via `X-Duck-Password`/`?pw=`; `/storage` and the OTA
`/update` endpoint were unauthenticated.
**Decision:** every network surface (web UI, network console) is gated behind the Sentinel
**app password** (`admin_pass`, `sapp_auth`), exactly like the KVM. There is no separate
`web_pw` setting and no unauthenticated endpoint. This closes the original's two auth gaps.

### Firmware update — delegated to Sentinel
**Observed:** `POST /update` flashed firmware over HTTP (unauthenticated).
**Decision:** dropped entirely. Sentinel Bootloader owns install/update/rollback; EvilDuck
is updated like any other Sentinel app.

### Wi-Fi — station, not SoftAP
**Observed:** the device runs its own Wi-Fi access point (settings `ssid`, `ap_password`,
`channel`, `hidden_ap`); the web UI is served on that AP.
**Decision:** `sapp_net` is station-only (Wi-Fi through the Tab5's ESP32-C6, like every
Sentinel app), so EvilDuck **joins the user's network** and serves its web UI there, reached
at `http://sentinel-evilduck.local`. The AP-only settings do not apply; Wi-Fi credentials are
Sentinel's `wifi_ssid`/`wifi_pass` (set over the console, the SD `evilduck.ini`, or the
Wi-Fi screen). `stealth` is kept (it still selects the longer default autorun delay). A
standalone SoftAP mode is a possible future enhancement if `sapp_net` gains AP support.

### Status LED — on-screen, not a WS2812
**Observed:** a WS2812 RGB LED shows idle (configurable colour) / running (dim purple) /
error (dim red); the `LED r g b` command and `disable_led` setting drive it.
**Decision:** the Tab5 has no such LED, so these states drive an **on-screen status
indicator** in the Tab5 UI instead. `LED r g b`, `LED OFF`, `led_color` and `disable_led`
are all honoured against that indicator so scripts behave as written.

### Storage — SD card + embedded library, no SPIFFS partition
**Observed:** dual-volume — SPIFFS (default, always present, formatted on first boot) and an
optional SPI SD card; a 5-script firmware-embedded library auto-installs to SPIFFS; a larger
~50-script tree is flashed into SPIFFS as a data partition.
**Decision (v1):** user scripts live on the **SD card** under `/sdcard/sentinel/evilduck/`,
and a read-only **library is embedded in flash** (always present, runnable without any card,
served to the web UI and the on-screen picker). There is no SPIFFS/LittleFS data partition in
v1, so the partition table matches the KVM's (proven, small). Saving a user script, uploading
one, or `SAVE`/`APPEND` to internal storage therefore need an SD card; without one the device
can still run the embedded library and ad-hoc one-liners. An internal flash script store is a
possible later enhancement. The `sd:` prefix and cross-volume fallback are preserved where
both an internal store and SD exist.

### USB mass storage / `ATTACKMODE STORAGE` — deferred
**Observed:** `ATTACKMODE STORAGE`/`MSC`/`DISK` exposes a 4 MB disk-image file over USB MSC.
**Decision (v1):** not implemented. `ATTACKMODE` parses and applies the **HID** flag
faithfully (HID on/off); a request for storage mode is accepted but logs "USB mass storage is
not supported in this build" rather than failing the script. Composite HID+MSC on the P4 is a
later enhancement.

### Serial CLI / `/ws` terminal — the Sentinel console
**Observed:** a bespoke serial CLI (`run`, `stop`, `send`, `ls`, `cat`, `format`, …) also
bridged to the web over a `/ws` WebSocket "terminal" page.
**Decision:** EvilDuck exposes its control surface as Sentinel console commands
(`duck run|stop|status|send|list|show|save|delete|lib`, plus `attackmode`), reachable over
USB-Serial-JTAG, the CDC port, and the authenticated network console (port 2323) — which
already is a remote CLI. The separate `/ws` terminal page is dropped; the network console
replaces it. File-management verbs are provided only as far as SD scripts need.

### Locales — US now, table-driven for more later
**Observed:** US (default) and DE keyboard layouts ship; a lot of locale scaffolding for
GB/ES/FR/RU/… exists but is not compiled.
**Decision (v1):** `LOCALE US` works end-to-end through the existing US-layout mapping in
`hid_keys.c` (`hk_ascii`). Other locale names (including `DE`) currently return an error, as
unsupported names already did in the original. The typing path is kept table-friendly so DE
and others can be added as pure data later.

## Settings (EvilDuck's own NVS, namespace `sapp`)

Kept: `autorun` (script name; empty = off), `stealth`, `disable_led`, `led_color`,
`ar_dly_min`, `ar_dly_max`, `locale`. Platform-provided: `admin_pass`, `wifi_ssid`,
`wifi_pass`, `hostname`, `con_port`, `usb_boot`, `usb_grace`, `jiggle` (from `sapp_core`/
`sapp_net`/the HID gadget). Dropped: `ssid`, `ap_password`, `channel`, `hidden_ap` (AP-only),
`web_pw` (replaced by `admin_pass`). NVS keys are ≤15 chars; `_pass`/`_pw` keys are secrets.

## Milestones (one PR each)

1. **Skeleton + HID** (PR #36, done) — the app boots under the launcher, joins Wi-Fi, USB-C
   becomes a HID keyboard, and the gadget's `hid`/`usb` console commands type into a target.
2. **Interpreter** (PR #37, done) — the DuckScript engine in C, `duck` console commands,
   attackmode, SD + embedded-library storage; host unit tests.
3. **Web UI + API** (PR #38, done) — the password-gated HTTP API and the web client, mDNS.
4. **On-screen UI** (PR #39, done) — LVGL payload picker / RUN-STOP / status, Wi-Fi screen,
   Esc-exits.
5. **Docs + release** (this) — README, user guide, obligation coverage, release workflow.

**Verified on the Tab5 (2026-11-18):** installed into the pool (no app had to be shelved —
there was ~3.9 MB free), booted as `sentinel-evilduck`, listed its embedded library, rendered
the on-screen UI (screenshot), enumerated as a USB HID keyboard and typed an inert DuckScript
`STRING` that `hidwatch` captured (grabbed, so nothing reached the desktop), and answered the
web UI (`/api/login` + `/api/status`) over Wi-Fi. The test install was then removed, leaving
the board as found. The device test is `tests/device/test_duck_hid.sh`. One cosmetic item: it
enumerates with the KVM's USB product string ("Sentinel KVM") because it reuses `usb_dev.c`
verbatim; parameterising that string is a small follow-up.

## Obligation coverage

Against the 58-item checklist in [research/original-evilduck.md](research/original-evilduck.md):

- **Reproduced faithfully:** the whole DuckScript language (every command, control flow,
  variables), the script library and SD storage model (as embedded-library + SD), run status
  and the run log, the attack-mode HID gate and its reset-every-boot behaviour, script-name
  safety, the key-name/combo engine, the web endpoints' *functions* (list/get/save/delete/run/
  send/stop/status/settings/log) and the settings that still apply.
- **Adapted for the platform** (see the sections above): authentication (Sentinel app password,
  all surfaces), Wi-Fi (station, not SoftAP — AP-only settings dropped), the LED (on-screen),
  the serial CLI and `/ws` terminal (Sentinel console), the web transport (clean `/api` + cookie
  session instead of the original's mixed scheme).
- **Deferred / dropped (conscious):** the OTA `/update` endpoint (Sentinel owns updates), USB
  mass storage / `ATTACKMODE STORAGE` (parsed, logged unsupported), locales other than US
  (lenient warning), and most of the original's ~50 bundled scripts (a curated ~12-payload
  library is embedded; the rest are easy to add as SD payloads or library entries).
- **Verified on hardware (2026-11-18):** HID keystroke injection, the web UI and the on-screen
  UI, via `tests/device/test_duck_hid.sh`. (Autorun is implemented and host-reasoned; a boot
  autorun run on hardware is a quick follow-up.)

## Safety & authorization

EvilDuck is a keystroke-injection tool for **authorized** security testing (red-team,
physical-security and USB-HID defensive research) on systems the operator is permitted to
test. It takes USB-C as a HID device only after the same `usb_grace`/`usb_boot`/deadman
safeguards the KVM uses, so a development board is never stranded, and it always offers a
console elsewhere (CDC or the network) that can return to the launcher.
