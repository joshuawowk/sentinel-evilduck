#!/usr/bin/env python3
"""The web client stops video while its tab is hidden and gets a picture back when it is shown.
  h264_resume.py URL PASSWORD [--cycles 10]   (the mock, tools/kvm_mock.py, or a Tab5;
                                               http://127.0.0.1:PORT for the WebCodecs path)
For each H.264 path (WebCodecs, Media Source), in headless Chromium: hide the page (as a
minimised tab: document.hidden and a visibilitychange event) and show it again, then turn the
Video button off and on, each --cycles times. Checks: no video frames arrive while hidden or off
(the client told the server), a picture is drawn again within 8 s of every return (times printed), each return
builds exactly one new decoder (no spurious rebuild by the stall watchdog), and the client never
gives up on the path. Needs aiohttp and chromium.
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import kvm_browser  # noqa: E402

INIT = r"""
(() => {
  const st = window.__rs = { frames: 0, decoders: 0, sources: 0, hidden: false };
  const WS = window.WebSocket;
  window.WebSocket = class extends WS {
    constructor(...a) { super(...a); this.addEventListener('message', (e) => { if (typeof e.data !== 'string') st.frames++; }); }
  };
  const VD = window.VideoDecoder;
  if (VD) window.VideoDecoder = class extends VD { constructor(i) { super(i); st.decoders++; } };
  for (const k of ['MediaSource', 'ManagedMediaSource']) {
    const MS = window[k];
    if (MS) window[k] = class extends MS { constructor() { super(); st.sources++; } };
  }
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => st.hidden });
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => st.hidden ? 'hidden' : 'visible' });
})();
"""
SET_HIDDEN = "((h) => { window.__rs.hidden = h; document.dispatchEvent(new Event('visibilitychange')); return true; })"
DRAWN = "document.getElementById('s-fps').innerText"


async def picture_back(pg, before):
    """Seconds until frames are being drawn again (at most 8), or None."""
    for i in range(32):
        await asyncio.sleep(0.25)
        fps = await pg.js(DRAWN)
        rs = await pg.js("window.__rs")
        if rs["frames"] > before and fps not in ("-", "0.0") and float(fps or 0) > 0:
            return (i + 1) * 0.25
    return None


async def run(url, password, path, cycles):
    problems = []
    async with kvm_browser.browser() as pg:
        await pg.call("Page.addScriptToEvaluateOnNewDocument", source=INIT)
        await kvm_browser.login(pg, url + ("?decoder=webcodecs" if path == "wc" else "?decoder=mse"), password)
        await asyncio.sleep(4)
        codec0 = await pg.js("document.getElementById('s-codec').innerText")
        key = "decoders" if "WebCodecs" in codec0 else "sources"   # what the client really uses
        times = []
        for how in ("hidden", "video button"):
            for c in range(cycles):
                rs = await pg.js("window.__rs")
                if how == "hidden":
                    await pg.js(SET_HIDDEN + "(true)")
                else:
                    await pg.js("document.getElementById('b-video').click(); true")
                # Frames already in flight still land: up to 4 unacknowledged H.264 frames sit in the
                # Tab5's send buffer, and its Wi-Fi pauses for up to a second now and then.
                await asyncio.sleep(1.5)
                f0 = (await pg.js("window.__rs"))["frames"]
                await asyncio.sleep(1.5)
                f1 = (await pg.js("window.__rs"))["frames"]
                # The server stops at once, but up to 4 unacknowledged H.264 frames may still be on
                # their way: a Wi-Fi stall (the Tab5's uplink pauses, sometimes for seconds) delivers
                # them late. More than that means the server kept sending.
                if f1 - f0 > 4:
                    problems.append(f"{how} {c}: {f1 - f0} frames arrived while {how} was in force")
                if how == "hidden":
                    await pg.js(SET_HIDDEN + "(false)")
                else:
                    await pg.js("document.getElementById('b-video').click(); true")
                t = await picture_back(pg, f1)
                times.append(t)
                if t is None:
                    problems.append(f"{how} {c}: no picture within 8 s of coming back")
                await asyncio.sleep(3.5)            # a spurious watchdog rebuild would happen here
                built = (await pg.js("window.__rs"))[key] - rs[key]
                if built != 1:
                    problems.append(f"{how} {c}: {built} {key} built for one return (expected 1)")
        codec1 = await pg.js("document.getElementById('s-codec').innerText")
        if codec1 != codec0:
            problems.append(f"the client switched from {codec0} to {codec1}")
        errs = [e for e in pg.events if e.get("method") == "Runtime.exceptionThrown"]
        if errs:
            problems.append(f"{len(errs)} JavaScript exceptions")
    return codec0, problems, times


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("password")
    ap.add_argument("--cycles", type=int, default=10)
    a = ap.parse_args()
    ok = True
    for path in ("wc", "mse"):
        codec, problems, times = await run(a.url, a.password, path, a.cycles)
        ok &= not problems
        got = sorted(t for t in times if t is not None)
        when = f"picture back after {got[0]:.2f}-{got[-1]:.2f} s (median {got[len(got) // 2]:.2f})" if got else "no picture"
        print(("PASS " if not problems else "FAIL ") + f"{codec}: {a.cycles} hide/show and {a.cycles} video off/on cycles, {when}"
              + ("" if not problems else ": " + "; ".join(problems[:6])))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
