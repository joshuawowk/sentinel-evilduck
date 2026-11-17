#!/usr/bin/env python3
"""The web client recovers from an H.264 decoder that takes frames and shows nothing.
  h264_watchdog.py URL PASSWORD          (the mock, tools/kvm_mock.py, or a Tab5)
Wedges the decoder in headless Chromium, once per path: a VideoDecoder whose output never
reaches the page (WebCodecs; needs a secure context, so http://localhost or 127.0.0.1), and a
<video> whose clock never moves (Media Source). The client must rebuild the decoder, then after
three rebuilds without a picture switch to another way and say so. Needs aiohttp and chromium.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import kvm_browser  # noqa: E402

WEDGE_WC = r"""(() => { const VD = window.VideoDecoder; if (!VD) return; window.__made = 0;
  window.VideoDecoder = class extends VD { constructor(init) { window.__made++;
    super(Object.assign({}, init, { output: (f) => f.close() })); } }; })();"""
WEDGE_MSE = ("(() => { const v = document.getElementById('mv'); v.pause(); v.play = () => Promise.resolve();"
             " Object.defineProperty(v, 'currentTime', { get() { return 0; }, set(x) {} }); return true; })()")


async def run(url, password, path):
    async with kvm_browser.browser() as pg:
        if path == "wc":
            await pg.call("Page.addScriptToEvaluateOnNewDocument", source=WEDGE_WC)
        await kvm_browser.login(pg, url + ("?decoder=webcodecs" if path == "wc" else "?decoder=mse"), password)
        await asyncio.sleep(2)
        start = await pg.js("document.getElementById('s-codec').innerText")
        if path == "mse":
            await pg.js(WEDGE_MSE)
        for t in range(30):
            await asyncio.sleep(1)
            codec = await pg.js("document.getElementById('s-codec').innerText")
            if codec != start:
                toast = await pg.js("document.getElementById('toast').innerText")
                made = await pg.js("window.__made || 0")
                extra = f", {made} decoders made" if path == "wc" else ""
                return True, f"{start} -> {codec} after {t + 1} s{extra}; toast {toast!r}"
        return False, f"still {start} after 30 s"


async def main():
    url, password = sys.argv[1], sys.argv[2]
    ok_all = True
    for path in ("wc", "mse"):
        ok, why = await run(url, password, path)
        ok_all &= ok
        print(("PASS " if ok else "FAIL ") + f"wedged {path} decoder: {why}")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    asyncio.run(main())
