# Sentinel EvilDuck

A USB **rubber-ducky / BadUSB** for the M5Stack Tab5: USB-C presents the Tab5 to a target
computer as a USB HID keyboard (and pointer) and types a DuckScript payload as if a person
were at the keyboard. Driven from the Tab5 screen, a web UI, or the console. Runs under
[Sentinel Bootloader](https://github.com/joshuawowk/sentinel-bootloader). For authorized
security testing only.

Ported from cifertech's EvilDuck (ESP32-S3, MIT). See [docs/](docs/design.md).

## Layout

| Path | What |
|---|---|
| `main/` | The app: DuckScript interpreter, USB HID gadget, attack modes, web UI, LVGL UI |
| `components/` | **git submodule** → [sentinel-components](https://github.com/joshuawowk/sentinel-components) (sapp_*, tab5_board) |
| `web/` | Web client |
| `tools/` | Host tools: `sappctl.py`, `devrun.py`, `package_app.sh`, `check_size.py` |
| `tests/host/` | PC unit tests for the DuckScript interpreter |

## Building

ESP-IDF **v5.4.1** (v6.x does not work for the Tab5's ESP32-P4). Clone with submodules:

```bash
git clone --recurse-submodules https://github.com/joshuawowk/sentinel-evilduck
# or, after a plain clone: git submodule update --init
source ~/esp/esp-idf-v5.4.1/export.sh
idf.py build                      # -> build/sentinel-evilduck.bin
```

Host tests: `cmake -S tests/host -B build/host && cmake --build build/host && ctest --test-dir build/host`

## Installing

```bash
python3 ~/Repos/sentinel-bootloader/tools/sentinelctl.py install build/sentinel-evilduck.bin "Sentinel EvilDuck"
```

## License

MIT.
