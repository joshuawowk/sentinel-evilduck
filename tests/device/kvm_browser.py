#!/usr/bin/env python3
"""Drive the KVM's web client in headless Chromium (Chrome DevTools Protocol).

  kvm_browser.py URL PASSWORD [--shot out.png] [--seconds N] [--e2e]

Logs in, waits, prints the status bar and any JavaScript errors, optionally saves a screenshot.
With --e2e it then acts like a user: clicks the middle of the video, types "Hi" (KeyH, KeyI with
Shift held for the H), right-clicks, scrolls one notch down, presses Ctrl+Alt+Del on the
toolbar; tests/device/test_web_hid.sh checks what reaches the target's USB input devices.
Needs aiohttp and chromium.
"""
import argparse
import asyncio
import base64
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time

import aiohttp

PORT = 19333


class Page:
    def __init__(self, ws):
        self.ws, self.n, self.events = ws, 0, []

    async def call(self, method, **params):
        self.n += 1
        i = self.n
        await self.ws.send_str(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            d = json.loads((await self.ws.receive()).data)
            if d.get("id") == i:
                if "error" in d:
                    raise RuntimeError(f"{method}: {d['error']}")
                return d.get("result", {})
            self.events.append(d)

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    async def key(self, code, key, down, modifiers=0, vk=0):
        await self.call("Input.dispatchKeyEvent", type="keyDown" if down else "keyUp", code=code, key=key,
                        modifiers=modifiers, windowsVirtualKeyCode=vk)

    async def mouse(self, kind, x, y, button="none", buttons=0, dx=0, dy=0):
        p = dict(type=kind, x=x, y=y, button=button, buttons=buttons, clickCount=1)
        if kind == "mouseWheel":
            p.update(deltaX=dx, deltaY=dy)
        await self.call("Input.dispatchMouseEvent", **p)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("password")
    ap.add_argument("--shot")
    ap.add_argument("--seconds", type=float, default=6)
    ap.add_argument("--e2e", action="store_true")
    ap.add_argument("--probe", action="append", default=[],
                    help="JavaScript expression to print every second for --probe-seconds")
    ap.add_argument("--probe-seconds", type=int, default=5)
    a = ap.parse_args()
    profile = tempfile.mkdtemp(prefix="kvm-browser-")
    p = subprocess.Popen(["chromium", "--headless=new", "--disable-gpu", "--no-sandbox",
                          f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}", "--no-first-run",
                          "--window-size=1440,900", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        async with aiohttp.ClientSession() as s:
            for _ in range(150):
                try:
                    async with s.get(f"http://127.0.0.1:{PORT}/json/list") as r:
                        tab = [t for t in await r.json() if t["type"] == "page"][0]
                        break
                except Exception:
                    await asyncio.sleep(0.2)
            pg = Page(await s.ws_connect(tab["webSocketDebuggerUrl"], max_msg_size=0))
            await pg.call("Runtime.enable")
            await pg.call("Page.enable")
            await pg.call("Page.navigate", url=a.url)
            t0 = time.time()
            while time.time() - t0 < 60:
                if await pg.js("!!document.getElementById('pw') && !document.getElementById('login').hidden"):
                    break
                await asyncio.sleep(0.3)
            await pg.js(f"document.getElementById('pw').value={json.dumps(a.password)};"
                        "document.getElementById('lgo').click(); true")
            await asyncio.sleep(a.seconds)
            print("app visible:", await pg.js("!document.getElementById('app').hidden"))
            print("status bar:", " | ".join(((await pg.js("document.getElementById('sb').innerText")) or "").split("\n")))
            for _ in range(a.probe_seconds if a.probe else 0):
                print("probe:", [await pg.js(e) for e in a.probe])
                await asyncio.sleep(1)
            if a.e2e:
                r = await pg.js("(()=>{const b=document.getElementById('cv').getBoundingClientRect();"
                                "return [b.left+b.width/2, b.top+b.height/2]})()")
                x, y = r
                await pg.mouse("mouseMoved", x, y)
                await pg.mouse("mousePressed", x, y, "left", 1)
                await pg.mouse("mouseReleased", x, y, "left", 0)
                await asyncio.sleep(0.3)
                await pg.key("ShiftLeft", "Shift", True, 8, 16)
                await pg.key("KeyH", "H", True, 8, 72)
                await pg.key("KeyH", "H", False, 8, 72)
                await pg.key("ShiftLeft", "Shift", False, 0, 16)
                await pg.key("KeyI", "i", True, 0, 73)
                await pg.key("KeyI", "i", False, 0, 73)
                await pg.mouse("mousePressed", x + 50, y + 20, "right", 2)
                await pg.mouse("mouseReleased", x + 50, y + 20, "right", 0)
                await pg.mouse("mouseWheel", x, y, dy=100)
                await asyncio.sleep(0.3)
                await pg.js("document.getElementById('b-cad').click(); true")
                await asyncio.sleep(1.0)
                print("e2e input sent")
            if a.shot:
                shot = await pg.call("Page.captureScreenshot", format="png")
                open(a.shot, "wb").write(base64.b64decode(shot["data"]))
            errs = [e for e in pg.events if e.get("method") == "Runtime.exceptionThrown" or
                    (e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] == "error")]
            print("js errors:", len(errs), [json.dumps(e)[:200] for e in errs[:3]])
    finally:
        # Chromium's helpers outlive the browser and write to the profile: stop the whole
        # group, then remove the profile (one per run, in /tmp).
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        p.wait()
        for _ in range(20):
            shutil.rmtree(profile, ignore_errors=True)
            if not os.path.exists(profile):
                break
            time.sleep(0.1)


if __name__ == "__main__":
    asyncio.run(main())
