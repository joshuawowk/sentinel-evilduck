#!/usr/bin/env python3
"""How long the browser holds H.264 frames before it shows them, in headless Chromium.
  h264_latency.py URL PASSWORD [--seconds 20]
Logs in to the web client and measures, for whichever H.264 path the client picked:
  - WebCodecs (a secure context: https, or http://localhost through a port forward such as
    `socat TCP-LISTEN:8081,fork,reuseaddr TCP:<tab5>:80`): the time from each decode() to
    its picture coming out of the decoder, through a VideoDecoder wrapped before the page
    loads;
  - Media Source (plain http to the Tab5): how far the picture on show trails the newest
    data appended, sampled four times a second.
A decoder that holds frames back for possible reordering shows up as a delay of several
frame times. Compare with the KVM's setting h264_noreorder 1 and 0.
Needs aiohttp and chromium.
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import kvm_browser  # noqa: E402

INIT = r"""
(() => {
  window.__lat = { wc: [], mse: [] };
  const VD = window.VideoDecoder;
  if (!VD) return;
  window.VideoDecoder = class extends VD {
    constructor(init) {
      const t = new Map(), out = init.output;
      super(Object.assign({}, init, { output: (f) => {
        const s = t.get(f.timestamp);
        if (s !== undefined) { window.__lat.wc.push(performance.now() - s); t.delete(f.timestamp); }
        out(f);
      } }));
      this.__t = t;
    }
    decode(c) { this.__t.set(c.timestamp, performance.now()); return super.decode(c); }
  };
})();
"""

MSE_SAMPLE = ("(() => { const v = document.getElementById('mv');"
              " if (!v || v.readyState < 2 || !v.buffered.length) return null;"
              " return v.buffered.end(v.buffered.length - 1) - v.currentTime; })()")


def stats(v):
    if not v:
        return "no samples"
    v = sorted(v)
    q = lambda p: v[min(len(v) - 1, int(p * len(v)))]
    return f"n {len(v)} median {q(0.5):.0f} ms, p90 {q(0.9):.0f} ms, max {v[-1]:.0f} ms"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("password")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--mode", choices=["auto", "wc", "mse"], default="auto",
                    help="make the client use this decoder (it picks WebCodecs where it can)")
    a = ap.parse_args()
    async with kvm_browser.browser() as pg:
        await pg.call("Page.addScriptToEvaluateOnNewDocument", source=INIT)
        url = a.url
        if a.mode != "auto":        # the client's own switch for its first choice
            url += ("&" if "?" in url else "?") + "decoder=" + {"wc": "webcodecs", "mse": "mse"}[a.mode]
        await kvm_browser.login(pg, url, a.password)
        await asyncio.sleep(4)          # the first key frame, decoder set-up
        await pg.js("window.__lat.wc = []; true")
        mse = []
        for _ in range(int(a.seconds * 4)):
            v = await pg.js(MSE_SAMPLE)
            if v is not None:
                mse.append(v * 1000)
            await asyncio.sleep(0.25)
        wc = await pg.js("window.__lat.wc")
        codec = await pg.js("document.getElementById('s-codec').innerText")
        fps = await pg.js("document.getElementById('s-fps').innerText")
        print(f"path: {codec}, {fps} fps shown")
        if wc:
            print("WebCodecs decode() to picture:", stats(wc))
        if mse:
            print("Media Source, picture behind the newest data:", stats(mse))
        if not wc and not mse:
            print("no H.264 measured (JPEG mode, or no video)")


if __name__ == "__main__":
    asyncio.run(main())
