# EvilDuck S3 — original firmware behavioral specification

Source read (read-only): `/home/jwowk/Repos/_examples/esp32/EvilDuck_Tab5/EvilDuckS3/`

This document specifies the observable behavior of the existing Arduino/ESP32-S3
"EvilDuck" firmware (an MIT-licensed WiFi rubber-ducky / BadUSB tool), as a basis for a
faithful port to another platform. The DuckScript interpreter command set itself
(`duckscript.cpp`, `com.cpp`, `duck_vars.cpp`) is **not** re-documented here — it is
already fully understood by the reader. Everything else that is user-visible is covered:
the HTTP API, the embedded web UI, settings, attack modes, locales, storage, the bundled
script library, the serial CLI, LED states, USB mass-storage, the run log, and the
keystroke-token engine.

## 1. Web server — HTTP routes

All routes are registered in `webserver::begin()` at
`webserver.cpp:623-654` on an `AsyncWebServer` listening on port 80, plus one
WebSocket endpoint at `/ws` (`webserver.cpp:22,547-559,652-653`).

### 1.1 Authentication

`checkAuth()` (`webserver.cpp:28-38`): if `settings::getWebPassword()` is empty, every
request passes. Otherwise the request must either carry header `X-Duck-Password` equal
to the stored password, or query/body param `pw` equal to it. Failure → `401
text/plain` body `"Unauthorized — set X-Duck-Password header or ?pw="`
(`webserver.cpp:40-42`). Every handler except `/storage` and the static file handler
calls `checkAuth` first; `GET /storage` (`handleStorageInfo`, `webserver.cpp:133-135`) is
the one endpoint with **no** auth check. The WebSocket (`/ws`, used by the terminal page)
also has **no** auth check — it forwards raw text frames straight into `cli::parse()`
(`webserver.cpp:547-559`).

### 1.2 Script name validation

Shared helper `isSafeScriptName()` (`webserver.cpp:53-66`) applies to every endpoint that
takes a script name (`s`, `name`, upload filename, autorun_script): strips an optional
`sd:`/`SD:` prefix, requires the remaining basename to end in `.txt` or `.duck`, rejects
`..` and backslash, and otherwise only allows `[A-Za-z0-9_.\-/]`.

### 1.3 Routes

| Method | Path | Handler | Auth | Params | Behavior / response |
|---|---|---|---|---|---|
| GET | `/list` | `handleListScripts` (`webserver.cpp:100-103`) | yes | — | 200 `application/json`, body = `storage::listAllScriptsJson()` — flat array of script filenames found on SPIFFS root + known subdirs + SD `/scripts` (see §6). |
| GET | `/library` | `handleLibrary` (`webserver.cpp:105-122`) | yes | `s` (optional), `all` (optional) | If `s` given: loads that one script's body via `loadScriptBody()` (storage, else firmware-embedded example) and returns 200/err `text/plain`. If `all=1`: 200 `application/json`, `script_library::listCombinedJson()` (firmware examples ∪ on-disk scripts). Else: 200 `application/json`, `script_library::listJson()` (firmware examples only). |
| GET | `/exec/log` | `handleExecLog` (`webserver.cpp:124-131`) | yes | `format=text` (optional) | `format=text` → 200 `text/plain`, `script_log::getText()`. Else 200 `application/json`, `script_log::getJson()`. |
| GET | `/storage` | `handleStorageInfo` (`webserver.cpp:133-135`) | **no** | — | 200 `application/json`, `storage::infoJson()` (SPIFFS total/used/free; SD ready + total/used/free). |
| GET | `/script` | `handleGetScript` (`webserver.cpp:459-472`) | yes | `s` (required) | Loads and returns script body via `loadScriptBody()`. 400 if missing param, else code/err from `loadScriptBody` (400 invalid name, 404 not found, 200 body). |
| POST | `/script/load` | `handleLoadScriptPost` (`webserver.cpp:474-487`) | yes | form `name` (required) | Same as `/script` but reads the name from a POST form field (`name`) instead of a query param; used first by the web UI's `fetchScriptContent()` fallback chain. |
| POST | `/script` | `handleSaveScript` (`webserver.cpp:489-523`) | yes | form `name`, `content` (both required), optional `storage=sd` | Validates name, resolves a `storage::Ref` (SD if `storage=sd` or name already has `sd:` prefix, else SPIFFS), writes `content` verbatim. 200 `text/plain` `"Saved to " + display name`. |
| GET | `/delete` | `handleDeleteScript` (`webserver.cpp:137-158`) | yes | `s` (required) | Resolves ref, 404 if not present, deletes; 200 `"Deleted"`, 500 on failure. |
| GET | `/run` | `handleRunScript` (`webserver.cpp:160-210`) | yes | `cmd` (optional single-line command) OR `s` (script name) | If `cmd` present: runs it through `com::executeNow()` directly (one DuckScript line, not a saved script) — 400 on empty/parse-failure, else 200 `"Run: " + cmd"`. Else requires `s`; if not already present on storage it is auto-installed from the firmware-embedded library (`script_library::readExample`) before running; 404 if neither storage nor library has it; starts `duckscript::run()`; 409 `"Already running or failed"` if a script is already active or couldn't start; else 200 `"Running"`. |
| GET | `/status` | `handleStatus` (`webserver.cpp:381-408`) | yes | — | 200 `application/json`: `running`, `autorunEnabled`, `autorunScript`, `ssid`, `channel`, `sdReady`, `script` (currently-running filename), `line` (current line number), `lastError`, `hid` (attack-mode HID enabled), `storage` (attack-mode USB-storage enabled). Polled by the dashboard every 1500 ms. |
| POST | `/led` | `handleSetLed` (`webserver.cpp:410-429`) | yes | form `color` (required, `#RRGGBB`) | Validates/stores hex via `settings::setLedColorHex`, persists (`settings::save()`), then if LED is disabled turns it off, else immediately applies the new color (unless a script is running — only applies live if `!duckscript::running()`... actually only `/settings` checks that; `/led` applies unconditionally when not disabled). 400 on invalid hex, else 200. |
| GET | `/settings` | `handleGetSettings` (`webserver.cpp:291-307`) | yes | — | 200 `application/json` dump of every persisted setting (see §3) as strings/bools/numbers. |
| POST | `/settings` | `handleSaveSettings` (`webserver.cpp:212-289`) | yes | form, all optional: `ssid`, `password`, `channel`, `autorun_script`, `stealth`, `hidden_ap`, `disable_led`, `led_color`, `web_password`, `autorun_delay_min`+`autorun_delay_max` (must appear together) | Validates and applies each present field (see §3 for bounds), then always calls `settings::save()`. Re-applies LED color immediately if a script is not running. 200 `text/plain` `"OK (reboot to apply hidden AP)"` — i.e. SSID/password/channel/hidden-AP changes require a manual reboot to take effect since the AP is only configured in `webserver::begin()` at boot. |
| POST | `/send` | `handleSendLine` (`webserver.cpp:525-541`) | yes | form `line` (required) | Executes one DuckScript line immediately via `com::executeNow()`, independent of any running script. 400 on missing/empty line or parse failure, else 200 `"OK"`. |
| POST | `/upload` | anonymous lambda + `onUpload` body handler (`webserver.cpp:637-639`, body logic `webserver.cpp:309-357`) | yes (checked on first chunk) | query `storage=sd` (optional), multipart field `file` | Streamed multipart upload. On first chunk: auth check, validate filename safety, open target file (SPIFFS `/`+basename, or SD via `storage::parseRef("sd:"+basename)` if `storage=sd` and `SD_ENABLED`; 400 "SD disabled" if SD compiled out). Subsequent chunks are appended; on final chunk, closes file and replies 200 `"Uploaded"` (or whatever rejection was already sent). |
| POST | `/update` | anonymous lambda + `onFirmwareUpload` (`webserver.cpp:640-650`, body logic `webserver.cpp:359-379`) | **no explicit checkAuth call in the request-complete handler** (the upload body handler itself does not call `checkAuth` either) | multipart firmware binary | OTA flash via Arduino `Update` library: `Update.begin(UPDATE_SIZE_UNKNOWN)`, streamed `Update.write()`, `Update.end(true)` on final chunk. If the completed flash was good, the request-complete callback sends 200 `"OK"` and calls `ESP.restart()` after 100 ms; otherwise 500 `"FAIL"`. **Note:** this endpoint has no password gate at all in this firmware — it is an unauthenticated OTA flashing endpoint. |
| ALL unmatched | — | `handleStatic` via `server.onNotFound()` (`webserver.cpp:561-608,654`) | n/a | — | Serves the embedded single-page app pages/assets (see §2) for known paths (`/`, `/index.html`, `/settings.html`, `/terminal.html`, `/credits.html`, `/style.css`, `/index.js`/`/script.js`, `/settings.js`, `/terminal.js`); for `/error404.html` serves 404 version of the error page; for any other path, falls back to SPIFFS file serving by content-type-sniffed extension, else 404 with the embedded error page. |
| WS | `/ws` | `onWsEvent` (`webserver.cpp:547-559`) | **no** | text frames | Each complete single-frame text message is handed to `cli::parse(cmd, wsOut, true)` — i.e. the WebSocket is a transport for the same serial CLI command language (§8), with output streamed back as `ws.text()` frames. Used by the Terminal page. |

Total distinct HTTP routes registered: **16** (`GET /list`, `GET /library`, `GET
/exec/log`, `GET /storage`, `GET /script`, `POST /script/load`, `POST /script`, `GET
/delete`, `GET /run`, `GET /status`, `POST /led`, `GET /settings`, `POST /settings`,
`POST /send`, `POST /upload`, `POST /update`) plus the `onNotFound` static-file
catch-all and the `/ws` WebSocket handler.

## 2. Embedded web client (`webfiles.h`, `data/index.html`)

All pages/assets are compiled into firmware as PROGMEM string literals in `webfiles.h`
and served by `handleStatic()` (no filesystem dependency); `data/index.html` on disk is
a human-editable source copy kept in sync with `INDEX_HTML` by the project's own
tooling, not something the firmware reads.

Pages (`webfiles.h`):
- **`INDEX_HTML`** (`webfiles.h:4-180`) + **`INDEX_JS`** (`webfiles.h:698-1006`) — the
  main dashboard: four tabs (Dashboard, Scripts, Library, Logs) switched by
  `activateTab()`/URL hash, no page reload.
  - Dashboard tab: status chips (Running/Idle, HID, SD, MSC, AP), SSID/channel/autorun
    display, a Web UI password field (stored client-side only in
    `sessionStorage['duckPw']`, sent back as header `X-Duck-Password` by
    `duckHeaders()`), a "quick command" single-line sender, and an autorun-script field.
  - Scripts tab: script list from `/list`, an editor (name + storage selector
    spiffs/sd + body textarea) that loads via `/script/load` → falls back to `/script`
    → falls back to `/library`, saves via `POST /script`, runs via `GET /run?s=`,
    deletes via `GET /delete?s=`, and a file-upload form posting to `POST
    /upload?storage=`.
  - Library tab: firmware+disk combined list from `GET /library?all=1`, each entry
    runnable (no delete button).
  - Logs tab: polls `GET /exec/log?format=text` every 2 s into a scrolling panel.
  - Status polling: `GET /status` every 1.5 s.
- **`SETTINGS_HTML`** (`webfiles.h:181-265`) + **`SETTINGS_JS`** (`webfiles.h:1008-1071`)
  — form bound to every field in §3; `loadSettings()` on `GET /settings`; "Save"
  button posts the whole form to `POST /settings`; the LED color `<input type=color>`
  auto-applies on `input`/`change` via debounced `POST /led` (separate from the main
  Save button) so the user sees live LED feedback while picking a color.
- **`TERMINAL_HTML`** (`webfiles.h:266-313`) + **`TERMINAL_JS`** (`webfiles.h:1073-1081`)
  — opens `new WebSocket('ws://<host>/ws')`, sends the line typed in `#cmd` on Enter,
  appends every incoming WS text frame to `#out`. This is the browser-side serial CLI
  console (§8), not the DuckScript runner.
- **`CREDITS_HTML`** (`webfiles.h:314-366`) — static credits/about page, no JS calls.
- **`ERROR404_HTML`** (`webfiles.h:367-400`) — static 404 page, served both for the
  dedicated `/error404.html` path and as the default "nothing matched" response.
- **`STYLE_CSS`** (`webfiles.h:401-697`) — shared stylesheet, no behavior.

Every `fetch()` call found in the JS (full list, with the endpoint it hits):
`/list` (GET), `/script/load` (POST, name), `/script?s=` (GET), `/library?s=` (GET),
`/script` (POST, name+content+storage), `/status` (GET), `/library?all=1` (GET),
`/exec/log?format=text` (GET), `/run?s=` (GET), `/delete?s=` (GET),
`/upload?storage=` (POST, multipart `file`), `/settings` (GET and POST),
`/send` (POST, line), `/led` (POST, color). All requests attach `duckHeaders()`
(`X-Duck-Password` if a password was entered client-side this session).

## 3. Persisted settings (`settings.cpp`, `settings.h`)

Backing store: a single `Preferences` (NVS) namespace `"duck"` (`settings.cpp:6,24,45`).
`load()` reads with defaults, `save()` writes all keys, `reset()` restores
compile-time defaults and immediately saves.

| Logical setting | NVS key | Type | Default | Validation (server-side `set*`) |
|---|---|---|---|---|
| autorun enabled | `autorun_enabled` | bool | `false` | Derived, not set directly: `setAutorun()` sets it to `scriptName.length() > 0` (`settings.cpp:79-82`). |
| autorun script name | `autorun_script` | string | `""` | No length/charset check inside `settings::setAutorun`; the web handler (`webserver.cpp:241-255`) requires `isSafeScriptName()` and that the script resolves to an existing file before accepting it. |
| AP SSID | `ap_ssid` | string | `WIFI_SSID` (`"EvilDuck_S3"`, `config.h:4`) | 1–32 chars (`settings.cpp:88-90`; also re-checked in web handler, `webserver.cpp:216-219`). Falls back to default if empty at load time (`settings.cpp:39`). |
| AP password | `ap_password` | string | `WIFI_PASSWORD` (`"12345678"`, `config.h:8`) | 8–63 chars (`settings.cpp:91-93`; web handler re-checks, `webserver.cpp:225-228`). Falls back to default at load if under 8 chars (`settings.cpp:40`). |
| AP channel | `ap_channel` | uint8 | `1` | 1–13 (`settings.cpp:94-96`; web handler re-checks, `webserver.cpp:234-237`). Clamped to 1 at load if out of range (`settings.cpp:41`). |
| Stealth mode | `stealth` | bool | `false` | None; just a flag. Currently only consulted to pick the default autorun delay when none is configured (3000 ms normal vs 8000 ms stealth; `EvilDuckS3.ino:53`) and exposed via CLI/API. |
| Hidden AP | `hidden_ap` | bool | `false` | None. Only takes effect at next boot (`WiFi.softAP(..., hidden)` runs once in `webserver::begin()`, `webserver.cpp:612-618`); the `/settings` response text explicitly says "reboot to apply hidden AP". |
| Disable LED | `disable_led` | bool | `false` | None. When true, every LED-color path (`settings` save, `/led`, DuckScript `LED`, boot-idle color, script-run/stop status colors) forces off instead of applying a color. |
| LED color | `led_color` | uint32 (packed 0xRRGGBB) | `0x000028` (dark blue) | `setLedColorHex()` requires exactly 6 hex digits after an optional leading `#` (`settings.cpp:111-128`); invalid input is rejected (both CLI/API report failure) and the stored value is left unchanged. |
| Web UI password | `web_pw` | string | `""` (no auth) | None; any string, including empty (empty = auth disabled, §1.1). |
| Autorun delay min | `ar_dly_min` | uint16 (ms) | `0` | Must be set together with max via `/settings` (`webserver.cpp:275-279`); no range validation. |
| Autorun delay max | `ar_dly_max` | uint16 (ms) | `0` | Same; if max ≤ min, the delay is exactly min (`pickAutorunDelayMs()`, `settings.cpp:138-141`); otherwise a uniform-random delay in `[min,max]` using `esp_random()`. |

Total persisted settings: **12** distinct logical fields (`autorun_enabled` is a
derived/implicit 13th field but has no independent setter — treat it as part of
autorun). 11 independently user-settable fields plus the derived autorun-enabled flag.

## 4. Attack modes (`attackmode.cpp`, `attackmode.h`)

State: two independent booleans, `hidOn` (default `true`) and `storageOn` (default
`false`), set at boot by `attackmode::begin()` (`attackmode.cpp:11-14`) — i.e. **HID is
on and USB mass storage is off by default**, every boot, regardless of persisted
settings (attack mode is *not* persisted to NVS at all — it always resets to HID-only on
reboot).

- `setHid(bool)` — flips the HID flag with no side effect (no re-init of the USB
  HID stack is shown in this file; `hid_backend::begin()` runs once at boot
  unconditionally in the `.ino`).
- `setStorage(bool on)` — no-op if unchanged; turning on calls `usb_msc::begin()`
  (logs success/failure to the script log); turning off calls `usb_msc::end()`.
- `setOff()` → HID off, storage off.
- `setHidOnly()` → storage off, HID on.
- `setStorageOnly()` → HID off, storage on.
- `setHidStorage()` → HID on, storage on.
- `applyFromString(modes)` (`attackmode.cpp:53-63`) — this is what the DuckScript
  `ATTACKMODE` command and CLI/library scripts drive. Case-insensitive substring match
  against the uppercased argument string:
  - contains `"OFF"` → `setOff()` (checked first; other tokens are ignored if present).
  - else: `wantHid` = contains `"HID"` or `"KEYBOARD"`; `wantSt` = contains
    `"STORAGE"`, `"MSC"`, or `"DISK"`.
  - if neither matched, `wantHid` defaults to `true` (i.e. an unrecognized/garbage
    argument still turns HID on).
  - Applies `hidOn = wantHid; setStorage(wantSt)`. Always returns `true` (no reported
    parse failure for this command).
- No default attack-mode preference is persisted in settings — only the runtime state
  exists, reset to HID-only at every boot.

## 5. Keyboard locales (`keyboard_locale.cpp/.h`, `locales.cpp`, `locale/*`)

- `hid_locale_t` (`locale/locale_types.h:6-13`) is a plain struct of three parallel
  PROGMEM tables per locale: `ascii[128*2]` (modifier,keycode pairs indexed by ASCII
  code 0-127), `utf8[]` (6-byte records: 4 UTF-8 continuation bytes to match + modifier
  + keycode, for locale-specific multi-byte characters), and `combinations[]` (8-byte
  records: up to 4 bytes to match + two (mod,key) pairs — used for dead-key/AltGr-style
  two-keystroke sequences such as German umlaut composition).
- `locales.cpp` instantiates `locale_us` and `locale_de` from
  `locale/locale_us.h`/`locale_de.h`; `locale/locales.h` additionally declares (behind
  `__has_include`) optional extra locales — `gb`, `es`, `fr`, `ru`, `dk`, `be`, `pt`,
  `it`, `sk`, `cz`, `si`, `bg`, `cafr`, `chde`, `chfr`, `hu` — but in this source tree
  **only `locale_us.h` and `locale_de.h` actually exist** (`locale/` dir listing), so at
  present only `US` and `DE` are real/compiled. `keyboard_locale::setLocaleByName()`
  (`keyboard_locale.cpp:28-44`) additionally only wires up `GB`/`ES`/`FR`/`RU` behind
  feature macros (`HAS_LOCALE_GB` etc.) that are not defined anywhere in this tree —
  so **the only names the running firmware actually accepts for `LOCALE <name>` are `US`
  and `DE`** (case-insensitive); any other name returns failure and the locale is
  unchanged.
- Default locale at boot: `US` (`keyboard_locale::begin()`, `keyboard_locale.cpp:10-12`,
  and the static initializer `activeLocale = &locale_us`, `keyboard_locale.cpp:6`).
- `write(text)` (`keyboard_locale.cpp:97-105`) walks the string one "character" at a
  time via `pressChar()` (`keyboard_locale.cpp:46-95`), checking in order: (1) does the
  next up-to-4 bytes match a `combinations` entry (multi-byte dead-key sequence) → press
  two keystrokes; (2) is the byte an ASCII value within `ascii_len` → single keystroke
  from the ascii table (if the mapped keycode is 0, nothing is pressed — the character
  is silently dropped); (3) does it match a `utf8` entry → single keystroke. Unmatched
  bytes are silently skipped. Each matched key is pressed then all keys released before
  moving to the next character — i.e. keystrokes are **not batched**, each character is
  its own HID report.

## 6. Storage model (`storage.cpp/.h`, `sd_card.cpp/.h`, `spiffs.cpp/.h`)

Two volumes: `Volume::SPIFFS` (always mounted, `storage::begin()` →
`spiffs::begin()` → `SPIFFS.begin(true)`, formats on first mount) and `Volume::SD`
(SPI SD card, only active if `SD_ENABLED` is truthy in `config.h`; in this tree
`SD_ENABLED` is `38`, i.e. truthy, with pins `SD_CS=10, SD_MOSI=11, SD_MISO=13,
SD_SCK=12` — `config.h:36-41`).

- **`storage::Ref`** (`storage.h:10-14`): `{Volume volume; String path; String
  display;}` — `path` is the real on-device filesystem path, `display` is the
  user-facing name (e.g. `payload.txt` or `sd:payload.txt`).
- **`parseRef(input, out)`** (`storage.cpp:88-111`): the name must either already end
  in `.txt`/`.duck` or contain a `.`.
  - `sd:name` / `SD:name` / `/sd/name` / `sd/name` prefix → `Volume::SD`, device path
    `/scripts/<basename>` (`sdPath()`, `storage.cpp:64-68`), display `sd:<basename>`.
  - Anything else → `Volume::SPIFFS`, device path `/<basename>` (leading `/`
    normalized), display = basename as given (no `sd:` prefix); **also requires** the
    original string pass `isScriptFile()` (`.txt`/`.duck`), unlike the SD branch which
    only requires it indirectly through the shared basename check.
- **Default volume is SPIFFS** — no prefix means SPIFFS.
- **`resolveScript(name, out)`** (`storage.cpp:218-242`): parses as above, and if the
  file doesn't exist on the parsed volume, tries the *other* volume with the same
  basename before giving up — i.e. `run myfile.txt` will find it on SD even without an
  `sd:` prefix if SPIFFS doesn't have it (and vice versa for an `sd:` name that's
  actually only on SPIFFS).
- **`resolveScriptForLoad(name, out)`** (`storage.cpp:128-145`): used by `/script` and
  `/script/load` for the editor's "load" action. If a direct/alt-volume match fails and
  the name has no `:` or `/`, it additionally probes a fixed list of known SPIFFS
  subdirectories in order: `demos/, windows/, linux/, macos/, advanced/, examples/,
  scripts/` — this is how typing a bare `01_hello_windows.txt` in the editor finds the
  bundled demo without its folder prefix.
- Reads/writes/append/remove/exists all dispatch on `ref.volume` to either `spiffs::*`
  or `sd_card::*` (`storage.cpp:117-204`), with a SPIFFS fallback that retries with/without
  a leading slash if the exact path lookup misses (`storage.cpp:166-168,182-187`).
  SD-volume calls short-circuit to failure/empty whenever `sd_card::ready()` is false.
- **Listing**: `listAllScriptsJson()` (`storage.cpp:292-331`) walks SPIFFS root plus the
  same fixed subdirectory set (`/examples, /demos, /windows, /linux, /macos, /advanced,
  /scripts`, recursively) collecting `.txt`/`.duck` names, then appends SD's
  `sd:`-prefixed list if the SD card is ready. `/list` returns the union, unprefixed for
  SPIFFS files and `sd:`-prefixed for SD files.
- **SD card mount point**: user scripts on SD live under `/scripts/` on the card
  (`sd_card::begin()` auto-creates `/scripts` if missing, `sd_card.cpp:34-36`; `sdPath()`
  maps any `sd:name` to `/scripts/name`).
- **Where the bundled library "installs" to**: SPIFFS, flat paths like
  `examples/hello.txt` (see §7) — written by `script_library::installIfNeeded()`
  directly through `storage::writeFile`, which for a SPIFFS ref auto-creates parent
  directories as needed (`ensureSpiffsParents`, `storage.cpp:54-62`).
- `storage::infoJson()` (`storage.cpp:333-349`) reports SPIFFS total/used/free bytes
  always, and SD ready flag + total/used/free bytes only if SD is ready.
- `copyToSpiffs`/`copyToSd` (`storage.cpp:351-377`) back the CLI `import`/`export`
  commands (§8) and are no-ops (return false) when `SD_ENABLED` is off.

## 7. Bundled script library (`script_library.cpp/.h`, `scripts/` tree)

Two separate concepts coexist and are both exposed through `/library`:

1. **Firmware-embedded "examples"** — a small fixed C array `EXAMPLES[]`
   (`script_library.cpp:11-48`), compiled directly into the binary (not loaded from
   any filesystem), **5 entries**:
   - `examples/hello.txt` — opens Notepad on Windows and types "Hello from EvilDuck!".
   - `examples/linux_shell.txt` — opens a terminal via GUI-key search and echoes a line.
   - `examples/save_log.txt` — demonstrates `VAR`/`SAVE`/`APPEND` writing to SD
     (`sd:loot.txt`).
   - `examples/attackmode_demo.txt` — demonstrates `ATTACKMODE HID STORAGE`.
   - `windows/hacker_terminals_3_monitors.txt` — runs a bundled `.cmd` script via `cmd
     /k` referencing a path under `C:\Users\CiferTech\Desktop\EvilDuckS3\scripts\windows\`.
   - `installIfNeeded()` (`script_library.cpp:61-70`) runs once at boot
     (`EvilDuckS3.ino:42`): if `allExamplesOnDisk()` finds any of the 5 missing from
     SPIFFS, it (re)writes **all five** to SPIFFS at their listed paths and drops a
     marker file `/examples/.installed`. This is how a first-boot/fresh-flash device
     gets example scripts without an SD card or a Sketch Data Upload.
   - `readFirmware(name, out)` / `readExample(name, out)` serve a name either straight
     from this compiled-in array or (as a fallback) from on-disk storage — used by
     `/run` to auto-install a requested-but-missing example before running it, and by
     `loadScriptBody()` for `/script`, `/script/load`, `/library?s=`.
   - `listJson()` / `listCombinedJson()` (`script_library.cpp:72-100`) back `/library`'s
     bare and `all=1` responses.
2. **The on-disk `scripts/` tree, flashed into SPIFFS as `data/` at image-build time** —
   **50 `.txt` payload files** total (confirmed by directory count), organized into 6
   subfolders, synced between `scripts/` (source, with a PowerShell `sync_to_data.ps1`
   helper and a `README.txt`) and `data/` (the actual SPIFFS-upload payload). One file,
   `scripts/windows/run_hacker_terminals.cmd`, is a plain Windows batch script (not
   DuckScript) referenced by `open_dedsec_image.txt`/`hacker_terminals_3_monitors.txt`.
   Categories and files (one-line purpose from each file's first `REM` line):
   - **`advanced/`** (8) — `01_variables.txt` VAR and $ expansion in STRING;
     `02_if_else.txt` IF/ELSE/ENDIF; `03_while_loop.txt` WHILE loop ends via cleared
     `$flag`; `04_save_spiffs.txt` write loot file on SPIFFS; `05_save_sd.txt` write
     loot file on SD; `06_attackmode.txt` enable HID+USB storage; `07_attackmode_hid_only.txt`
     keyboard-only (disable MSC); `08_read_file.txt` READ file into variable then type it.
   - **`demos/`** (8) — `01_hello_windows.txt` Notepad message; `02_calculator_windows.txt`
     opens Calculator; `03_delay_test.txt` slow-then-fast typing to tune
     DEFAULTDELAY; `04_repeat_demo.txt` repeats last STRING line 5×; `05_special_keys.txt`
     special-keys smoke test; `06_locale_de.txt` switches to German layout, types
     umlauts; `07_led_blink.txt` blinks the onboard LED; `08_keycode_ctrl_a.txt`
     select-all via Ctrl+A.
   - **`linux/`** (4) — `01_terminal.txt` opens a terminal (GNOME/KDE/XFCE launcher);
     `02_nano_editor.txt` opens nano with a one-line file; `03_firefox.txt` launches
     Firefox via launcher; `04_tmux_new.txt` starts a tmux session.
   - **`macos/`** (4) — `01_terminal.txt` opens Terminal via Spotlight; `02_safari.txt`
     opens Safari; `03_lock_screen.txt` locks the screen; `04_textedit.txt` opens
     TextEdit.
   - **`windows/`** (24 payloads + 1 `.cmd` helper) — run dialog, cmd prompt,
     PowerShell, lock screen, show desktop, task manager, file explorer, Settings app
     (each has both a numbered `0N_*` and a descriptively-named duplicate variant, e.g.
     `01_run_dialog.txt`/`open_calculator.txt`), plus `alt_f4_close.txt` (close active
     window), `browser_url.txt` (open default browser to a URL), `paste_clipboard.txt`,
     `screenshot.txt`, `select_all_copy.txt`, `skull_loading_terminal.txt` (PowerShell +
     skull animation), `typing_speed_test.txt`, `open_dedsec_image.txt`/
     `hacker_terminals_3_monitors.txt` (both invoke the bundled `.cmd`).
   - **`scripts/README.txt`** documents the folder layout and three install paths (Web
     UI upload, SPIFFS bulk flash via `sync_to_data.ps1` + Arduino "ESP32 Sketch Data
     Upload", or copying folders onto the SD card's `/scripts/`), and states the
     firmware-embedded `examples/*` only exist at first boot via `installIfNeeded()`.
   - The on-disk `scripts/`/`data/` library is **not itself loaded into the firmware
     image automatically** — it only reaches the device via a separate SPIFFS-data
     flash step or manual upload; only the 5-item `EXAMPLES[]` array above is guaranteed
     present on a freshly flashed device with no data partition uploaded.

## 8. Serial CLI (`cli.cpp`, `cli.h`)

Transport-agnostic: `cli::parse(input, printFunction, echo)` is called both from
`cli::update()` (polling `Serial` byte-by-byte, line-buffered on `\n`, dropping `\r`,
512-byte buffer, no echo) and from the `/ws` WebSocket handler (echo enabled, output via
`AsyncWebSocketClient::text()`). Commands are matched case-insensitively by prefix
(`startsWithNoCase`); unrecognized input (when no stream is open) replies `"Unknown
command, type 'help'"`.

| Command | Behavior |
|---|---|
| `help` | Lists available commands/categories (not a full reference). |
| `ram` | Free heap bytes. |
| `version` | Literal string `"Version S3-port"`. |
| `settings` | Dumps every persisted setting as `key=value` lines. |
| `log` | `script_log::getText()`. |
| `set <name> <value>` | Sets one persisted setting by name (`ssid, password, channel, autorun, stealth, hidden_ap, disable_led, web_password, autorun_delay_min, autorun_delay_max`); quoted values have surrounding `"` stripped; booleans accept `1` or `true`; unknown name → `"Unknown setting"`; always calls `settings::save()` on success. |
| `reset` | `settings::reset()` (restores and saves all compile-time defaults). |
| `status` | One-line dump: running, script, line, autorun (or `off`), sd ready, hid/storage_usb flags, plus `last_error=` on a second line if set. |
| `sd` / `sd status` | `storage::infoJson()`. |
| `sdls` | Lists `/scripts` on the SD card (`"SD not ready"` if unmounted). |
| `import <sd:name or name>` | Copies a file from SD into SPIFFS. |
| `export <name>` | Copies a SPIFFS file onto SD as `sd:<name>`. |
| `run <file>` | `duckscript::run()` — same resolution rules as the web `/run?s=`. |
| `stop` | `duckscript::stop()`. |
| `send <line>` | Executes one DuckScript line immediately (`com::executeNow`), same as web `/send`. |
| `autorun <file>` / `autorun off` | Sets/clears the autorun script and saves settings. |
| `mem` | SPIFFS total/used/free in separate lines. |
| `format` | `spiffs::format()` — wipes SPIFFS. |
| `ls [path]` | `spiffs::listDir()`. |
| `cat <file>` | Reads via `storage::Ref` resolution first, falling back to a raw SPIFFS path read. |
| `create <file>` | `spiffs::create()` — makes an empty SPIFFS file. |
| `remove <file>` | `spiffs::remove()`. |
| `rename <a> <b>` | `spiffs::rename()`. |
| `write <file> <content>` | `spiffs::append()` (note: appends, not overwrite, despite the name). |
| `stream <file>` | Opens a SPIFFS file in append mode for the following line-oriented commands. |
| `read` | If a stream is open: returns the next available chunk (up to 1023 bytes) or `"> END"` if nothing new; `"No stream"` if none open. |
| `close` | Closes the open stream. |
| *(any other line, while a stream is open)* | Appended verbatim (plus `\n`) to the open stream file instead of being parsed as a command — i.e. opening a stream puts the CLI into a raw line-capture mode until `close`. |

## 9. LED status model (`led.cpp/.h`, plus call sites in `duckscript.cpp`, `com.cpp`, `EvilDuckS3.ino`)

`led::setColor(r,g,b)` is the only primitive; it drives either a NeoPixel (`LED_PIN=1`,
single pixel, brightness 40/255, GRB order, `config.h:17-28`) or a plain RGB LED via
`analogWrite`, selected by `LED_TYPE_NEOPIXEL` — purely a hardware abstraction, no state
of its own beyond "last color set". All color *meaning* is assigned by callers:

- **Boot sequence** (`EvilDuckS3.ino:31-36`): flashes dim red → dim green → dim blue
  (40 each) as a visual self-test, then leaves blue lit briefly before settings load.
- **Idle color** = the persisted `led_color` setting (default `#000028`, dark blue), or
  off if `disable_led` is set. Applied at boot (`applyIdleLedColor`,
  `EvilDuckS3.ino:18-25,44`), whenever settings are saved and no script is running
  (`webserver.cpp:282-287`), by `/led` (`webserver.cpp:420-428`), and by
  `duckscript::stop()`/`setIdleColor()` (`duckscript.cpp:47-52,161`).
- **Script running** = dim purple `(35, 0, 45)`, set the moment `duckscript::run()`
  starts (`duckscript.cpp:147`), overridden by any `LED` command inside the running
  script (`com.cpp:135-151`) unless `disable_led` is set (in which case `LED` lines are
  parsed but have no visible effect — `com.cpp:141`).
- **Error** = dim red `(50, 0, 0)`, set on: script-open failure, a line failing to
  execute mid-run, and the explicit `com::onError` callback
  (`duckscript.cpp:128,136,190,219`).
- **LED disabled** (`disable_led=true`): forces off (`0,0,0`) everywhere a color would
  otherwise be applied; the DuckScript `LED` command becomes a silent no-op
  (`com.cpp:141`, `duckscript::setStatusColor`, `duckscript.cpp:43-45`).

## 10. USB mass storage (`usb_msc.cpp/.h`)

Only compiled in when `SD_ENABLED` is truthy **and** `CONFIG_TINYUSB_MSC_ENABLED` is set
(an Arduino board-menu option) — otherwise `begin()` always fails and logs a warning
telling the user to enable TinyUSB MSC or that SD is disabled.

- Backing store is **not** the raw SD card filesystem — it's a single flat 4 MiB
  (`8192 × 512`-byte sectors) disk-image file `/sys/usb_disk.img` on the SD card,
  zero-filled on first creation (`ensureDiskImage`, `usb_msc.cpp:18-28`). The host OS
  sees a blank/unformatted 4 MB USB disk it must format itself; it is **not** a view of
  the `/scripts` directory or any existing files.
- `MSC.vendorID("Evil")`, `productID("Duck")`, `productRevision("1.0")`.
- `onRead`/`onWrite` seek into the image file by `lba * 512` and read/write exactly
  `bufsize` bytes (`usb_msc.cpp:34-50`); `onStartStop` opens/closes the backing file on
  SCSI start/stop-unit.
- Activated/deactivated exclusively via `attackmode::setStorage()` (§4) — i.e. the
  `ATTACKMODE ... STORAGE/MSC/DISK` DuckScript command, `set` via CLI is not provided
  for attack mode directly (only indirectly through DuckScript `send`/`run`), and there
  is no persisted "default attack mode" — every boot starts HID-only, MSC off.

## 11. Run log (`script_log.cpp/.h`)

Fixed circular buffer of **48 lines** (`MAX_LINES=48`, `script_log.cpp:3`), each a
plain `String`. `push()` prefixes every line with a level tag (`[INFO]`, `[WARN]`,
`[ERR]`) and, if a script is currently associated (`currentScript` set via
`setLine()`), the `scriptname:lineNumber` the log entry pertains to. `clear()` resets
everything (called at the start of each `duckscript::run()`). Exposed as:
- `getText()` — newline-joined plain text (CLI `log`, web `GET /exec/log?format=text`).
- `getJson()` — `{"script":..., "line":..., "log":[...]}` with each line's `\` and `"`
  escaped (web `GET /exec/log` default).
No persistence — lost on reboot, and reset at the start of every new script run.

## 12. Keystroke token engine (`duck_keys.cpp/.h`, with `hid_backend.cpp`)

`pressLineTokens(line)` (`duck_keys.cpp:29-67`) is the shared tokenizer behind
DuckScript key-combo lines (e.g. `CTRL ALT DEL`, `GUI r`): it splits `line` on spaces
and classifies each token in order —
1. **Modifier name** (`isModifierName`, `duck_keys.cpp:8-23`): `CTRL`/`CONTROL`,
   `SHIFT`, `ALT`, `GUI`/`WINDOWS`/`WIN`/`CMD`/`COMMAND` (left-side), and
   `RIGHTCTRL`/`RCTRL`, `RIGHTSHIFT`/`RSHIFT`, `RIGHTALT`/`RALT`,
   `RIGHTGUI`/`RIGHTWINDOWS` (right-side) — accumulated into a modifier bitmask, never
   consumed as a "key".
2. **Named HID key** (`tokenToHid` → `hid_backend::keyNameToHid`,
   `hid_backend.cpp:83-183`): recognizes (summarized, not exhaustive of every alias)
   `ENTER/RETURN`, `ESC/ESCAPE`, `TAB`, `BACKSPACE`, `DEL/DELETE`, `SPACE`,
   `UP/UPARROW`, `DOWN/DOWNARROW`, `LEFT/LEFTARROW`, `RIGHT/RIGHTARROW`, `HOME`, `END`,
   `PAGEUP`, `PAGEDOWN`, `INSERT`, `CAPSLOCK`, `NUMLOCK`, `SCROLLLOCK`, `PRINTSCREEN`,
   `PAUSE`, `BREAK`, `MENU`, `APP`, punctuation names (`COMMA`, `DOT`/`PERIOD`,
   `SEMICOLON`, `SLASH`, `BACKSLASH`, `MINUS`, `EQUAL`, `QUOTE`/`APOSTROPHE`,
   `GRAVE`/`BACKTICK`, `LBRACE`/`LEFTBRACE`, `RBRACE`/`RIGHTBRACE`), function keys
   (`F<n>`), numpad keys (`NUM_0`..`NUM_9`, `NUM_DOT`, `NUM_PLUS`, `NUM_MINUS`,
   `NUM_SLASH`, `NUM_ASTERISK`/`NUM_ASTERIX`, `NUM_ENTER`) — up to 6 simultaneous key
   tokens accumulate into a 6-key array.
3. **Anything else**: if modifiers or keys had already accumulated, they are flushed as
   one combined HID report (press + release) first; then the unrecognized token is
   passed to `keyboard_locale::write()` to be typed out character-by-character (this is
   how a line like `GUI r` works: `GUI` sets the modifier, `r` is a named key, pressed
   together as Win+R — but a line mixing a modifier with literal text types the text
   separately after releasing the modifier combo).
4. Any leftover modifiers/keys after the line ends are flushed as a final combined
   report.

## Port obligation checklist

- [ ] DuckScript command family: `REM` / `//` comments (already understood — reproduce as-is)
- [ ] DuckScript command family: `DELAY` / `WAIT`
- [ ] DuckScript command family: `DEFAULT_DELAY` / `DEFAULTDELAY`
- [ ] DuckScript command family: `REPEAT` / `REPLAY` (repeats the last executable line)
- [ ] DuckScript command family: `LOCALE <name>`
- [ ] DuckScript command family: `LED r g b` / `LED OFF`
- [ ] DuckScript command family: `VAR` / `DEFINE $x=`
- [ ] DuckScript command family: `READ`
- [ ] DuckScript command family: `SAVE ... STRING`
- [ ] DuckScript command family: `APPEND ... STRING`
- [ ] DuckScript command family: `ATTACKMODE <args>`
- [ ] DuckScript command family: `KEYCODE`
- [ ] DuckScript command family: `STRING` / `STRINGLN`
- [ ] DuckScript command family: named-key combo lines (e.g. `GUI r`, `CTRL ALT DEL`)
- [ ] DuckScript command family: `IF` / `ELSE` / `ENDIF` with `$var==literal` and truthy `$var` conditions
- [ ] DuckScript command family: `WHILE` / `ENDWHILE`
- [ ] DuckScript command family: `$var` expansion inside strings and truthy evaluation
- [ ] HTTP endpoint: `GET /list`
- [ ] HTTP endpoint: `GET /library` (bare, `?s=`, `?all=1`)
- [ ] HTTP endpoint: `GET /exec/log` (JSON and `?format=text`)
- [ ] HTTP endpoint: `GET /storage` (note: unauthenticated in the original)
- [ ] HTTP endpoint: `GET /script`
- [ ] HTTP endpoint: `POST /script/load`
- [ ] HTTP endpoint: `POST /script` (save)
- [ ] HTTP endpoint: `GET /delete`
- [ ] HTTP endpoint: `GET /run` (both `?cmd=` one-liner and `?s=` script forms, with auto-install-from-library fallback)
- [ ] HTTP endpoint: `GET /status`
- [ ] HTTP endpoint: `POST /led`
- [ ] HTTP endpoint: `GET /settings`
- [ ] HTTP endpoint: `POST /settings`
- [ ] HTTP endpoint: `POST /send`
- [ ] HTTP endpoint: `POST /upload` (SPIFFS or `?storage=sd`)
- [ ] HTTP endpoint: `POST /update` (OTA firmware flash) — or a conscious decision to drop/replace it
- [ ] HTTP endpoint: `/ws` WebSocket → CLI bridge (terminal page)
- [ ] Static catch-all serving index/settings/terminal/credits/404 pages + JS/CSS, with SPIFFS fallback for unknown paths
- [ ] Auth model: optional web password via `X-Duck-Password` header or `?pw=`, enforced per-endpoint (reproduce the exact set of endpoints that check it, including which ones currently don't)
- [ ] Script-name safety validation (`.txt`/`.duck` only, no `..`/backslash, restricted charset, optional `sd:` prefix)
- [ ] Setting: SSID (1–32 chars, default `EvilDuck_S3`)
- [ ] Setting: AP password (8–63 chars, default `12345678`)
- [ ] Setting: AP channel (1–13, default 1)
- [ ] Setting: autorun script name + derived autorun-enabled flag
- [ ] Setting: stealth mode flag
- [ ] Setting: hidden AP flag (requires reboot to apply)
- [ ] Setting: disable-LED flag
- [ ] Setting: LED color (`#RRGGBB`, default `#000028`)
- [ ] Setting: Web UI password
- [ ] Setting: autorun delay min/max (ms), with uniform-random pick between them, and stealth-mode default (8000 ms) vs normal default (3000 ms) when both are 0
- [ ] Device/attack mode: HID-only, storage-only, HID+storage, off — parsed from free-text via substring matching, not persisted across reboot (always resets to HID-on/storage-off at boot)
- [ ] Autorun: boot-time delay then automatic script run if enabled
- [ ] Script library: 5 firmware-embedded example scripts, auto-installed to SPIFFS on first boot if missing
- [ ] Script library: the ~50-script bundled `scripts/`/`data/` tree across demos/windows/linux/macos/advanced categories (reproduce the set, or consciously decide which to carry over)
- [ ] Storage model: dual-volume (SPIFFS default, `sd:` prefix for SD), cross-volume fallback resolution, fixed-subfolder search for the editor's bare-name "load"
- [ ] LED states: boot self-test flash (red/green/blue), idle color, running color (dim purple), error color (dim red), full suppression when LED disabled
- [ ] USB mass storage: flat 4 MB disk-image file on SD exposed over USB MSC, gated by attack-mode storage flag and TinyUSB MSC availability
- [ ] Run log: 48-line circular buffer, per-line script:line tagging, JSON and text views, cleared on every script start
- [ ] Serial CLI command set: `help, ram, version, settings, set, reset, status, log, sd, sdls, import, export, run, stop, send, autorun, mem, format, ls, cat, create, remove, rename, write, stream, read, close`, plus raw-line-capture-while-streaming behavior
- [ ] Locales: at minimum US (default) and DE must work end-to-end (ASCII table, combinations table for dead keys, UTF-8 table); decide whether to carry the unused locale scaffolding (GB/ES/FR/RU/etc.) or drop it since the original never actually ships those tables
- [ ] Keystroke engine: modifier-name parsing (left/right variants), named-key table, multi-key/modifier HID report batching, fallback to character-by-character typing for unrecognized tokens
